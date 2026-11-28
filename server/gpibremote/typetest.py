"""Testing device types: in the simulator (types.test) and read-only on a real instrument (dev.check).

simulate(dtype) builds a private simulated instrument from the type and drives it through the
same runtime the server uses for real instruments. It checks:
- the identify probe;
- every control: set a test value, then read it back;
- every readout;
- every action.
It reports the commands sent for each step, so they can be compared with the manual.

check(runtime) is the bench check:
- identify;
- read back every readable setting;
- take every readout once.
It never sets anything or runs an action.

Each report is {"ok", "passed", "failed", "skipped", "checks": [check, ...]} where a check is
{"what", "key", "ok" (True, False or None for skipped), "detail", "commands"}.
"""

import re
import time

from .backends.sim import SimBackend, TypeSimInstrument
from .bus import Bus
from .devicetypes import ValueRejected


class _Session:
    """Stands in for a client session in the runtime's set/action calls."""
    id = "typetest"
    who = "type test"
    subscriptions = ()

    def __str__(self):
        return self.who

    def send(self, event):
        pass


class _Hub:
    sessions = ()

    def broadcast(self, event, instance=None):
        pass


def _show(value):
    if isinstance(value, list):
        return "list of %d values" % len(value)
    if isinstance(value, float):
        return "%.10g" % value
    return repr(value) if isinstance(value, str) else str(value)


def _same(a, b, d):
    if d.get("kind") == "number" and isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b)) or (
            d.get("format") and abs(a - b) <= 0.51 * 10 ** -_decimals(d["format"]))
    if isinstance(a, str) and isinstance(b, str):
        return a.upper() == b.upper()
    return a == b


def _decimals(fmt):
    m = re.search(r"\.(\d+)[fF]", fmt)
    return int(m.group(1)) if m else 0


def test_value(t, d, ch, current):
    """A value to set a control to in the simulator: inside its limits and unlike the present one."""
    kind = d.get("kind")
    if kind == "number":
        lo, hi = t.bound(d, "min", ch), t.bound(d, "max", ch)
        if lo is not None and hi is not None:
            v = hi / 2 if lo <= hi / 2 <= hi and hi / 2 != current else (lo + hi) / 2
        elif lo is not None:
            v = lo + 1
        elif hi is not None:
            v = hi / 2 if hi > 0 else hi - 1
        else:
            v = 1.0 if current != 1.0 else 2.0
        res = d.get("resolution")
        if res:
            v = round(v / res) * res
        return float(v)
    if kind == "bool":
        return not bool(current)
    if kind == "enum":
        opts = list(d.get("options") or {})
        others = [o for o in opts if str(o).upper() != str(current).upper()]
        return (others or opts or [""])[0]
    return "TEST"


class _Report:
    def __init__(self):
        self.checks = []

    def add(self, what, key, ok, detail="", commands=()):
        self.checks.append({"what": what, "key": key, "ok": ok, "detail": detail, "commands": list(commands)})

    def result(self, **extra):
        passed = sum(1 for c in self.checks if c["ok"] is True)
        failed = sum(1 for c in self.checks if c["ok"] is False)
        skipped = sum(1 for c in self.checks if c["ok"] is None)
        out = {"ok": failed == 0, "passed": passed, "failed": failed, "skipped": skipped, "checks": self.checks}
        out.update(extra)
        return out


async def simulate(dtype):
    """Drive a simulated instrument built from `dtype` through every control, readout and action."""
    from .runtime import InstanceRuntime     # here, so runtime can import this module
    sim = TypeSimInstrument(dtype)
    bus = Bus(SimBackend(99, {1: sim}))
    rt = InstanceRuntime({"id": "typetest", "type": dtype.ref, "address": {"pad": 1}}, dtype, bus, _Hub())
    session = _Session()
    rep = _Report()
    started = time.time()

    def mark():
        sim.errors.clear()
        sim.problems.clear()
        return len(sim.log)

    def sent(n):
        return sim.log[n:]

    def sim_refused(n):
        """The simulator queues an error for a command it couldn't match to the type."""
        if sim.problems:
            probs, sim.problems[:] = list(sim.problems), []
            return "a helper failed in the simulator: %s" % "; ".join(probs)
        if sim.errors:
            errs, sim.errors[:] = list(sim.errors), []
            return "the simulator didn't recognise %s (it answered %s)" % (
                ", ".join(repr(c) for c in sent(n)) or "the commands", "; ".join(errs))
        return None

    try:
        # Helper module: its examples ran when the type was loaded (it wouldn't load otherwise)
        if dtype.helpers is not None:
            info = dtype.helper_info
            rep.add("helpers", "EXAMPLES", True, "%d examples pass for %s (%s)" % (
                len(info.get("examples") or ()), ", ".join(sorted(info.get("slots") or {})),
                "sandboxed" if info.get("sandboxed") else "not sandboxed"))
        # Identity
        n = mark()
        if dtype.probe:
            try:
                r = await rt.identify()
                rep.add("identify", dtype.probe, bool(r["match"]),
                        "answer %r %s %r" % (r["response"], "matches" if r["match"] else "does NOT match",
                                             dtype.match) + ("" if r["match"] else
                                                             " (set sim.identity to a real answer)"),
                        sent(n))
            except Exception as exc:
                rep.add("identify", dtype.probe, False, str(exc), sent(n))
        else:
            rep.add("identify", "", None, "no identify.probe")
        # Controls: set a test value, read it back
        for key in dtype.keys("controls"):
            section, name, ch, d = dtype.item(key)
            current = sim.state.get((name, ch))
            try:
                value = test_value(dtype, d, ch, current)
                value = dtype.coerce(d, value, ch)
            except ValueRejected as exc:
                rep.add("set", key, None, "no test value: %s" % exc)
                continue
            n = mark()
            try:
                entry = await rt.set(key, value, session)
            except Exception as exc:
                rep.add("set", key, False, "set %s: %s" % (_show(value), exc), sent(n))
                continue
            bad = sim_refused(n)
            if bad:
                rep.add("set", key, False, bad, sent(n))
                continue
            got, src = entry.get("value"), entry.get("source")
            if d.get("readback") and "field" not in d["readback"] and src == "read" and not _same(got, value, d):
                rep.add("set", key, None, "set %s; the simulator can't encode settings in the %r readout "
                        "(it answers sim.readouts.%s), so it read back %s. Check this one on the instrument."
                        % (_show(value), d["readback"]["readout"], d["readback"]["readout"], _show(got)), sent(n))
            elif src == "read" and not _same(got, value, d):
                rep.add("set", key, False, "set %s, read back %s" % (_show(value), _show(got)), sent(n))
            else:
                how = {"read": "read back", "inferred": "inferred", "assumed": "assumed (no get)"}.get(src, src)
                rep.add("set", key, True, "set %s, %s %s" % (_show(value), how, _show(got)), sent(n))
        # Readouts
        for key in dtype.keys("readouts"):
            section, name, ch, d = dtype.item(key)
            why = rt._unavailable(key) if (d.get("unless") or d.get("only")) else None
            if why:
                rep.add("read", key, None, why)
                continue
            n = mark()
            try:
                entry = await rt.get(key)
            except Exception as exc:
                rep.add("read", key, False, str(exc), sent(n))
                continue
            bad = sim_refused(n)
            value = entry.get("value")
            note = ""
            if value is None and (d.get("accuracy") or d.get("decode")):
                note = " (blank for these settings)"
            rep.add("read", key, not bad, bad or ("%s%s" % (_show(value), note)), sent(n))
        # Actions
        for name, a in dtype.actions.items():
            for ch in (list(dtype.channels) if a.get("per_channel") else [None]):
                label = "%s.%s" % (ch, name) if ch else name
                n = mark()
                try:
                    await rt.action(name, session, ch)
                except Exception as exc:
                    rep.add("action", label, False, str(exc), sent(n))
                    continue
                bad = sim_refused(n)
                rep.add("action", label, not bad, bad or "sent", sent(n))
    finally:
        bus.close()
    return rep.result(ref=dtype.ref, seconds=round(time.time() - started, 2))


async def check(rt, readouts=True):
    """Read-only check of a configured instrument: identify, settings read back, readouts."""
    rep = _Report()
    started = time.time()
    t = rt.t
    if t.probe:
        try:
            r = await rt.identify()
            rep.add("identify", t.probe, bool(r["match"]), "answer %r %s %r" % (
                r["response"], "matches" if r["match"] else "does NOT match", t.match))
        except Exception as exc:
            rep.add("identify", t.probe, False, str(exc))
    else:
        rep.add("identify", "", None, "no identify.probe")
    for key in t.keys("controls"):
        d = t.item(key)[3]
        if not (d.get("get") or d.get("infer") or d.get("readback")):
            rep.add("read setting", key, None, "can't be read back (no get, infer or readback)")
            continue
        try:
            e = await rt.get(key)
            rep.add("read setting", key, e.get("value") is not None, "%s (%s)" % (_show(e.get("value")), e.get("source")))
        except Exception as exc:
            rep.add("read setting", key, False, str(exc))
    if readouts:
        for key in t.keys("readouts"):
            d = t.item(key)[3]
            why = rt._unavailable(key) if (d.get("unless") or d.get("only")) else None
            if why:
                rep.add("read", key, None, why)
                continue
            try:
                e = await rt.get(key)
                rep.add("read", key, True, _show(e.get("value")))
            except Exception as exc:
                rep.add("read", key, False, str(exc))
    if t.error_query:
        try:
            resp = (await rt._transact([("q", t.error_query)]))[0]
            ok = bool(t.error_none) and re.search(t.error_none, resp) is not None
            rep.add("errors", t.error_query, ok, t.error_text(resp))
        except Exception as exc:
            rep.add("errors", t.error_query, False, str(exc))
    return rep.result(instance=rt.id, type=t.ref, seconds=round(time.time() - started, 2))
