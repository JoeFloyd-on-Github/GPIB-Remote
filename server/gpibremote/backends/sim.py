"""Simulated GPIB bus for development and tests.

TypeSimInstrument simulates any instrument from its device-type file: set commands store
values, get commands return them, readouts follow the type's `sim:` hints. SimInstrument is
the older hand-written SCPI state machine, kept for the phase-0 tests.
"""

import math
import random
import re
import struct
import threading

from .base import Backend, GpibError, GpibTimeout


class SimInstrument:
    def __init__(self, idn, values=None, aliases=None, select=None):
        self.idn = idn
        self.values = dict(values or {})      # canonical header -> value string
        self.aliases = dict(aliases or {})    # header spelling -> canonical header
        self.select = select                  # header whose value scopes other headers (e.g. INST:SEL)
        self.outq = []
        self.errors = []
        self.status_byte = 0
        self.remote = False
        self.triggers = 0

    def _key(self, header):
        """Storage key: global headers as is, others scoped to the selected channel."""
        header = self.aliases.get(header.upper(), header.upper())
        if not self.select or header == self.select or header in self.values:
            return header
        return "%s@%s" % (header, self.values.get(self.select, ""))

    def handle(self, line):
        self.remote = True
        for cmd in line.split(";"):
            cmd = cmd.strip()
            if not cmd:
                continue
            header, _, arg = cmd.partition(" ")
            up = header.upper()
            if up == "*IDN?":
                self.outq.append(self.idn)
            elif up == "*CLS":
                self.errors = []
            elif up == "*RST":
                pass
            elif up in ("SYST:ERR?", "SYSTEM:ERROR?"):
                self.outq.append(self.errors.pop(0) if self.errors else '+0,"No error"')
            elif up.endswith("?"):
                key = self._key(up[:-1])
                if key in self.values:
                    self.outq.append(self.values[key])
                else:
                    self.errors.append('-113,"Undefined header"')
            else:
                key = self._key(up)
                self.values[key] = arg.strip().upper() if key == self.select else arg.strip()

    def take_output(self):
        return self.outq.pop(0) if self.outq else None


def e3631a():
    """A simulated Agilent E3631A with the settings seen on the real unit."""
    values = {"INST:SEL": "P6V", "OUTP": "0", "OUTP:TRAC": "0"}
    for ch, imax in (("P6V", "+5.00000000E+00"), ("P25V", "+1.00000000E+00"), ("N25V", "+1.00000000E+00")):
        values["VOLT@" + ch] = "+0.00000000E+00"
        values["CURR@" + ch] = imax
        values["MEAS:VOLT@" + ch] = "+0.00000000E+00"
        values["MEAS:CURR@" + ch] = "+0.00000000E+00"
    aliases = {"INST": "INST:SEL", "INSTRUMENT:SELECT": "INST:SEL", "OUTPUT": "OUTP",
               "VOLTAGE": "VOLT", "CURRENT": "CURR", "INST:NSEL": "INST:SEL"}
    return SimInstrument("HEWLETT-PACKARD,E3631A,0,1.6-5.0-1.0", values, aliases, select="INST:SEL")


def _template_regex(tpl):
    """'VOLT {value}' -> regex with named groups for {value} and {channel}."""
    out, pos = "", 0
    for m in re.finditer(r"\{(value|channel)[^}]*\}", tpl):
        out += re.escape(tpl[pos:m.start()])
        out += r"(?P<value>.+?)" if m.group(1) == "value" else r"(?P<channel>[A-Za-z0-9_]+)"
        pos = m.end()
    return re.compile("^" + out + re.escape(tpl[pos:]) + "$", re.I)


class TypeSimInstrument:
    """An instrument simulated from its device type: sets store values, gets return them."""

    def __init__(self, dtype):
        self.t = dtype
        sim = dtype.raw.get("sim") or {}
        self.identity = sim.get("identity", dtype.title)
        self.sim_readouts = dict(sim.get("readouts") or {})   # per instrument, so tests can change one
        self.channel = next(iter(dtype.channels), None)
        self.state = {}
        for name, d in dtype.controls.items():
            for ch in (list(dtype.channels) if d.get("per_channel") else [None]):
                self.state[(name, ch)] = self._default(d, ch)
        for name, v in (sim.get("state") or {}).items():   # starting values, e.g. points: 201
            for key in [k for k in self.state if k[0] == name]:
                self.state[key] = v
        self.outq, self.errors = [], []
        self.status_byte = 0
        for d in dtype.readouts.values():
            if d.get("ready_bit"):
                self.status_byte |= int(d["ready_bit"])
        self.remote = False
        self.triggers = 0
        self.log = []  # commands received, for tests
        self.problems = []  # helper failures (the type test reports them)
        self.refuse = {}   # tests: command (upper case) -> error it queues instead of taking it
        # set templates, most specific (longest literal text) first so '{value}' alone is tried last
        sets = [(name, d, _template_regex(d["set"])) for name, d in dtype.controls.items()]
        self._sets = sorted(sets, key=lambda s: -len(re.sub(r"\{[^}]*\}", "", s[1]["set"])))
        self._select = _template_regex(dtype.channel_select) if dtype.channel_select else None
        # action commands as sent, for each channel of a per-channel action ({channel.n} filled in)
        self._action_cmds = {dtype.render(c, ch).upper() for a in dtype.actions.values() for c in a["send"]
                             for ch in (list(dtype.channels) if a.get("per_channel") else [None])}

    def _default(self, d, ch):
        kind = d.get("kind")
        if kind == "number":
            lo = self.t.bound(d, "min", ch)
            return 0.0 if lo is None or lo < 0 else lo
        if kind == "bool":
            return False
        if kind == "enum":
            return next(iter(d.get("options") or {}), "")
        return ""

    def _values(self, ch):
        """setting(name) -> the simulated value, for helpers' `needs`."""
        return lambda name: self.state.get((name, ch), self.state.get((name, None)))

    def _token(self, d, value, ch):
        """The token the type sends for a value (a helper's, for a control with encode)."""
        return self.t.format_value(d, value, ch, self._values(ch))

    def _respond(self, d, value, ch=None):
        kind = d.get("kind")
        if d.get("encode"):
            try:
                return self._token(d, value, ch)
            except ValueError as exc:
                self.problems.append("encoding the answer to a get: %s" % exc)
                return ""
        if kind == "number":
            return "%+.8E" % value
        if kind == "bool":
            return "1" if value else "0"
        if kind == "enum":
            return self.t.format_value(d, value)
        return str(value)

    def _readout(self, name, ch, binary=True):
        spec = self.sim_readouts.get(name) or {}
        if "helper" in spec:    # the type's helper builds the answer from the settings
            state = {n: v for (n, c), v in self.state.items() if c is None or c == ch}
            try:
                return self.t.sim_answer(name, state, ch)
            except ValueError as exc:
                self.problems.append("sim.readouts.%s: %s" % (name, exc))
                return ""
        if "sweep" in spec:    # a trace: one value (or a real, imaginary pair) per point
            pts = spec["sweep"]     # the control giving the points, or a fixed number of points
            n = max(2, int(pts if isinstance(pts, int) else
                           self.state.get((pts, ch), self.state.get((pts, None), 0)) or 201))
            fmt = spec.get("complex_when")      # {control: [values]}: pairs while it has one of them
            cplx = spec.get("complex") or bool(fmt) and any(
                str(self.state.get((c, ch), self.state.get((c, None)))).upper() in {str(v).upper() for v in vals}
                for c, vals in fmt.items())
            block = (self.t.readouts.get(name) or {}).get("block")
            is_int = block and self.t.BLOCK_FORMATS[block][1] in ("b", "B", "h", "H")
            ch_idx = list(self.t.channels).index(ch) if ch in (self.t.channels or {}) else 0
            out = []
            for i in range(n):
                x = i / (n - 1)
                if cplx:
                    r, th = 0.85 - 0.6 * x, -6 * math.pi * x
                    out += [r * math.cos(th), r * math.sin(th)]
                elif is_int:
                    code = self.t.BLOCK_FORMATS[block][1]
                    amp = 75 if code in ("b", "B") else 15000
                    mid = 128 if code == "B" else (32768 if code == "H" else 0)
                    v = int(round(mid + amp * math.sin(2 * math.pi * (2 + 0.5 * ch_idx) * x + ch_idx * 0.7)
                                  + random.uniform(-1, 1)))
                    out.append(v)
                else:
                    out.append(-45 + 42 * math.exp(-((x - 0.45) / 0.09) ** 2) + random.uniform(-0.3, 0.3))
            if block and binary:   # binary definite-length block
                order, code, _ = self.t.BLOCK_FORMATS[block]
                data = struct.pack("%s%d%s" % (order, len(out), code), *out)
                return ("#%d%d" % (len(str(len(data))), len(data))).encode("ascii").decode("latin-1") \
                    + data.decode("latin-1")
            return ",".join("%d" % v if is_int else "%+.11E" % v for v in out)
        if "follows" in spec:
            on = self.state.get((spec["when"], None), True) if spec.get("when") else True
            value = self.state.get((spec["follows"], ch), 0.0) if on else 0.0
        elif "value_on" in spec and spec.get("when"):   # e.g. a status register while output is on
            on = self.state.get((spec["when"], None), False)
            value = spec["value_on"] if on else spec.get("value", 0.0)
        else:
            value = spec.get("value", 0.0)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if spec.get("noise"):
                value += random.uniform(-spec["noise"], spec["noise"])
            return "%+.8E" % value if isinstance(value, float) else str(value)
        return str(value)

    def _query(self, cmd):
        t = self.t
        if t.probe and cmd.upper() == t.probe.upper():
            return self.identity
        if t.complete_query and cmd.upper() == t.complete_query.upper():
            return "+1"
        if t.error_query and cmd.upper() == t.error_query.upper():
            if self.errors:
                return self.errors.pop(0)
            return '+0,"No error"' if "," in (t.error_none or ",") else "0"
        for name, d in t.readouts.items():     # a readout's added query (3457A RMATH HIRES)
            add = d.get("add")
            if add and cmd.upper() == t.render(add["query"], self.channel).upper():
                return "%+.8E" % float((self.sim_readouts.get(name) or {}).get("add", 0.0))
        for name, d in t.readouts.items():
            for ch in (list(t.channels) if d.get("per_channel") else [None]):
                q = d.get("query")
                if not q or not ("{channel" in q or ch is None or ch == self.channel):
                    continue
                if cmd.upper() == t.render(q, ch).upper():
                    return self._readout(name, ch)
                if d.get("block"):     # the query on its own (older versions of the type) answers in ASCII
                    inner = next((part for part in t.render(q, ch).split(";") if "?" in part), "").lstrip(":")
                    if inner and cmd.upper() == inner.upper():
                        return self._readout(name, ch, binary=False)
        for name, d in t.controls.items():
            g = d.get("get")
            if not g:
                continue
            for ch in (list(t.channels) if d.get("per_channel") else [None]):
                if cmd.upper() == t.render(g, ch).upper() and (
                        "{channel" in g or ch is None or ch == self.channel):
                    return self._respond(d, self.state[(name, ch)], ch)
        return None

    def handle(self, line):
        self.remote = True
        if ";" in line:     # a readout whose query is a compound command (set the format, read, set it back)
            resp = self._query(line.strip())
            if resp is not None:
                self.log.append(line.strip())
                self.outq.append(resp)
                return
        for cmd in line.split(";"):
            cmd = cmd.strip()
            if not cmd:
                continue
            self.log.append(cmd)
            if cmd.upper() in self.refuse:
                self.errors.append(self.refuse[cmd.upper()])
                continue
            resp = self._query(cmd)
            if resp is not None:
                self.outq.append(resp)
                continue
            if self._select:
                m = self._select.match(cmd)
                if m and m.group("channel").upper() in {c.upper() for c in self.t.channels}:
                    self.channel = next(c for c in self.t.channels if c.upper() == m.group("channel").upper())
                    continue
            if cmd.upper() in self._action_cmds or any(cmd.upper() == c.upper() for c in self.t.init):
                continue
            if not self._set(cmd):
                self.errors.append('-113,"Undefined header"' if "," in (self.t.error_none or ",") else "1")

    def _set(self, cmd):
        for name, d, rx in self._sets:
            m = rx.match(cmd)
            if not m:
                continue
            ch = m.groupdict().get("channel")
            if ch is not None:    # a channel name, or a channel attribute such as {channel.n}
                ch = next((c for c, a in self.t.channels.items() if c.upper() == ch.upper()
                           or ch in (str(v) for v in (a or {}).values())), None)
                if ch is None:
                    continue
            elif d.get("per_channel"):
                ch = self.channel
            token = m.group("value").strip() if "value" in m.groupdict() else ""
            kind = d.get("kind")
            try:
                if d.get("encode"):     # the type's helper says what the token stands for
                    value = self.t.decode_token(d, token, ch, self._values(ch))
                    if self._token(d, value, ch) != token:
                        continue
                elif kind == "number":
                    value = float(token)
                elif kind == "bool":
                    tokens = {str(self.t.format_value(d, True)).upper(): True,
                              str(self.t.format_value(d, False)).upper(): False}
                    value = tokens[token.upper()]
                elif kind == "enum":
                    value = next(n for n in d["options"] if self.t.format_value(d, n).upper() == token.upper())
                else:
                    value = token
            except (ValueError, KeyError, StopIteration) as exc:
                if getattr(exc, "code", None) == "helper_error":
                    self.problems.append("controls.%s.encode: %s" % (name, exc))
                continue
            self.state[(name, ch)] = value
            return True
        return False

    def take_output(self):
        if self.outq:
            return self.outq.pop(0)
        # A free-running meter: addressed to talk with nothing asked, it sends its present reading.
        talk = next((n for n, d in self.t.readouts.items() if d.get("read") and not d.get("query")), None)
        return self._readout(talk, None) if talk else None


class SimBackend(Backend):
    name = "sim"

    def __init__(self, board=0, instruments=None, virtual=False):
        super().__init__(board)
        self.instruments = dict(instruments) if instruments is not None else {5: e3631a()}
        self.virtual = virtual      # the server's simulated board (config sim_board), beside real ones
        self._lock = threading.Lock()

    def info(self):
        return dict(super().info(), virtual=self.virtual)

    def place(self, pad, dtype):
        """Put a simulated instrument built from dtype at pad, for an instance there. Instruments
        the configuration named stay; one placed earlier for another type version is replaced.
        Only on the virtual board: on a simulated bench an empty address stays empty (offline)."""
        if not self.virtual:
            return
        with self._lock:
            old = self.instruments.get(pad)
            if old is None or (getattr(old, "placed", False) and old.t.ref != dtype.ref):
                inst = TypeSimInstrument(dtype)
                inst.placed = True
                self.instruments[pad] = inst

    def unplace(self, pad):
        with self._lock:
            if getattr(self.instruments.get(pad), "placed", False):
                del self.instruments[pad]

    def _inst(self, pad):
        inst = self.instruments.get(pad)
        if inst is None:
            raise GpibError("no listener at %d" % pad, code="ENOL")
        return inst

    def write(self, pad, sad, data, timeout=3.0):
        with self._lock:
            self._inst(pad).handle(data.decode("latin-1").strip())

    def read(self, pad, sad, max_bytes=1 << 20, timeout=3.0):
        with self._lock:
            out = self._inst(pad).take_output()
        if out is None:
            raise GpibTimeout("read from %d failed: EABO (timeout)" % pad, code="EABO")
        return (out + "\n").encode("latin-1")[:max_bytes]

    def clear(self, pad, sad):
        with self._lock:
            self._inst(pad).outq = []

    def local(self, pad, sad):
        with self._lock:
            self._inst(pad).remote = False

    def trigger(self, pad, sad):
        with self._lock:
            self._inst(pad).triggers += 1

    def serial_poll(self, pad, sad, timeout=3.0):
        with self._lock:
            return self._inst(pad).status_byte

    def listeners(self, pads=range(1, 31)):
        return [p for p in pads if p in self.instruments]

    def interface_clear(self):
        pass
