"""Device helpers: a type's own Python functions, run in a sandbox (docs/design-device-helpers.md).

A device type may come with a helper module (<version>.helpers.py) whose functions encode and
decode values that the YAML's built-in keys can't express. The module runs in a separate worker
process, never in the server:

- On the Pi: the gpibhelper MicroPython (deploy/build-helper-runtime.sh), which enters seccomp
  strict mode before it reads the module, under rlimits. That is "sandboxed".
- Elsewhere (a development PC): CPython in a plain subprocess, "not sandboxed". Uploaded helpers
  are then refused unless the configuration allows it (helpers.allow_unsandboxed).

One worker per module, started on first use, kept for later calls, restarted after a failure.
Calls are synchronous with a short deadline (helpers.call_timeout); they take about 1 ms.
"""

import collections
import hashlib
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time

from .devicetypes import parse_seconds

log = logging.getLogger(__name__)
audit = logging.getLogger("gpibremote.audit")

API = 1
SLOT_KINDS = ("encode", "inverse", "parse", "fields", "sim")
MAX_SOURCE = 64 * 1024
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "helper_runner.py")
DEFAULT_RUNTIME = "/opt/gpibremote/helper/gpibhelper"

DEFAULTS = {
    "runtime": None,             # the gpibhelper binary; default DEFAULT_RUNTIME if it exists
    "uploads": True,             # may clients add types with helpers (built-in helpers always run)
    "allow_unsandboxed": False,  # run uploaded helpers without the sandbox (development only)
    "call_timeout": "200ms",
    "start_timeout": "5s",
    "heap": "512K",
    "max_workers": 8,
    "calls_per_worker": 1000,    # a worker is replaced after this many calls (its CPU rlimit is lifetime)
}

FAILURES_TO_DISABLE = 5          # worker failures within FAILURE_WINDOW that disable a module
FAILURE_WINDOW = 60.0


class HelperFailure(ValueError):
    """A helper call didn't give a value.

    code "helper": the helper raised HelperError (a message for the user, e.g. a garbled status
    answer); callers turn it into bad_response or rejected. "helper_error": anything else (an
    exception in the helper, a timeout, the worker dying, the module disabled)."""

    def __init__(self, code, msg, details=None):
        super().__init__(msg)
        self.code = code
        self.details = details


def source_hash(source):
    return "sha256:" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _limits_sandbox():
    import resource as R
    R.setrlimit(R.RLIMIT_CPU, (10, 10))
    R.setrlimit(R.RLIMIT_AS, (32 << 20, 32 << 20))
    R.setrlimit(R.RLIMIT_STACK, (1 << 20, 1 << 20))
    R.setrlimit(R.RLIMIT_FSIZE, (0, 0))
    R.setrlimit(R.RLIMIT_NOFILE, (4, 4))
    R.setrlimit(R.RLIMIT_NPROC, (0, 0))
    R.setrlimit(R.RLIMIT_CORE, (0, 0))


def _limits_cpython():
    import resource as R
    R.setrlimit(R.RLIMIT_CPU, (10, 10))
    R.setrlimit(R.RLIMIT_CORE, (0, 0))


class _Dead(Exception):
    pass


class _Worker:
    """One helper runtime process with its module loaded."""

    def __init__(self, host, source):
        self.host = host
        self.calls = 0
        self.n = 0
        if host.sandboxed:
            cmd = [host.runtime, "-X", "heapsize=" + str(host.cfg["heap"]), "-c", host.runner_source]
            env, pre = {}, _limits_sandbox
        else:
            cmd = [sys.executable, "-I", "-S", "-c", host.runner_source]
            env = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", "")} if os.name == "nt" else {}
            pre = _limits_cpython if os.name == "posix" else None
        kw = {"preexec_fn": pre} if pre else {}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, cwd=os.path.abspath(os.sep), close_fds=True, **kw)
        self.lines = queue.Queue()
        self.stderr = collections.deque(maxlen=20)
        threading.Thread(target=self._pump, args=(self.p.stdout, self.lines.put, True), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.p.stderr, self.stderr.append, False), daemon=True).start()
        body = json.dumps({"source": source}).encode("utf-8")
        self.init = self._exchange(b"%d\n" % len(body) + body, 0, host.start_timeout)

    @staticmethod
    def _pump(stream, put, end):
        try:
            for line in iter(stream.readline, b""):
                put(line)
        except (OSError, ValueError):
            pass
        if end:
            put(None)

    def alive(self):
        return self.p.poll() is None

    def _exchange(self, data, rid, timeout):
        try:
            self.p.stdin.write(data)
            self.p.stdin.flush()
        except (OSError, ValueError):
            raise _Dead(self._death())
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            self.kill()
            raise _Dead("no answer within %d ms" % round(timeout * 1000))
        if line is None:
            raise _Dead(self._death())
        try:
            ans = json.loads(line.decode("utf-8"))
            if ans.get("id") != rid:
                raise ValueError("answer to call %r, expected %r" % (ans.get("id"), rid))
        except ValueError as exc:
            self.kill()
            raise _Dead("protocol error (a helper writing to stdout itself?): %s" % str(exc)[:120])
        return ans

    def call(self, fn, args, timeout):
        self.n += 1
        self.calls += 1
        msg = json.dumps({"id": self.n, "fn": fn, "args": args}).encode("utf-8") + b"\n"
        return self._exchange(msg, self.n, timeout)

    def _death(self):
        try:
            rc = self.p.wait(1)
        except subprocess.TimeoutExpired:
            self.kill()
            rc = self.p.returncode
        if rc is not None and rc < 0:
            import signal
            try:
                name = signal.Signals(-rc).name
            except ValueError:
                name = "signal %d" % -rc
            why = {"SIGKILL": " (the sandbox stops any system call other than reading and writing its pipes, "
                              "e.g. open(); or a resource limit)",
                   "SIGXCPU": " (CPU time limit)"}.get(name, "")
            msg = "the helper worker was killed by %s%s" % (name, why)
        else:
            msg = "the helper worker exited (code %s)" % rc
        err = b"".join(x for x in self.stderr if x).decode("utf-8", "replace").strip()
        return msg + ("; stderr: " + err[-300:] if err else "")

    def kill(self):
        try:
            self.p.kill()
        except OSError:
            pass
        try:
            self.p.wait(2)
        except subprocess.TimeoutExpired:
            pass
        self._close_pipes()

    def _close_pipes(self):
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            try:
                f.close()
            except (OSError, ValueError):
                pass

    def close(self):
        if self.alive():
            try:
                self.p.stdin.close()
                self.p.wait(1)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self.kill()
        self._close_pipes()


class Module:
    """A helper module (its source), with the worker that runs it."""

    def __init__(self, host, source):
        self.host = host
        self.source = source
        self.hash = source_hash(source)
        self.lock = threading.Lock()
        self.worker = None
        self.info = None
        self.failures = collections.deque()
        self.retry_at = 0.0
        self.disabled = None
        self.last_used = 0.0

    def inspect(self):
        """What the module declares: {api, functions, slots, examples, sandboxed} or {error}."""
        with self.lock:
            if self.info is None:
                try:
                    w = self._start()
                except _Dead as exc:
                    raise HelperFailure("helper_error", "the helper module couldn't be started: %s" % exc)
                if w.init.get("ok"):
                    self.info = w.init["value"]
                else:
                    self.info = {"error": w.init.get("error") or {"msg": "unknown error"}}
                    self._stop()
            return self.info

    def call(self, fn, *args):
        """Call a helper function; its value, or HelperFailure."""
        with self.lock:
            self.last_used = time.monotonic()
            if self.disabled:
                raise HelperFailure("helper_error", "helpers disabled after repeated failures: %s" % self.disabled)
            if self.worker is None or not self.worker.alive() or \
                    self.worker.calls >= self.host.cfg["calls_per_worker"]:
                if time.monotonic() < self.retry_at:
                    raise HelperFailure("helper_error", "the helper worker is restarting after a failure")
                self._stop()
                try:
                    self._start()
                except _Dead as exc:
                    self._failed(str(exc))
                    raise HelperFailure("helper_error", "the helper module couldn't be started: %s" % exc)
                if not self.worker.init.get("ok"):
                    err = self.worker.init.get("error") or {}
                    self._stop()
                    raise HelperFailure("helper_error", "the helper module doesn't load: %s" % err.get("msg"),
                                        err.get("tb"))
            try:
                ans = self.worker.call(fn, list(args), self.host.call_timeout)
            except _Dead as exc:
                self._failed(str(exc))
                self._stop()
                raise HelperFailure("helper_error", "%s: %s" % (fn, exc))
            if ans.get("log"):
                log.info("helper %s %s printed: %s", self.hash, fn, ans["log"].rstrip()[:500])
            if ans.get("ok"):
                self.failures.clear()
                return ans.get("value")
            err = ans.get("error") or {}
            if err.get("type") == "HelperError":
                raise HelperFailure("helper", err.get("msg", ""))
            raise HelperFailure("helper_error", "%s raised %s: %s" % (fn, err.get("type"), err.get("msg")),
                                err.get("tb"))

    def _start(self):
        self.host._make_room(self)
        self.worker = _Worker(self.host, self.source)
        self.host._started(self)
        return self.worker

    def _stop(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def _failed(self, why):
        now = time.monotonic()
        self.failures.append(now)
        while self.failures and now - self.failures[0] > FAILURE_WINDOW:
            self.failures.popleft()
        log.warning("helper module %s: %s", self.hash, why)
        if len(self.failures) >= FAILURES_TO_DISABLE:
            self.disabled = "%d failures within %d s; the last: %s" % (len(self.failures), FAILURE_WINDOW, why)
            log.error("helper module %s disabled: %s", self.hash, self.disabled)
        self.retry_at = now + min(5.0, 0.1 * 2 ** (len(self.failures) - 1))

    def close(self):
        with self.lock:
            self._stop()


class Host:
    """The helper runtime and every module's worker."""

    def __init__(self, cfg=None):
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        rt = self.cfg["runtime"] or (DEFAULT_RUNTIME if os.path.exists(DEFAULT_RUNTIME) else None)
        self.runtime = rt
        self.sandboxed = bool(rt) and sys.platform.startswith("linux") and os.access(rt, os.X_OK)
        if rt and not self.sandboxed:
            log.warning("helper runtime %s isn't usable here; helpers run without the sandbox", rt)
        self.call_timeout = parse_seconds(self.cfg["call_timeout"], 0.2)
        self.start_timeout = parse_seconds(self.cfg["start_timeout"], 5.0)
        with open(RUNNER, encoding="utf-8") as fh:
            self.runner_source = fh.read()
        self.modules = {}
        self._lock = threading.Lock()

    def info(self):
        return {"sandboxed": self.sandboxed, "runtime": "micropython" if self.sandboxed else "cpython",
                "uploads": bool(self.cfg["uploads"]) and (self.sandboxed or bool(self.cfg["allow_unsandboxed"])),
                "allow_unsandboxed": bool(self.cfg["allow_unsandboxed"]), "api": API,
                "max_source": MAX_SOURCE}

    def refusal(self, builtin):
        """Why helper code from a client can't run here (None when it can). Built-ins always run."""
        if builtin:
            return None
        if not self.cfg["uploads"]:
            return "this server doesn't accept helper code (helpers.uploads is off)"
        if not self.sandboxed and not self.cfg["allow_unsandboxed"]:
            return ("this server has no helper sandbox (the gpibhelper runtime, deploy/build-helper-runtime.sh), "
                    "so it doesn't run helper code from clients")
        return None

    def module(self, source):
        h = source_hash(source)
        with self._lock:
            m = self.modules.get(h)
            if m is None:
                m = self.modules[h] = Module(self, source)
            return m

    def _make_room(self, starting):
        with self._lock:
            live = [m for m in self.modules.values() if m is not starting and m.worker is not None]
        for m in sorted(live, key=lambda m: m.last_used)[:max(0, len(live) + 1 - int(self.cfg["max_workers"]))]:
            if m.lock.acquire(blocking=False):      # busy ones are left alone
                try:
                    m._stop()
                finally:
                    m.lock.release()

    def _started(self, module):
        module.last_used = time.monotonic()

    def close(self):
        for m in list(self.modules.values()):
            m.close()


_host = None
_host_lock = threading.Lock()


def configure(cfg=None):
    """Set up the process-wide host from the server configuration's helpers section."""
    global _host
    with _host_lock:
        if _host is not None:
            _host.close()
        _host = Host(cfg)
        return _host


def host():
    global _host
    with _host_lock:
        if _host is None:
            _host = Host()
        return _host
