"""The simulator test of a type (types.test), simulated instruments on the simulated board, the
read-only check of an instrument (dev.check), and the documentation pages the web server serves.

    python -m unittest discover -s tests
"""

import asyncio
import glob
import http.client
import io
import os
import shutil
import tempfile
import unittest

import yaml

from test_phase1 import ROOT, BUILTIN, Stack, _read  # noqa: F401  (sets sys.path)

from gpibctl import ServerError                                # noqa: E402
from gpibctl.api import Bench                                  # noqa: E402
from gpibctl.commands import Context, build_parser, run        # noqa: E402
from gpibremote.devicetypes import DeviceType                  # noqa: E402
from gpibremote.protocol import Dispatcher                     # noqa: E402
from gpibremote.web import serve_web                           # noqa: E402
from gpibremote import typetest                                # noqa: E402

SIM_BOARD = 9


class SimulatorTest(unittest.TestCase):
    def test_every_builtin_type_passes(self):
        for path in sorted(glob.glob(os.path.join(BUILTIN, "*", "*.yaml"))):
            hp = path[:-len(".yaml")] + ".helpers.py"
            t = DeviceType(_read(path), builtin=True, helpers=_read(hp) if os.path.exists(hp) else None)
            with self.subTest(t.ref):
                r = asyncio.run(typetest.simulate(t))
                self.assertEqual([c for c in r["checks"] if c["ok"] is False], [])
                self.assertGreater(r["passed"] + r["skipped"], 0)

    def test_status_byte_readback_is_skipped_not_failed(self):
        t = DeviceType(_read(os.path.join(BUILTIN, "hp.3455a", "1.0.0.yaml")))
        r = asyncio.run(typetest.simulate(t))
        skipped = [c for c in r["checks"] if c["ok"] is None and c["what"] == "set"]
        self.assertTrue(skipped and all("can't encode settings" in c["detail"] for c in skipped))

    def mutate(self, change):
        raw = yaml.safe_load(_read(os.path.join(BUILTIN, "hp.3457a", "1.3.1.yaml")))
        change(raw)
        return asyncio.run(typetest.simulate(DeviceType(yaml.safe_dump(raw, sort_keys=False))))

    def failed(self, r):
        return {(c["what"], c["key"]): c["detail"] for c in r["checks"] if c["ok"] is False}

    def test_mistakes_are_found(self):
        # The identity the simulator gives doesn't match the type's own match.
        r = self.mutate(lambda raw: raw["sim"].update(identity="HP3456A"))
        self.assertIn("does NOT match", self.failed(r)[("identify", "ID?")])
        # A parse rule that doesn't give the setting back: an enum read as a number.
        r = self.mutate(lambda raw: raw["controls"]["nplc"].update(parse="number"))
        self.assertIn("read back 0.0005", self.failed(r)[("set", "nplc")])
        # The commands sent are reported, for comparing with the manual.
        r = self.mutate(lambda raw: None)
        nplc = next(c for c in r["checks"] if c["key"] == "nplc")
        self.assertEqual(nplc["commands"], ["NPLC 0.0005", "NPLC?"])
        self.assertTrue(r["ok"])


class Served(unittest.TestCase):
    """types.test, dev.check and simulated instruments through the server; the docs over HTTP."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpibremote-test-")
        self.stack = s = Stack(os.path.join(self.tmp, "data"), sim_board=SIM_BOARD)

        async def start():
            d = Dispatcher(s.buses, s.registry, s.manager, s.hub)
            return await serve_web(d, "127.0.0.1", 0, os.path.join(ROOT, "web"), s.hub, s.manager)
        self.web = asyncio.run_coroutine_threadsafe(start(), s.loop).result(10)
        self.bench = Bench("127.0.0.1", self.stack.port, user="tester")

    def tearDown(self):
        self.bench.close()

        async def stop():
            self.web.close()
            await self.web.wait_closed()
        asyncio.run_coroutine_threadsafe(stop(), self.stack.loop).result(10)
        self.stack.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *argv):
        out = io.StringIO()
        ctx = Context(lambda: self.bench, out=out)
        status = run(ctx, build_parser(with_connection=False).parse_args(list(argv)))
        return status, out.getvalue()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.web.sockets[0].getsockname()[1], timeout=10)
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_types_test_op(self):
        r = self.bench.test_type("hp.3457a@1.3.1")
        self.assertTrue(r["valid"] and r["ok"], r)
        draft = _read(os.path.join(BUILTIN, "hp.3457a", "1.3.1.yaml")).replace("version: '1.3.1'", "version: '9.0.0'")
        r = self.bench.test_type(draft)
        self.assertEqual((r["valid"], r["ok"], r["ref"]), (True, True, "hp.3457a@9.0.0"))
        self.assertNotIn("9.0.0", self.bench.request("types.get", type="hp.3457a")["ref"])   # not saved
        r = self.bench.test_type("schema: 1\ntype: Bad\n")
        self.assertFalse(r["valid"])
        self.assertTrue(any("type:" in e for e in r["errors"]))

    def test_cli_type_test(self):
        status, out = self.cli("type", "test", "hp.6632a@1.4.0")
        self.assertEqual(status, 0, out)
        self.assertIn("0 failed", out)
        path = os.path.join(self.tmp, "bad.yaml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_read(os.path.join(BUILTIN, "hp.3457a", "1.3.1.yaml")).replace("identity: 'HP3457A'", "identity: 'HP3456A'"))
        status, out = self.cli("type", "test", path)
        self.assertEqual(status, 1, out)
        self.assertIn("FAIL identify", out)

    def test_simulated_instrument(self):
        dev = self.bench.simulate("hp.3457a@1.2.0")
        self.assertEqual((dev.id, dev.address), ("sim-3457a", (SIM_BOARD, 1)))
        self.assertTrue(dev.identify_result["match"])
        dev.set("nplc", 1)
        self.assertEqual(dev.get_entry("nplc")["value"], "1")
        self.assertIsInstance(dev.get("reading"), float)
        self.assertIn(1, self.bench.listeners(SIM_BOARD))
        # A second one goes to the next free address; the type version decides the instrument.
        dev2 = self.bench.simulate("hp.3457a@1.3.1")
        self.assertEqual((dev2.id, dev2.address), ("sim-3457a-2", (SIM_BOARD, 2)))
        sims = self.stack.buses[SIM_BOARD].backend.instruments
        self.assertEqual((sims[1].t.ref, sims[2].t.ref), ("hp.3457a@1.2.0", "hp.3457a@1.3.1"))
        dev.update(type="hp.3457a@1.3.1")
        self.assertEqual(sims[1].t.ref, "hp.3457a@1.3.1")
        self.bench.remove("sim-3457a")
        self.assertNotIn(1, sims)
        # CLI
        status, out = self.cli("sim", "hp.6632a", "psu-sim")
        self.assertEqual(status, 0, out)
        self.assertIn("psu-sim: hp.6632a@", out)
        # Not on a real board: an empty address there stays empty (offline)
        d = self.bench.add("ghost", "hp.3457a", 9, board=0)
        self.assertIn("error", d.identify_result)

    def test_check_is_read_only(self):
        dev = self.bench.add("dmm", "hp.3457a@1.3.1", 22)
        sim = self.stack.sim(22)
        before = dict(sim.state)
        n = len(sim.log)
        r = dev.check()
        self.assertTrue(r["ok"], r)
        self.assertEqual(sim.state, before)
        sent = sim.log[n:]
        self.assertTrue(all(c.endswith("?") or c in ("TRIG SGL", "RMATH HIRES", "END ALWAYS") for c in sent), sent)
        whats = {c["what"] for c in r["checks"]}
        self.assertEqual(whats, {"identify", "read setting", "read", "errors"})
        skipped = {c["key"] for c in r["checks"] if c["ok"] is None}
        self.assertIn("function", skipped)          # no FUNC? on the 3457A
        r = dev.check(readouts=False)
        self.assertNotIn("read", {c["what"] for c in r["checks"]})
        status, out = self.cli("check", "dmm")
        self.assertEqual(status, 0, out)
        # Someone else's lock stops it.
        other = Bench("127.0.0.1", self.stack.port, user="bob")
        try:
            other.device("dmm").lock("measuring")
            with self.assertRaises(ServerError):
                dev.check()
        finally:
            other.close()

    def test_docs_are_served(self):
        status, body = self.get("/docs/adding-a-device.md")
        self.assertEqual(status, 200)
        self.assertIn(b"# Adding a device", body)
        status, body = self.get("/docs/devices/hp-3457a/README.md")
        self.assertEqual(status, 200)
        status, body = self.get("/devices/types/hp.3457a/1.3.1.yaml")
        self.assertEqual((status, body.startswith(b"schema: 1")), (200, True))
        for bad in ("/docs/../server/gpibremote/web.py", "/docs/%2e%2e/README.md", "/devices/../README.md", "/docs/nope.md"):
            self.assertEqual(self.get(bad)[0], 404, bad)

    def test_docs_links_resolve(self):
        """Every relative link in the guides points at a file that exists."""
        import re
        docs = os.path.join(ROOT, "docs")
        for name in ("adding-a-device.md", "device-type-format.md", "simulation-and-testing.md"):
            text = _read(os.path.join(docs, name))
            for href in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"^[a-z]+:", href) or href.startswith("#"):
                    continue
                path = os.path.normpath(os.path.join(docs, href.split("#")[0]))
                with self.subTest(doc=name, link=href):
                    self.assertTrue(os.path.exists(path), path)


if __name__ == "__main__":
    unittest.main()
