# GPIB-Remote helper runner (docs/design-device-helpers.md).
#
# Not imported by the server: helpers.py passes this file's text to the helper runtime with -c.
# It runs under the gpibhelper MicroPython (sandboxed) or, on a development PC, under CPython
# (not sandboxed), so it keeps to what both have.
#
# 1. Enter the sandbox (seccomp strict mode) before any helper code is read. After that only
#    read and write on the open pipes are possible; any other system call kills the process.
# 2. Read the module: one line with its length in bytes, then a JSON object {"source": ...}.
#    Compile and run it, check its examples, and answer with what it declares.
# 3. Answer calls: {"id", "fn", "args"} per line in, {"id", "ok", "value" | "error", "log"} out.
import sys
import json
import io

try:
    import _sandbox
except ImportError:
    _sandbox = None
if _sandbox is not None:
    _sandbox.enter()

MAX_RESULT = 4096
MAX_LOG = 50


class HelperError(Exception):
    pass


_out = sys.stdout
# MicroPython's stdout is unbuffered and its flush() calls fsync(), which the sandbox kills, so
# only CPython (buffered, not sandboxed) flushes.
_flush = None if _sandbox is not None else getattr(_out, "flush", None)
_log = []


def _print(*args, **kw):
    if len(_log) < MAX_LOG:
        _log.append(kw.get("sep", " ").join([str(a) for a in args]) + kw.get("end", "\n"))


def _tb(e):
    pe = getattr(sys, "print_exception", None)
    if pe is not None:
        s = io.StringIO()
        pe(e, s)
        return s.getvalue()
    import traceback
    return "".join(traceback.format_exception(type(e), e, e.__traceback__))


def _send(obj):
    obj["log"] = "".join(_log)
    del _log[:]
    _out.write(json.dumps(obj))
    _out.write("\n")
    if _flush is not None:
        _flush()


def _size(v, left):
    # Rough serialised size, stopping as soon as the budget is spent.
    if isinstance(v, (str, bytes)):
        return len(v) + 2
    if isinstance(v, dict):
        n = 2
        for k in v:
            n += _size(k, left - n) + _size(v[k], left - n) + 2
            if n > left:
                break
        return n
    if isinstance(v, (list, tuple)):
        n = 2
        for x in v:
            n += _size(x, left - n) + 1
            if n > left:
                break
        return n
    return 24


def _err(e):
    if isinstance(e, HelperError):
        return {"type": "HelperError", "msg": str(e)}
    return {"type": type(e).__name__, "msg": str(e), "tb": _tb(e)}


def _same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b or abs(a - b) <= 1e-9 * max(abs(a), abs(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all([_same(x, y) for x, y in zip(a, b)])
    if isinstance(a, dict) and isinstance(b, dict):
        return sorted(a) == sorted(b) and all([_same(a[k], b[k]) for k in a])
    return a == b


def _short(v):
    s = repr(v)
    return s if len(s) <= 200 else s[:197] + "..."


def _examples(g):
    out = []
    ex = g.get("EXAMPLES")
    if not isinstance(ex, (list, tuple)):
        return out
    for i, e in enumerate(ex):
        r = {"i": i, "fn": None, "ok": False, "detail": ""}
        out.append(r)
        if not isinstance(e, (list, tuple)) or len(e) not in (3, 4) or not isinstance(e[0], str):
            r["detail"] = "not (function name, input, expected) or (..., ctx)"
            continue
        r["fn"] = e[0]
        f = g.get(e[0])
        if not callable(f):
            r["detail"] = "no function %r" % e[0]
            continue
        want = e[2]
        ctx = e[3] if len(e) == 4 else {}
        try:
            got = f(e[1], ctx)
        except HelperError as exc:
            if want is HelperError:
                r["ok"] = True
                r["detail"] = "HelperError: %s" % exc
            else:
                r["detail"] = "%s(%s) raised HelperError: %s" % (e[0], _short(e[1]), exc)
            continue
        except Exception as exc:
            r["detail"] = "%s(%s) raised %s: %s" % (e[0], _short(e[1]), type(exc).__name__, exc)
            continue
        if want is HelperError:
            r["detail"] = "%s(%s) gave %s; expected HelperError" % (e[0], _short(e[1]), _short(got))
        elif _same(got, want):
            r["ok"] = True
        else:
            r["detail"] = "%s(%s) gave %s; expected %s" % (e[0], _short(e[1]), _short(got), _short(want))
    return out


_in = getattr(sys.stdin, "buffer", sys.stdin)    # bytes throughout: text reads would buffer ahead


def _read_module():
    n = int(_in.readline())
    inp = _in
    data = inp.read(n)
    while len(data) < n:
        more = inp.read(n - len(data))
        if not more:
            return None
        data += more
    return json.loads(data)


def _main():
    init = _read_module()
    if init is None:
        return
    g = {"__name__": "helper", "HelperError": HelperError, "print": _print}
    try:
        exec(compile(init["source"], "helper.py", "exec"), g)
    except Exception as e:
        _send({"id": 0, "ok": False, "error": _err(e)})
        return
    fns = sorted([k for k in g if callable(g[k]) and not k.startswith("_")
                  and k not in ("print", "HelperError") and not isinstance(g[k], type)])
    slots = g.get("SLOTS")
    try:
        json.dumps(slots)
    except Exception:
        slots = "not plain data"
    _send({"id": 0, "ok": True, "value": {"api": g.get("HELPER_API"), "functions": fns, "slots": slots,
                                           "examples": _examples(g), "sandboxed": _sandbox is not None}})
    rd = _in.readline
    while True:
        line = rd()
        if not line:
            return
        req = json.loads(line)
        i = req["id"]
        try:
            f = g.get(req["fn"])
            if not callable(f):
                raise HelperError("no function %r" % req["fn"])
            v = f(*req.get("args", []))
            if _size(v, MAX_RESULT) > MAX_RESULT:
                raise HelperError("result larger than %d bytes" % MAX_RESULT)
            _send({"id": i, "ok": True, "value": v})
        except Exception as e:
            _send({"id": i, "ok": False, "error": _err(e)})


_main()
if _sandbox is not None:
    _sandbox.exit(0)
