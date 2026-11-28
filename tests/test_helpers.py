"""Device helpers (docs/design-device-helpers.md): the worker host, the slots, hp.3455a 1.1.0's
helper against 1.0.0's case lists, storage and the protocol, the CLI, and the sandbox.

On a development PC helpers run in CPython without the sandbox; these tests allow that. The
sandbox tests run where the gpibhelper runtime is installed (the Pi), or where
GPIBREMOTE_HELPER_RUNTIME names it, and are skipped elsewhere.

    python -m unittest discover -s tests
"""

import asyncio
import io
import itertools
import os
import shutil
import sys
import tempfile
import unittest

import yaml

from test_phase1 import ROOT, BUILTIN, Stack, _read  # noqa: F401  (sets sys.path)

from gpibctl import ServerError                                # noqa: E402
from gpibctl.api import Bench                                  # noqa: E402
from gpibctl.commands import Context, build_parser, run        # noqa: E402
from gpibremote import helpers as H                            # noqa: E402
from gpibremote import typetest                                # noqa: E402
from gpibremote.devicetypes import DeviceType, TypeError_, ValueRejected  # noqa: E402

T3455 = os.path.join(BUILTIN, "hp.3455a")
HELPER_3455 = _read(os.path.join(T3455, "1.1.0.helpers.py"))


def setUpModule():
    H.configure({"allow_unsandboxed": True})


def tearDownModule():
    H.configure()


def load(version, builtin=True):
    path = os.path.join(T3455, version + ".yaml")
    hp = os.path.join(T3455, version + ".helpers.py")
    return DeviceType(_read(path), builtin=builtin, helpers=_read(hp) if os.path.exists(hp) else None)


# A small type that uses every slot: encode/inverse, parse, fields (with a decoded readout and a
# read-back control) and the simulator's answer.
MASK_YAML = """
schema: 1
type: acme.mask
version: '1.0.0'
title: Acme mask box
helpers: {api: 1, params: {width: 4}}
controls:
  mask:
    kind: number
    min: 0
    max: 65535
    resolution: 1
    set: 'MASK {value}'
    encode: {helper: to_hex, inverse: from_hex, pattern: '#H[0-9A-F]{4}'}
  mode:
    kind: enum
    set: 'MODE {value}'
    options: {A: {}, B: {}}
    readback: {readout: status, field: mode}
readouts:
  level:
    query: 'LEV?'
    parse: {helper: parse_level}
  status:
    query: 'STAT?'
    parse: text
    fields: {helper: status_fields}
  busy:
    decode: {readout: status, field: busy}
    parse: bool
sim:
  readouts:
    level: {value: 'L=0042'}
    status: {helper: sim_status}
"""

MASK_HELPERS = '''
HELPER_API = 1

def to_hex(value, ctx):
    if value != int(value):
        raise HelperError("the mask is a whole number")
    return "#H%0*X" % (ctx["params"]["width"], int(value))

def from_hex(token, ctx):
    if not token.startswith("#H"):
        raise HelperError("not a #H token: %r" % token)
    return int(token[2:], 16)

def parse_level(text, ctx):
    if not text.startswith("L="):
        raise HelperError("no L= in %r" % text)
    return int(text[2:]) / 10.0

def status_fields(text, ctx):
    if len(text) != 2 or text[0] not in "AB" or text[1] not in "01":
        raise HelperError("bad status %r" % text)
    return {"mode": text[0], "busy": text[1] == "1"}

def sim_status(state, ctx):
    return state.get("mode", "A") + "0"

SLOTS = {"to_hex": ("encode", None), "from_hex": ("inverse", None), "parse_level": ("parse", None),
         "status_fields": ("fields", ["mode", "busy"]), "sim_status": ("sim", None)}

EXAMPLES = [
    ("to_hex", 255, "#H00FF", {"params": {"width": 4}}),
    ("from_hex", "#H00FF", 255),
    ("parse_level", "L=0042", 4.2),
    ("status_fields", "B1", {"mode": "B", "busy": True}),
    ("status_fields", "C1", HelperError),
    ("sim_status", {"mode": "B"}, "B0"),
]
'''


def mask_type(yaml_text=MASK_YAML, helpers=MASK_HELPERS, builtin=False):
    return DeviceType(yaml_text, builtin=builtin, helpers=helpers)


class HostTest(unittest.TestCase):
    def test_calls_errors_and_restart(self):
        m = H.host().module("HELPER_API = 1\ndef f(x, ctx):\n    return x + 1\n"
                            "def bad(x, ctx):\n    raise HelperError('no %s' % x)\n"
                            "def boom(x, ctx):\n    return 1 / 0\n"
                            "def spin(x, ctx):\n    while True:\n        pass\n"
                            "SLOTS = {}\nEXAMPLES = []\n")
        self.assertEqual(m.inspect()["functions"], ["bad", "boom", "f", "spin"])
        self.assertEqual(m.call("f", 1, {}), 2)
        with self.assertRaises(H.HelperFailure) as c:
            m.call("bad", 7, {})
        self.assertEqual((c.exception.code, str(c.exception)), ("helper", "no 7"))
        with self.assertRaises(H.HelperFailure) as c:
            m.call("boom", 0, {})
        self.assertEqual(c.exception.code, "helper_error")
        self.assertIn("ZeroDivisionError", str(c.exception))
        self.assertIn('helper.py", line 7', c.exception.details)
        with self.assertRaises(H.HelperFailure) as c:
            m.call("spin", 0, {})
        self.assertIn("no answer within", str(c.exception))
        m.retry_at = 0      # skip the back-off
        self.assertEqual(m.call("f", 41, {}), 42)       # a new worker took over

    def test_repeated_failures_disable_the_module(self):
        m = H.host().module("HELPER_API = 1\ndef spin(x, ctx):\n    while True:\n        pass\nSLOTS = {}\n")
        for _ in range(H.FAILURES_TO_DISABLE):
            m.retry_at = 0
            with self.assertRaises(H.HelperFailure):
                m.call("spin", 0, {})
        with self.assertRaises(H.HelperFailure) as c:
            m.call("spin", 0, {})
        self.assertIn("disabled after repeated failures", str(c.exception))

    def test_print_and_big_results(self):
        m = H.host().module("HELPER_API = 1\ndef p(x, ctx):\n    print('hi', x)\n    return 'x' * x\n")
        self.assertEqual(m.call("p", 3, {}), "xxx")
        with self.assertRaises(H.HelperFailure) as c:
            m.call("p", 10000, {})
        self.assertIn("larger than 4096", str(c.exception))

    def test_uploads_need_the_sandbox_or_permission(self):
        host = H.Host({"runtime": None})
        if host.sandboxed:
            self.skipTest("a sandbox is installed here")
        self.assertIn("no helper sandbox", host.refusal(False))
        self.assertIsNone(host.refusal(True))           # built-in helpers still run
        self.assertIsNone(H.Host({"allow_unsandboxed": True}).refusal(False))
        self.assertIn("helpers.uploads is off", H.Host({"uploads": False, "allow_unsandboxed": True}).refusal(False))


class SlotsTest(unittest.TestCase):
    def test_every_slot_in_the_simulator(self):
        t = mask_type()
        self.assertEqual(t.format_value(t.controls["mask"], 255.0), "#H00FF")
        self.assertEqual(t.decode_token(t.controls["mask"], "#H0100"), 256.0)
        r = asyncio.run(typetest.simulate(t))
        self.assertEqual([c for c in r["checks"] if c["ok"] is False], [], r)
        by = {(c["what"], c["key"]): c for c in r["checks"]}
        self.assertEqual(by[("set", "mask")]["commands"], ["MASK #H8000"])
        self.assertIn("read back 'B'", by[("set", "mode")]["detail"])
        self.assertEqual(by[("read", "level")]["detail"], "4.2")
        self.assertEqual(by[("read", "busy")]["detail"], "False")
        self.assertTrue(by[("helpers", "EXAMPLES")]["ok"])

    def test_encoded_tokens_are_checked(self):
        bad = MASK_HELPERS.replace('return "#H%0*X" % (ctx["params"]["width"], int(value))',
                                   'return "#H%04X" % int(value) if value < 100 else ("#H%04X\\nRST" % int(value) '
                                   'if value < 200 else "#H12345")')
        t = mask_type(helpers=bad.replace('("to_hex", 255, "#H00FF", {"params": {"width": 4}}),',
                                          '("to_hex", 15, "#H000F"),'))
        self.assertEqual(t.format_value(t.controls["mask"], 15.0), "#H000F")
        with self.assertRaises(ValueRejected) as c:
            t.format_value(t.controls["mask"], 150.0)
        self.assertIn("printable ASCII", str(c.exception))
        with self.assertRaises(ValueRejected) as c:
            t.format_value(t.controls["mask"], 250.0)
        self.assertIn("doesn't match", str(c.exception))
        with self.assertRaises(ValueRejected) as c:     # the helper's own HelperError
            t.format_value(t.controls["mask"], 1.5)
        self.assertIn("whole number", str(c.exception))

    def test_validation(self):
        def errors(yaml_text=MASK_YAML, helpers=MASK_HELPERS):
            try:
                mask_type(yaml_text, helpers)
                return []
            except TypeError_ as exc:
                return exc.errors
        self.assertEqual(errors(), [])
        self.assertIn("helpers: the type needs its helper module (1.0.0.helpers.py)", errors(helpers=None))
        self.assertTrue(any("no helpers: section" in e for e in errors(MASK_YAML.replace("helpers: {api: 1, params: {width: 4}}\n", ""))))
        e = errors(MASK_YAML.replace("helper: parse_level", "helper: parse_lvl"))
        self.assertIn("readouts.level.parse.helper: the helper module has no function 'parse_lvl'", e)
        e = errors(MASK_YAML.replace("field: busy", "field: ready"))
        self.assertTrue(any("'ready' isn't one of status_fields's fields" in x for x in e), e)
        e = errors(MASK_YAML.replace("{helper: parse_level}", "{helper: status_fields}"))
        self.assertTrue(any("SLOTS says 'status_fields' is a fields helper" in x for x in e), e)
        e = errors(helpers=MASK_HELPERS.replace('("from_hex", "#H00FF", 255)', '("from_hex", "#H00FF", 256)'))
        self.assertTrue(any(x.startswith("helpers: EXAMPLES[1] fails: from_hex('#H00FF') gave 255") for x in e), e)
        e = errors(helpers=MASK_HELPERS.replace('    ("sim_status", {"mode": "B"}, "B0"),\n', ""))
        self.assertIn("helpers: EXAMPLES has none for sim_status (every helper function needs at least one)", e)
        e = errors(helpers="HELPER_API = 1\ndef f(:\n")
        self.assertTrue(e and e[0].startswith("helpers: the module doesn't load: SyntaxError") and "line 2" in e[0], e)
        e = errors(MASK_YAML.replace("encode: {helper: to_hex, inverse: from_hex, pattern: '#H[0-9A-F]{4}'}",
                                     "encode: {helper: to_hex}\n    format: '%d'"))
        self.assertIn("controls.mask.encode: a mapping {helper, inverse, pattern?, needs?}", e)

    def test_needs_and_channel_reach_ctx(self):
        y = MASK_YAML.replace("{helper: parse_level}", "{helper: parse_level, needs: [mode]}")
        h = MASK_HELPERS.replace('    return int(text[2:]) / 10.0',
                                 '    return int(text[2:]) / (10.0 if ctx["settings"]["mode"] == "A" else 100.0)')
        h = h.replace('("parse_level", "L=0042", 4.2)', '("parse_level", "L=0042", 4.2, {"settings": {"mode": "A"}})')
        t = mask_type(y, h)
        self.assertEqual(t.parse(t.readouts["level"], "L=0042", None, lambda n: "B"), 0.42)


class Hp3455aTest(unittest.TestCase):
    """hp.3455a 1.1.0's helper decodes exactly what 1.0.0's case lists did, and more safely."""

    def test_same_as_the_case_lists_for_every_setting(self):
        old, new = load("1.0.0"), load("1.1.0")
        c = new.controls
        n = 0
        for fn, rng, trig, hres, acal, math in itertools.product(
                c["function"]["options"], c["range"]["options"], c["trigger"]["options"],
                (False, True), (False, True), c["math"]["options"]):
            state = {"function": fn, "range": rng, "trigger": trig, "high_res": hres, "autocal": acal, "math": math}
            text = new.sim_answer("setup", state)
            fields = new.fields_value("setup", text)
            for name in ("function", "range", "trigger", "high_res", "autocal", "math"):
                self.assertEqual(new.status_value(name, text, fields), state[name], (state, text, name))
                self.assertEqual(old.status_value(name, text), state[name], (state, text, name))
            n += 1
        self.assertEqual(n, 1260)

    def test_garbled_answers_are_refused(self):
        t = load("1.1.0")
        for text in (";N=", ";N=>>", ";L=>", ";O=>", ";n=>", ";\x0e=>", "?N=>", ";N?>", ";N=<"):
            with self.assertRaises(H.HelperFailure, msg=repr(text)) as c:
                t.fields_value("setup", text)
            self.assertEqual(c.exception.code, "bad_response")
        # 1.0.0 decodes some of them anyway: ';L=>' (two trigger bits low) reads as internal.
        self.assertEqual(load("1.0.0").status_value("trigger", ";L=>"), "INT")

    def test_simulator_reads_back_every_setting(self):
        r = asyncio.run(typetest.simulate(load("1.1.0")))
        self.assertEqual((r["failed"], [c["key"] for c in r["checks"] if c["ok"] is None]), (0, [""]), r)
        sets = [c for c in r["checks"] if c["what"] == "set" and c["key"] in
                ("function", "range", "trigger", "high_res", "autocal", "math")]
        self.assertTrue(sets and all("read back" in c["detail"] for c in sets), sets)


class ServedTest(unittest.TestCase):
    """Types with helpers through the server: validate, test, put, get, the instance runtime, the CLI."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpibremote-test-")
        self.stack = Stack(os.path.join(self.tmp, "data"), sim_board=9)
        self.bench = Bench("127.0.0.1", self.stack.port, user="tester")

    def tearDown(self):
        self.bench.close()
        self.stack.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *argv):
        out = io.StringIO()
        status = run(Context(lambda: self.bench, out=out), build_parser(with_connection=False).parse_args(list(argv)))
        return status, out.getvalue()

    def test_validate_test_put_get(self):
        r = self.bench.validate_type(MASK_YAML, MASK_HELPERS)
        self.assertTrue(r["valid"], r)
        self.assertEqual(r["helpers"]["functions"], ["from_hex", "parse_level", "sim_status", "status_fields", "to_hex"])
        bad = self.bench.validate_type(MASK_YAML)
        self.assertFalse(bad["valid"])
        # the slots the YAML names come back even when it doesn't validate (the editor's Insert stubs)
        slots = {(u["fn"], u["kind"], u["where"]) for u in bad["slots"]}
        self.assertIn(("to_hex", "encode", "controls.mask"), slots)
        self.assertIn(("sim_status", "sim", "sim.readouts.status"), slots)
        fields = [u for u in bad["slots"] if u["kind"] == "fields"][0]
        self.assertEqual((fields["where"], sorted(fields["fields"])), ("readouts.status", ["busy", "mode"]))
        r = self.bench.test_type(MASK_YAML, MASK_HELPERS)
        self.assertTrue(r["ok"], r)
        r = self.bench.push_type(MASK_YAML, helpers=MASK_HELPERS)
        self.assertTrue(r["added"])
        stored = os.path.join(self.tmp, "data", "types", "acme.mask")
        self.assertEqual(sorted(os.listdir(stored)), ["1.0.0.helpers.py", "1.0.0.yaml"])
        self.assertEqual(self.bench.type_helpers("acme.mask"), MASK_HELPERS)
        self.assertIn("with helpers sha256:", self.bench.type_history("acme.mask")[0]["message"])
        # Immutable, helpers included
        with self.assertRaises(ServerError) as c:
            self.bench.push_type(MASK_YAML, helpers=MASK_HELPERS + "# changed\n")
        self.assertEqual(c.exception.code, "conflict")
        self.assertFalse(self.bench.push_type(MASK_YAML, helpers=MASK_HELPERS)["added"])
        model = self.bench.type_model("acme.mask")
        self.assertEqual(model["helpers"]["slots"]["status_fields"], ["fields", ["mode", "busy"]])
        # Loaded again from disk by a new registry
        from gpibremote.registry import Registry
        reg = Registry(os.path.join(self.tmp, "data"), BUILTIN, git_enabled=False)
        self.assertEqual(reg.load(), [])
        self.assertIsNotNone(reg.get_type("acme.mask").helpers)

    def test_helpers_test_op_and_cli(self):
        r = self.bench.test_helpers(MASK_HELPERS)
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["examples"]), 6)
        r = self.bench.test_helpers("def f(:")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["type"], "SyntaxError")
        path = os.path.join(self.tmp, "acme.mask.yaml")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(MASK_YAML)
        with open(os.path.join(self.tmp, "acme.mask.helpers.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(MASK_HELPERS)
        status, out = self.cli("helpers", "test", os.path.join(self.tmp, "acme.mask.helpers.py"))
        self.assertEqual(status, 0, out)
        self.assertIn("6 of 6 examples pass", out)
        status, out = self.cli("type", "validate", path)
        self.assertEqual(status, 0, out)
        self.assertIn("with helper module", out)
        status, out = self.cli("type", "test", path)
        self.assertEqual(status, 0, out)
        self.assertIn("0 failed", out)
        status, out = self.cli("type", "push", path)
        self.assertEqual(status, 0, out)
        status, out = self.cli("type", "show", "acme.mask")
        self.assertIn("status_fields (fields)", out)
        os.makedirs(os.path.join(self.tmp, "out"))
        status, out = self.cli("type", "yaml", "acme.mask", "--helpers", "-o", os.path.join(self.tmp, "out", "1.0.0.yaml"))
        self.assertEqual(status, 0, out)
        self.assertEqual(_read(os.path.join(self.tmp, "out", "1.0.0.helpers.py")), MASK_HELPERS)

    def test_uploads_refused_without_the_sandbox(self):
        H.configure({"runtime": None})
        try:
            if H.host().sandboxed:
                self.skipTest("a sandbox is installed here")
            r = self.bench.validate_type(MASK_YAML, MASK_HELPERS)
            self.assertFalse(r["valid"])
            self.assertIn("no helper sandbox", r["errors"][0])
            with self.assertRaises(ServerError) as c:
                self.bench.test_helpers(MASK_HELPERS)
            self.assertEqual(c.exception.code, "refused")
            self.assertFalse(self.bench.request("server.info")["helpers"]["uploads"])
        finally:
            H.configure({"allow_unsandboxed": True})

    def test_instance_reads_back_and_reports_garbled_status(self):
        dev = self.bench.simulate("hp.3455a@1.1.0")
        dev.set("trigger", "HOLD")
        dev.set("high_res", True)
        self.assertEqual(dev.get_entry("trigger")["value"], "HOLD")
        self.assertEqual(dev.get_entry("trigger")["source"], "read")
        self.assertEqual(dev.get("range_shown"), "1")
        sim = self.stack.buses[9].backend.instruments[dev.address[1]]
        sim.sim_readouts["setup"] = {"value": ";L=>"}     # two trigger bits low
        self.assertEqual(dev.get("setup"), ";L=>")       # the reading itself is kept
        errs = dev.summary()["helper_errors"]
        self.assertIn("trigger bits low", errs.get("setup", ""), errs)
        self.assertEqual(dev.get_entry("trigger", fresh=False)["value"], "HOLD")     # not decoded from it
        status, out = self.cli("state", dev.id)
        self.assertEqual(status, 0, out)
        self.assertIn("couldn't decode", out)
        self.assertIn("setup: ", out)
        sim.sim_readouts["setup"] = {"helper": "encode_setup"}
        dev.get("setup")
        self.assertEqual(dev.summary()["helper_errors"], {})


@unittest.skipUnless(H.Host({"runtime": os.environ.get("GPIBREMOTE_HELPER_RUNTIME")}).sandboxed,
                     "no gpibhelper sandbox runtime here (set GPIBREMOTE_HELPER_RUNTIME)")
class SandboxTest(unittest.TestCase):
    """The real sandbox: the gpibhelper MicroPython under seccomp strict mode and rlimits."""

    def setUp(self):
        self.host = H.Host({"runtime": os.environ.get("GPIBREMOTE_HELPER_RUNTIME")})

    def tearDown(self):
        self.host.close()

    def run_f(self, body):
        m = self.host.module("HELPER_API = 1\n" + body)
        info = m.inspect()
        self.assertNotIn("error", info, info)
        self.assertTrue(info["sandboxed"])
        try:
            return "ok", m.call("f", 0, {})
        except H.HelperFailure as exc:
            return exc.code, str(exc)

    def test_escapes(self):
        cases = [
            ("def f(x, ctx):\n    return open('/etc/passwd').read()", "killed by SIGKILL"),
            ("def f(x, ctx):\n    execfile('/etc/passwd')", "killed by SIGKILL"),
            ("def f(x, ctx):\n    import os\n    return os.listdir('/')", "no module named 'os'"),
            ("def f(x, ctx):\n    import socket", "no module named 'socket'"),
            ("def f(x, ctx):\n    return __import__('ffi')", "no module named 'ffi'"),
            ("def f(x, ctx):\n    import uctypes", "no module named 'uctypes'"),
            ("def f(x, ctx):\n    import time", "no module named 'time'"),
            ("def f(x, ctx):\n    while True:\n        pass", "no answer within"),
            ("def f(x, ctx):\n    return len(bytearray(100000000))", "memory allocation failed"),
            ("def f(x, ctx):\n    l = []\n    while True:\n        l.append('x' * 1000)", "memory allocation failed"),
            ("def f(x, ctx, n=0):\n    return f(x, ctx, n + 1)", "maximum recursion depth"),
            ("import sys\ndef f(x, ctx):\n    sys.stdout.write('garbage\\n')\n    return 1", "protocol error"),
        ]
        for body, want in cases:
            with self.subTest(body.splitlines()[-1].strip()):
                code, msg = self.run_f(body)
                self.assertEqual(code, "helper_error")
                self.assertIn(want, msg)

    def test_3455a_helper_runs_sandboxed(self):
        m = self.host.module(HELPER_3455)
        info = m.inspect()
        self.assertTrue(info["sandboxed"] and all(x["ok"] for x in info["examples"]), info)
        self.assertEqual(m.call("decode_setup", ";N=>", {})["function"], "DCV")


if __name__ == "__main__":
    unittest.main()
