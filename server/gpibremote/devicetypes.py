"""Device types: the human-editable model of an instrument (see docs/device-type-format.md).

A type file is YAML. This module validates it, and turns values into command strings and
instrument responses into values. It does no I/O.
"""

import hashlib
import re
import struct

import yaml

SCHEMA = 1
KINDS = ("number", "bool", "enum", "text")
PARSERS = ("number", "int", "bool", "text", "enum", "list")
TYPE_NAME = re.compile(r"^[a-z0-9][a-z0-9_\-]*(\.[a-z0-9][a-z0-9_\-]*)+$")
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_FLOAT = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TRUE = {"1", "ON", "TRUE", "YES"}
_FALSE = {"0", "OFF", "FALSE", "NO"}


class TypeError_(ValueError):
    """Invalid type file; `errors` is a list of 'path: message' strings."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


class ValueRejected(ValueError):
    """A value a client tried to set is not acceptable (wrong kind, out of range)."""


def version_key(v):
    m = VERSION.match(v)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def content_hash(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


HELPER_SEPARATOR = "\n\0helpers\0\n"     # between the YAML and the helper source in the type's hash
MAX_ENCODED = 256                       # longest token a helper may encode a setting as


def parse_seconds(v, default=None):
    """Accept 2, 2.5, '2s', '500ms', '1min'."""
    if v is None:
        return default
    if isinstance(v, bool):
        raise ValueError("not a duration: %r" % v)
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r"^\s*([0-9.]+)\s*(ms|s|min)?\s*$", str(v))
    if not m:
        raise ValueError("not a duration: %r" % v)
    n = float(m.group(1))
    return n / 1000 if m.group(2) == "ms" else n * 60 if m.group(2) == "min" else n


# ---------------------------------------------------------------------------------------------
class DeviceType:
    """A validated device type. `raw` is the parsed YAML; `text` the original file contents;
    `helper_source` its helper module's source, if it has one (docs/design-device-helpers.md)."""

    def __init__(self, text, builtin=False, helpers=None):
        self.text = text
        helpers = helpers or None
        self.helper_source = helpers
        self.hash = content_hash(text if helpers is None else text + HELPER_SEPARATOR + helpers)
        self.builtin = builtin
        try:
            raw = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise TypeError_(["yaml: %s" % exc])
        errors = validate(raw)
        if errors:
            raise TypeError_(errors)
        self.helpers = None         # the helpers.Module
        self.helper_info = None     # what the module declares (functions, slots, examples)
        self.helper_params = {}
        errors = self._load_helpers(raw, helpers, builtin)
        if errors:
            raise TypeError_(errors)
        self.raw = raw
        self.name = raw["type"]
        self.version = raw["version"]
        self.ref = "%s@%s" % (self.name, self.version)
        self.title = raw.get("title", self.name)
        self.verified = bool(raw.get("verified", False))
        conn = raw.get("connection") or {}
        self.eos = conn.get("eos", "\n")
        self.write_termination = conn.get("write_termination", "\n")
        self.timeout = parse_seconds(conn.get("timeout"), 3.0)
        self.delay = parse_seconds(conn.get("delay"), 0.0)
        ident = raw.get("identify") or {}
        self.probe = ident.get("probe")
        self.match = ident.get("match")
        errs = raw.get("errors") or {}
        self.error_query = errs.get("query")
        self.error_none = errs.get("none")
        self.check_errors = bool(errs.get("check_after_set", False))
        self.error_codes = {int(k): str(v) for k, v in (errs.get("codes") or {}).items()}
        comp = raw.get("complete") or {}
        self.complete_query = comp.get("query")           # e.g. *OPC?: answers once commands finish
        self.complete_timeout = parse_seconds(comp.get("timeout"), 30.0)
        ch = raw.get("channels") or {}
        self.channel_select = ch.get("select")
        self.channels = dict(ch.get("list") or {})
        self.controls = dict(raw.get("controls") or {})
        self.readouts = dict(raw.get("readouts") or {})
        self.actions = dict(raw.get("actions") or {})
        self.safe_off = list(raw.get("safe_off") or [])
        # readout name -> controls whose value is decoded from it (controls.*.infer / readback)
        self.inferred_by = {}
        for cname, d in self.controls.items():
            spec = d.get("readback") or d.get("infer")
            if spec:
                self.inferred_by.setdefault(spec["readout"], []).append(cname)
        # readout name -> readouts decoded from it (readouts.*.decode), e.g. status bits
        self.decoded_by = {}
        for rname, d in self.readouts.items():
            src = d.get("decode") or d.get("accuracy")
            if isinstance(src, dict):
                self.decoded_by.setdefault(src["readout"], []).append(rname)
        self.restore = bool(raw.get("restore", False))
        self.display = raw.get("display") or None
        self.init = list(raw.get("init") or [])

    # -- helpers (docs/design-device-helpers.md) -------------------------------
    def _load_helpers(self, raw, source, builtin):
        """Check the helper module against the YAML: run it (in the sandbox) to see what it
        declares, and its examples. Returns a list of problems."""
        if "helpers" not in raw:
            return ["helpers: a helper module was given, but the type has no helpers: section"] if source else []
        if not source:
            return ["helpers: the type needs its helper module (%s.helpers.py)" % raw.get("version")]
        from . import helpers as H
        if len(source.encode("utf-8")) > H.MAX_SOURCE:
            return ["helpers: the module is over %d KB" % (H.MAX_SOURCE // 1024)]
        host = H.host()
        why = host.refusal(builtin)
        if why:
            return ["helpers: %s" % why]
        mod = host.module(source)
        try:
            info = mod.inspect()
        except H.HelperFailure as exc:
            return ["helpers: %s" % exc]
        if "error" in info:
            err = info["error"]
            return ["helpers: the module doesn't load: %s: %s" % (err.get("type"), err.get("msg"))
                    + _tb_line(err.get("tb"))]
        e = check_helper_module(raw, info)
        if not e:
            self.helpers, self.helper_info = mod, info
            self.helper_params = dict((raw["helpers"] or {}).get("params") or {})
        return e

    def helper_ctx(self, spec, channel=None, setting=None):
        """The `ctx` a helper function gets: plain data, nothing it can call back with."""
        ctx = {"type": getattr(self, "ref", None), "params": self.helper_params, "channel": None, "settings": {}}
        if channel is not None:
            ctx["channel"] = dict(self.channels.get(channel) or {}, name=channel)
        for name in (spec.get("needs") or ()):
            ctx["settings"][name] = setting(name) if setting else None
        return ctx

    def call_helper(self, fn, arg, ctx):
        """Call one of the type's helper functions (HelperFailure on failure)."""
        return self.helpers.call(fn, arg, ctx)

    def fields_value(self, rname, reading, channel=None, setting=None):
        """readouts.X.fields: the named values a helper decodes from a reading (a dict).
        Raises HelperFailure (code bad_response for the helper's own HelperError)."""
        from .helpers import HelperFailure
        spec = self.readouts[rname]["fields"]
        try:
            out = self.call_helper(spec["helper"], reading, self.helper_ctx(spec, channel, setting))
        except HelperFailure as exc:
            if exc.code == "helper":
                raise HelperFailure("bad_response", "%s: %s" % (rname, exc))
            raise
        if not isinstance(out, dict) or not all(isinstance(k, str) for k in out):
            raise HelperFailure("helper_error", "%s returned %s, not a mapping of field names to values"
                                % (spec["helper"], type(out).__name__))
        return out

    def sim_answer(self, rname, state, channel=None):
        """sim.readouts.X: {helper}: the simulator's answer for its settings (state: {control: value})."""
        spec = (self.raw.get("sim") or {}).get("readouts", {}).get(rname) or {}
        ctx = self.helper_ctx(spec, channel)
        ctx["settings"] = dict(state)
        out = self.call_helper(spec["helper"], state, ctx)
        if not isinstance(out, str):
            from .helpers import HelperFailure
            raise HelperFailure("helper_error", "%s returned %s, not text" % (spec["helper"], type(out).__name__))
        return out

    def _encode(self, d, value, channel, setting):
        """controls.X.encode: the helper's token for a value, checked before it can reach the bus."""
        from .helpers import HelperFailure
        spec = d["encode"]
        try:
            tok = self.call_helper(spec["helper"], value, self.helper_ctx(spec, channel, setting))
        except HelperFailure as exc:
            if exc.code == "helper":
                raise ValueRejected(str(exc))
            raise
        if not isinstance(tok, str):
            raise ValueRejected("%s returned %s, not text" % (spec["helper"], type(tok).__name__))
        bad = [c for c in tok if not " " <= c <= "~"]
        if bad:
            raise ValueRejected("%s returned %r, which has a character that isn't printable ASCII (%r)"
                                % (spec["helper"], tok[:40], bad[0]))
        for term in (self.write_termination, self.eos):
            if term and any(c in tok for c in term):
                raise ValueRejected("%s returned %r, which has the instrument's terminator in it"
                                    % (spec["helper"], tok[:40]))
        if len(tok) > MAX_ENCODED:
            raise ValueRejected("%s returned %d characters (at most %d)" % (spec["helper"], len(tok), MAX_ENCODED))
        if spec.get("pattern") and not re.fullmatch(spec["pattern"], tok):
            raise ValueRejected("%s returned %r, which doesn't match %r" % (spec["helper"], tok, spec["pattern"]))
        return tok

    def decode_token(self, d, token, channel=None, setting=None):
        """controls.X.encode.inverse: the value a token stands for (the simulator uses it)."""
        from .helpers import HelperFailure
        spec = d["encode"]
        try:
            v = self.call_helper(spec["inverse"], token, self.helper_ctx(spec, channel, setting))
        except HelperFailure as exc:
            if exc.code == "helper":
                raise ValueRejected(str(exc))
            raise
        return self.coerce(d, v, channel)

    # -- keys ---------------------------------------------------------------
    def split_key(self, key):
        """'P6V.voltage' -> ('P6V', 'voltage'); 'output' -> (None, 'output')."""
        if "." in key:
            ch, name = key.split(".", 1)
            return ch, name
        return None, key

    def item(self, key):
        """Return (section, name, channel, definition) for a control/readout key."""
        ch, name = self.split_key(key)
        for section in ("controls", "readouts"):
            d = getattr(self, section).get(name)
            if d is not None:
                if bool(d.get("per_channel")) != (ch is not None):
                    raise KeyError("%s %r %s a channel" % (
                        section[:-1], name, "needs" if d.get("per_channel") else "takes no"))
                if ch is not None and ch not in self.channels:
                    raise KeyError("unknown channel %r" % ch)
                return section, name, ch, d
        raise KeyError("unknown key %r" % key)

    def keys(self, section):
        """All concrete keys of a section, expanding per-channel items."""
        out = []
        for name, d in getattr(self, section).items():
            if d.get("per_channel"):
                out += ["%s.%s" % (ch, name) for ch in self.channels]
            else:
                out.append(name)
        return out

    def item_per_channel(self, name):
        """True if the control or readout `name` is per channel."""
        d = self.controls.get(name) or self.readouts.get(name) or {}
        return bool(d.get("per_channel"))

    # -- commands -------------------------------------------------------------
    def select_cmd(self, channel):
        if channel is None or not self.channel_select:
            return None
        return self.render(self.channel_select, channel)

    def render(self, template, channel=None, value=None):
        """Fill a command template: {value}, {channel} and channel attributes {channel.attr}."""
        if channel is not None and "{channel." in template:
            attrs = self.channels.get(channel) or {}
            template = re.sub(r"\{channel\.([A-Za-z_]\w*)\}",
                              lambda m: str(attrs.get(m.group(1), "")).replace("{", "{{").replace("}", "}}"),
                              template)
        return template.format(channel=channel, value=value)

    def bound(self, d, which, channel):
        """Resolve a min/max that may reference a channel attribute ('{channel.vmax}')."""
        v = d.get(which)
        if isinstance(v, str):
            m = re.match(r"^\{channel\.([A-Za-z_][A-Za-z0-9_]*)\}$", v.strip())
            if not m:
                raise ValueError("bad bound %r" % v)
            v = (self.channels.get(channel) or {}).get(m.group(1))
        return None if v is None else float(v)

    def status_spec(self, cname):
        """(spec, source) for a control decoded from a status readout, else (None, None)."""
        d = self.controls[cname]
        if d.get("readback"):
            return d["readback"], "read"
        if d.get("infer"):
            return d["infer"], "inferred"
        return None, None

    def status_value(self, cname, reading, fields=None):
        """Decode a control's value from its status readout's value (None if it can't be told).

        Each case tests one byte of a text readout (`byte`, counted from 1) or the integer value:
        `equals` the whole value, `set` bits all 1, `clear` bits all 0, `any` at least one bit 1.
        The first case that matches gives the value; otherwise `default`. With `field`, the value
        is that field of the readout's helper `fields` (passed in, worked out once per reading)."""
        spec, _ = self.status_spec(cname)
        d = self.controls[cname]
        if "field" in spec:
            v = None if fields is None else fields.get(spec["field"])
            return None if v is None else self.coerce(d, v)
        cases = spec.get("cases")
        if cases is None:   # infer: {readout, any_bits} (on while any of those bits is set)
            spec = {"cases": [{"any": spec["any_bits"], "value": True}], "default": False}
        found, value = _match_cases(spec, reading)
        return None if not found else self.coerce(d, value)

    def decode_value(self, rname, reading, setting=None, fields=None):
        """A decoded readout's value (readouts.X.decode or .accuracy) from its source readout's value.
        setting(control name) -> that control's state entry {value, t, source} or None. fields:
        the source readout's helper fields, for a decode with `field`."""
        d = self.readouts[rname]
        if "accuracy" in d:
            return self.accuracy_value(rname, reading, setting or (lambda name: None))
        spec = d["decode"]
        if "field" in spec:
            v = None if fields is None else fields.get(spec["field"])
            if v is None:
                return None
            if d.get("parse") == "bool":
                return self.coerce({"kind": "bool"}, v)
            if d.get("parse") == "number":
                return self.coerce({"kind": "number"}, v)
            return str(v)
        if "bits" in spec:     # the names of the bits that are set, e.g. "CV, NORM"
            if isinstance(reading, bool) or not isinstance(reading, int):
                return None
            names = [str(name) for bit, name in sorted(spec["bits"].items(), key=lambda kv: int(kv[0]))
                     if reading & int(bit)]
            return ", ".join(names) if names else str(spec.get("none", "none"))
        found, value = _match_cases(spec, reading)
        if not found:
            return None
        if d.get("parse") == "bool":
            return self.coerce({"kind": "bool"}, value)
        return str(value)

    def accuracy_value(self, rname, reading, setting):
        """The uncertainty of a reading (readouts.X.accuracy): % of reading plus counts.

        The table is picked by one control (the function), the counts column by another (the
        integration time: the largest column at or below its value), the range from the range
        control while a fixed range was set after the function and autorange, else from the
        reading, and a row's band from a control (the expected AC frequency) or from the reading.
        None when something needed isn't known or the spec doesn't cover it."""
        spec = self.readouts[rname]["accuracy"]
        if isinstance(reading, bool) or not isinstance(reading, (int, float)):
            return None

        def entry(key):
            return setting(spec[key]) if spec.get(key) else None

        def num(key):
            e = entry(key)
            return _number(e.get("value")) if e else None

        e = entry("table")
        name = None if e is None else e.get("value")
        table = next((t for k, t in spec["tables"].items() if str(k).upper() == str(name).upper()), None)
        if table is None:
            return None
        rows = list(table["rows"])
        cols = table.get("columns") or {}
        idx = per_range = None
        if cols:
            c = num("column")
            if c is None:
                return None
            fits = [k for k in cols if float(k) <= c * (1 + 1e-9)]
            if not fits:
                return None
            key = max(fits, key=float)
            idx, per_range = list(cols).index(key), float(cols[key])
        rng = None
        ranges = sorted({float(r) for row in rows for r in _as_list(row.get("range"))})
        if ranges:
            rng = self._accuracy_range(spec, table, ranges, reading, entry)
            if rng is None:
                return None
            rows = [r for r in rows if "range" not in r or rng in [float(x) for x in _as_list(r["range"])]]
        if any("band" in r for r in rows):
            f = abs(reading) if table.get("band_by") == "reading" else num("band")
            if f is None:
                return None
            row = _pick_band([r for r in rows if "band" in r], f)
        else:
            row = rows[0] if rows else None
        if row is None:
            return None
        u = abs(reading) * float(row.get("pct", 0)) / 100.0
        if cols:
            if row["counts"][idx] is None:      # the manual has no figure for this column
                return None
            u += float(row["counts"][idx]) * rng / per_range
        return u

    @staticmethod
    def _accuracy_range(spec, table, ranges, reading, entry):
        """The range a reading was taken on: a fixed range as set, else the smallest that holds it."""
        over = float(table.get("overrange", spec.get("overrange", 1.0)))

        def fit(x):
            return next((r for r in ranges if abs(x) <= r * over * (1 + 1e-9)), None)
        def when(e):    # the order of the set that last changed it (0: never set)
            return e.get("order", 0)
        fixed = entry("range")      # only a range set through the server; one read back may be autorange's
        if fixed and when(fixed) and _number(fixed.get("value")) is not None:
            later = []      # a function change or autorange on since then undoes a fixed range
            for k in ("table", "autorange"):
                e = entry(k)
                if e and when(e) > when(fixed) and (k == "table" or e.get("value") is True):
                    later.append(k)
            if not later:
                return fit(_number(fixed["value"])) or ranges[-1]
        return fit(reading)

    def error_text(self, response):
        """An error-queue answer with the meaning of its code (errors.codes) added."""
        m = re.search(r"-?\d+", response or "")
        meaning = self.error_codes.get(int(m.group(0))) if m else None
        return "%s (%s)" % (response, meaning) if meaning else response

    def coerce(self, d, value, channel=None, limits=None):
        """Check a client value against a control definition; return the canonical value."""
        kind = d.get("kind", "text")
        if kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                try:
                    value = float(str(value))
                except ValueError:
                    raise ValueRejected("expected a number, got %r" % (value,))
            value = float(value)
            lo, hi = self.bound(d, "min", channel), self.bound(d, "max", channel)
            if limits:
                lo = limits[0] if lo is None else max(lo, limits[0])
                hi = limits[1] if hi is None else min(hi, limits[1])
            if (lo is not None and value < lo) or (hi is not None and value > hi):
                raise ValueRejected("%g outside %s..%s%s" % (
                    value, "-inf" if lo is None else "%g" % lo, "inf" if hi is None else "%g" % hi,
                    " (instance limit)" if limits else ""))
            return value
        if kind == "bool":
            if isinstance(value, bool):
                return value
            s = str(value).strip().upper()
            if s in _TRUE:
                return True
            if s in _FALSE:
                return False
            raise ValueRejected("expected on/off, got %r" % (value,))
        if kind == "enum":
            opts = d.get("options") or {}
            for name in opts:
                if str(value).upper() == str(name).upper():
                    return name
            v = _number(value)
            if v is not None:   # numeric options (integration times): 10.0 is '10'
                for name in opts:
                    n = _number(name)
                    if n is not None and abs(n - v) <= 1e-9 * max(abs(n), abs(v)):
                        return name
            raise ValueRejected("expected one of %s, got %r" % (", ".join(opts), value))
        return str(value)

    def format_value(self, d, value, channel=None, setting=None):
        """Canonical value -> the token substituted for {value} in the set template. A control
        with `encode` gets it from its helper (setting(name) -> value, for the helper's `needs`)."""
        if d.get("encode"):
            return self._encode(d, value, channel, setting)
        kind = d.get("kind", "text")
        if kind == "number":
            fmt = d.get("format")
            if fmt:
                return fmt % value
            return ("%.10g" % value) if value != int(value) or abs(value) >= 1e15 else str(int(value))
        if kind == "bool":
            tokens = d.get("values") or {}
            # YAML 1.1 reads unquoted on/off keys as booleans, so accept either spelling.
            tok = tokens.get("on" if value else "off", tokens.get(bool(value), "1" if value else "0"))
            return {True: "1", False: "0"}.get(tok, str(tok)) if isinstance(tok, bool) else str(tok)
        if kind == "enum":
            opt = (d.get("options") or {}).get(value) or {}
            return str(opt.get("token", value))
        return str(value)

    def parse(self, d, text, channel=None, setting=None):
        """Instrument response text -> value, using the item's `parse` (default from its kind)."""
        p = d.get("parse") or {"number": "number", "bool": "bool", "enum": "enum"}.get(d.get("kind"), "number")
        text = text.strip()
        if isinstance(p, dict) and "helper" in p:
            return self._parse_helper(d, p, text, channel, setting)
        if isinstance(p, dict):  # {regex: '...'} then the kind's own parser on group 1
            m = re.search(p["regex"], text)
            if not m:
                raise ValueError("response %r does not match %r" % (text, p["regex"]))
            text = m.group(1) if m.groups() else m.group(0)
            p = p.get("as", "number")
        if p == "list":     # comma-separated numbers (a trace)
            try:
                return [float(x) for x in text.split(",") if x.strip()]
            except ValueError:
                raise ValueError("not a list of numbers: %r..." % text[:40])
        if p in ("number", "int"):
            m = _FLOAT.search(text)
            if not m:
                raise ValueError("no number in response %r" % text)
            return int(float(m.group(0))) if p == "int" else float(m.group(0))
        if p == "bool":
            s = text.upper()
            if s in _TRUE or _FLOAT.fullmatch(s) and float(s) != 0:
                return True
            if s in _FALSE or _FLOAT.fullmatch(s):
                return False
            raise ValueError("not a boolean response: %r" % text)
        if p == "enum":
            for name, opt in (d.get("options") or {}).items():
                opt = opt or {}
                if "match" in opt and re.search(opt["match"], text):
                    return name
                if text.upper() == str(opt.get("response", opt.get("token", name))).upper():
                    return name
            for name, opt in (d.get("options") or {}).items():     # the option's own name or token
                if text.upper() in (str(name).upper(), str((opt or {}).get("token", name)).upper()):
                    return name
            v = _number(text) if _FLOAT.fullmatch(text) else None
            if v is not None:   # a number ('1.0000000E+00' for option '1' or response 1)
                for name, opt in (d.get("options") or {}).items():
                    n = _number((opt or {}).get("response", (opt or {}).get("token", name)))
                    if n is not None and abs(n - v) <= 1e-9 * max(abs(n), abs(v)):
                        return name
            raise ValueError("unknown enum response %r" % text)
        return text

    def _parse_helper(self, d, p, text, channel, setting):
        """parse: {helper}: the helper's value, checked like any other (ValueError if it doesn't fit)."""
        from .helpers import HelperFailure
        try:
            v = self.call_helper(p["helper"], text, self.helper_ctx(p, channel, setting))
        except HelperFailure as exc:
            if exc.code == "helper":
                raise HelperFailure("bad_response", str(exc))
            raise
        if "kind" in d:     # a control: the value must be one it can take
            try:
                return self.coerce(d, v, channel)
            except ValueRejected as exc:
                raise ValueError("%s gave %r: %s" % (p["helper"], v, exc))
        ok = isinstance(v, (int, float, str)) or (
            isinstance(v, list) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v))
        if not ok:
            raise ValueError("%s gave %r: a reading is a number, text, true/false or a list of numbers"
                             % (p["helper"], v))
        return v

    BLOCK_FORMATS = {"float32": (">", "f", 4), "float64": (">", "d", 8),
                     "float32_swapped": ("<", "f", 4), "float64_swapped": ("<", "d", 8),
                     "int8": (">", "b", 1), "uint8": (">", "B", 1),
                     "int16": (">", "h", 2), "uint16": (">", "H", 2),
                     "int16_swapped": ("<", "h", 2), "uint16_swapped": ("<", "H", 2)}

    def parse_block(self, d, data):
        """The data bytes of a binary block (IEEE 488.2 definite length) -> list of numbers."""
        order, code, size = self.BLOCK_FORMATS[d["block"]]
        if len(data) % size:
            raise ValueError("block of %d bytes isn't a whole number of %d-byte values" % (len(data), size))
        return [float(v) for v in struct.unpack("%s%d%s" % (order, len(data) // size, code), data)]

    def describe(self):
        """The model sent to clients (everything needed to render menus and panels)."""
        return {"type": self.name, "version": self.version, "ref": self.ref, "hash": self.hash,
                "title": self.title, "verified": self.verified, "builtin": self.builtin,
                "manufacturer": self.raw.get("manufacturer"), "model": self.raw.get("model"),
                "description": self.raw.get("description"),
                "channels": self.channels, "readouts": self.readouts,
                # enum options keep the type's order (clients' JSON objects put "1", "10" first)
                "controls": {k: dict(v, order=list(v["options"])) if isinstance(v.get("options"), dict) else v
                             for k, v in self.controls.items()},
                "actions": {k: {kk: vv for kk, vv in v.items() if kk != "send"}
                            for k, v in self.actions.items()},
                "menu": self.raw.get("menu") or [], "panel": self.raw.get("panel"),
                "identify": {"probe": self.probe, "match": self.match},
                "has_safe_off": bool(self.safe_off), "roles": self.raw.get("roles") or {},
                "display": self.display, "restore": self.restore,
                "helpers": None if self.helpers is None else {
                    "hash": self.helpers.hash, "functions": self.helper_info.get("functions"),
                    "slots": self.helper_info.get("slots")}}


def _number(v):
    """v as a float, or None (bools and text that isn't a number)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _as_list(v):
    return [] if v is None else list(v) if isinstance(v, (list, tuple)) else [v]


def _pick_band(rows, f):
    """The row whose band [lo, hi] holds f; in a gap between bands, the next band up. Where bands
    overlap, the one starting highest (the 3457A's fast-filter row from 400 Hz)."""
    below = [r for r in rows if float(r["band"][0]) <= f]
    if not below:
        return None
    row = max(below, key=lambda r: float(r["band"][0]))
    if f <= float(row["band"][1]) * (1 + 1e-9):
        return row
    above = [r for r in rows if float(r["band"][0]) > f]
    return min(above, key=lambda r: float(r["band"][0])) if above else None


def _match_cases(spec, reading):
    """(found, value) for a status decoding spec {byte?, cases, default?} and a readout value.

    Each case tests one byte of a text readout (`byte`, counted from 1) or the integer value:
    `equals` the whole value, `set` bits all 1, `clear` bits all 0, `any` at least one bit 1.
    The first case that matches gives the value; otherwise `default` (not found without one)."""
    for case in spec.get("cases") or ():
        b = case.get("byte", spec.get("byte"))
        if b:
            if not isinstance(reading, str) or len(reading) < b:
                return False, None
            v = ord(reading[b - 1])
        elif isinstance(reading, bool) or not isinstance(reading, int):
            return False, None
        else:
            v = reading
        if "equals" in case and v != case["equals"]:
            continue
        if "set" in case and v & case["set"] != case["set"]:
            continue
        if "clear" in case and v & case["clear"]:
            continue
        if "any" in case and not v & case["any"]:
            continue
        return True, case["value"]
    if "default" in spec and spec["default"] is not None:
        return True, spec["default"]
    return False, None


# ---------------------------------------------------------------------------------------------
def _check_template(errors, path, tpl, allowed):
    if not isinstance(tpl, str):
        errors.append("%s: must be a string" % path)
        return
    for field in re.findall(r"\{([^{}:!]*)", tpl):
        if field.split(".")[0] not in allowed:
            errors.append("%s: unknown placeholder {%s} (allowed: %s)" % (path, field, ", ".join(allowed)))


# Roles: what a type can stand in for in a test script (see docs/device-type-format.md, "Roles").
# Each field names one of the type's controls (c), readouts (r) or actions (a).
ROLE_FIELDS = {
    "supply": {"voltage": "c", "current": "c", "output": "c", "v_meas": "r", "i_meas": "r",
               "ovp": "c", "channel": None},
    "meter": {"function": "c", "functions": None, "ranges": None, "reading": "r", "range": "c", "autorange": "c",
              "nplc": "c", "autozero": "c", "offset_comp": "c", "autocal": "a", "reset": "a"},
    "thermometer": {"temperature": "r", "unit": None},
}
ROLE_REQUIRED = {"supply": ("voltage", "current", "output"), "meter": ("reading",),
                 "thermometer": ("temperature",)}
METER_FUNCTIONS = ("dcv", "acv", "acdcv", "dci", "aci", "acdci", "ohm2", "ohm4", "freq", "period",
                   "temp", "cap", "diode", "cont")


def _check_roles(e, raw, channels):
    roles = raw.get("roles")
    if roles is None:
        return
    if not isinstance(roles, dict):
        e.append("roles: must be a mapping")
        return
    sections = {"c": raw.get("controls") or {}, "r": raw.get("readouts") or {}, "a": raw.get("actions") or {}}
    what = {"c": "control", "r": "readout", "a": "action"}
    for role, spec in roles.items():
        p = "roles.%s" % role
        fields = ROLE_FIELDS.get(role)
        if fields is None:
            e.append("%s: unknown role (one of %s)" % (p, ", ".join(ROLE_FIELDS)))
            continue
        if not isinstance(spec, dict):
            e.append("%s: must be a mapping" % p)
            continue
        for f in ROLE_REQUIRED[role]:
            if f not in spec:
                e.append("%s.%s: required" % (p, f))
        for f, v in spec.items():
            if f not in fields:
                e.append("%s.%s: unknown field (one of %s)" % (p, f, ", ".join(fields)))
                continue
            sec = fields[f]
            if sec:
                if not isinstance(v, str) or v not in (sections[sec] if isinstance(sections[sec], dict) else {}):
                    e.append("%s.%s: must name one of the type's %ss" % (p, f, what[sec]))
            elif f == "channel":
                if v not in channels:
                    e.append("%s.channel: not a listed channel" % p)
            elif f == "unit":
                if v not in ("C", "F", "K"):
                    e.append("%s.unit: C, F or K" % p)
            elif f == "functions":
                fn = (raw.get("controls") or {}).get(spec.get("function")) or {}
                opts = fn.get("options") or {}
                if not isinstance(v, dict):
                    e.append("%s.functions: a mapping of standard name to option" % p)
                    continue
                for std, opt in v.items():
                    if std not in METER_FUNCTIONS:
                        e.append("%s.functions.%s: not a standard function (%s)" % (p, std, ", ".join(METER_FUNCTIONS)))
                    elif opt not in opts:
                        e.append("%s.functions.%s: %r is not an option of %s" % (p, std, opt, spec.get("function")))
        if role == "meter" and isinstance(spec.get("ranges"), dict):
            rc = (raw.get("controls") or {}).get(spec.get("range")) or {}
            ropts = rc.get("options") or {}
            if rc.get("kind") != "enum":
                e.append("%s.ranges: needs range, an enum control" % p)
            for std, table in spec["ranges"].items():
                if std not in METER_FUNCTIONS:
                    e.append("%s.ranges.%s: not a standard function" % (p, std))
                elif not isinstance(table, dict) or not table:
                    e.append("%s.ranges.%s: a mapping of range option to full scale" % (p, std))
                else:
                    for opt, fs in table.items():
                        if opt not in ropts:
                            e.append("%s.ranges.%s: %r is not an option of %s" % (p, std, opt, spec.get("range")))
                        elif isinstance(fs, bool) or not isinstance(fs, (int, float)) or fs <= 0:
                            e.append("%s.ranges.%s.%s: a positive full-scale value" % (p, std, opt))
        elif role == "meter" and "ranges" in spec:
            e.append("%s.ranges: a mapping of standard function to {range option: full scale}" % p)
        if role == "meter" and "functions" in spec and "function" not in spec:
            e.append("%s.function: required with functions" % p)


_CASE_KEYS = {"equals", "set", "clear", "any", "byte", "value"}


def _check_status(e, p, d, readouts, key):
    """controls.X.infer / readback: a setting decoded from a status readout (see status_value)."""
    spec = d[key]
    path = "%s.%s" % (p, key)
    if d.get("get"):
        e.append("%s: not with get (the instrument reports it)" % path)
    if "infer" in d and "readback" in d:
        e.append("%s: use infer or readback, not both" % p)
    if not isinstance(spec, dict) or not isinstance(spec.get("readout"), str):
        e.append("%s: needs readout" % path)
        return
    rd = readouts.get(spec["readout"])
    if not isinstance(rd, dict):
        e.append("%s.readout: no such readout %r" % (path, spec["readout"]))
        rd = None
    elif bool(rd.get("per_channel")) != bool(d.get("per_channel")):
        e.append("%s.readout: per_channel must match the control's" % path)
    if "field" in spec:     # a field of the readout's helper fields (readouts.X.fields)
        if set(spec) - {"readout", "field"}:
            e.append("%s: with field, only readout and field (unknown: %s)"
                     % (path, ", ".join(sorted(set(spec) - {"readout", "field"}))))
        if not isinstance(spec["field"], str) or not KEY.match(spec["field"]):
            e.append("%s.field: a field name (letters, digits, _)" % path)
        if rd is not None and not isinstance(rd.get("fields"), dict):
            e.append("%s.readout: %r has no helper fields (readouts.%s.fields)" % (path, spec["readout"], spec["readout"]))
        return
    if "any_bits" in spec:     # the original form: an on/off setting, on while any bit is set
        if key != "infer" or set(spec) != {"readout", "any_bits"}:
            e.append("%s: needs exactly readout and any_bits (or readout and cases)" % path)
        if d.get("kind") != "bool":
            e.append("%s: only for kind bool" % path)
        if rd is not None and rd.get("parse") != "int":
            e.append("%s.readout: %r must have parse: int" % (path, spec["readout"]))
        bits = spec["any_bits"]
        if isinstance(bits, bool) or not isinstance(bits, int) or bits <= 0:
            e.append("%s.any_bits: a positive integer (a bit mask)" % path)
        return
    extra = set(spec) - {"readout", "byte", "cases", "default"}
    if extra:
        e.append("%s: unknown keys %s" % (path, ", ".join(sorted(extra))))
    if d.get("kind") not in ("bool", "enum"):
        e.append("%s: only for kind bool or enum" % path)
    cases = spec.get("cases")
    if not isinstance(cases, list) or not cases:
        e.append("%s.cases: a non-empty list" % path)
        return
    dt = DeviceType.__new__(DeviceType)        # just for coerce()
    uses_byte = False
    for i, c in enumerate(cases):
        cp = "%s.cases[%d]" % (path, i)
        if not isinstance(c, dict) or "value" not in c or not (set(c) & {"equals", "set", "clear", "any"}):
            e.append("%s: a mapping with value and at least one of equals, set, clear, any" % cp)
            continue
        if set(c) - _CASE_KEYS:
            e.append("%s: unknown keys %s" % (cp, ", ".join(sorted(set(c) - _CASE_KEYS))))
        for k in ("equals", "set", "clear", "any", "byte"):
            if k in c and (isinstance(c[k], bool) or not isinstance(c[k], int) or c[k] < 0):
                e.append("%s.%s: a non-negative integer" % (cp, k))
        uses_byte = uses_byte or bool(c.get("byte", spec.get("byte")))
        try:
            dt.coerce(d, c["value"])
        except ValueRejected as exc:
            e.append("%s.value: %s" % (cp, exc))
    if "default" in spec:
        try:
            dt.coerce(d, spec["default"])
        except ValueRejected as exc:
            e.append("%s.default: %s" % (path, exc))
    if rd is not None:
        want = "text" if uses_byte else "int"
        if rd.get("parse") != want:
            e.append("%s.readout: %r must have parse: %s (%s)" % (
                path, spec["readout"], want,
                "cases test bytes of its text" if uses_byte else "cases test its integer value"))


def _check_decode(e, p, d, readouts):
    """readouts.X.decode: a reading decoded from another readout (a status register's bits)."""
    spec = d["decode"]
    if d.get("query") or d.get("read") or d.get("poll"):
        e.append("%s.decode: not with query, read or poll (it comes from its source readout)" % p)
    if isinstance(spec, dict) and "field" in spec:      # a field of the source's helper fields
        src = readouts.get(spec.get("readout"))
        if not isinstance(src, dict):
            e.append("%s.decode.readout: no such readout %r" % (p, spec.get("readout")))
        elif not isinstance(src.get("fields"), dict):
            e.append("%s.decode.readout: %r has no helper fields (readouts.%s.fields)"
                     % (p, spec.get("readout"), spec.get("readout")))
        elif bool(src.get("per_channel")) != bool(d.get("per_channel")):
            e.append("%s.decode.readout: per_channel must match" % p)
        if set(spec) - {"readout", "field"}:
            e.append("%s.decode: with field, only readout and field" % p)
        if not isinstance(spec["field"], str) or not KEY.match(spec["field"]):
            e.append("%s.decode.field: a field name (letters, digits, _)" % p)
        if d.get("parse") not in ("bool", "text", "number"):
            e.append("%s.parse: bool, text or number for a decoded field" % p)
        return
    if d.get("parse") not in ("bool", "text"):
        e.append("%s.parse: bool or text for a decoded readout" % p)
        return
    if isinstance(spec, dict) and "bits" in spec:
        src = readouts.get(spec.get("readout"))
        if not isinstance(src, dict):
            e.append("%s.decode.readout: no such readout %r" % (p, spec.get("readout")))
        elif src.get("parse") != "int":
            e.append("%s.decode.readout: %r must have parse: int" % (p, spec.get("readout")))
        elif bool(src.get("per_channel")) != bool(d.get("per_channel")):
            e.append("%s.decode.readout: per_channel must match" % p)
        if set(spec) - {"readout", "bits", "none"}:
            e.append("%s.decode: unknown keys %s" % (p, ", ".join(sorted(set(spec) - {"readout", "bits", "none"}))))
        if d.get("parse") != "text":
            e.append("%s.parse: text for a decode with bits" % p)
        bits = spec["bits"]
        if not isinstance(bits, dict) or not bits or not all(
                not isinstance(k, bool) and isinstance(k, int) and k > 0 and isinstance(v, str) for k, v in bits.items()):
            e.append("%s.decode.bits: a mapping {bit weight: name}" % p)
        return
    if not isinstance(spec, dict) or not isinstance(spec.get("cases"), list):
        e.append("%s.decode: needs readout and cases (or bits)" % p)
        return
    src = readouts.get(spec.get("readout"))
    if isinstance(src, dict) and src.get("decode"):
        e.append("%s.decode.readout: %r is itself decoded" % (p, spec.get("readout")))
    if d.get("parse") == "bool":
        pseudo = {"kind": "bool"}
    else:
        values = [c.get("value") for c in spec["cases"] if isinstance(c, dict)] + [spec.get("default")]
        bad = [v for v in values if v is not None and not isinstance(v, str)]
        if bad:
            e.append("%s.decode: text values must be strings (%r)" % (p, bad[0]))
        pseudo = {"kind": "enum", "options": {str(v): {} for v in values if v is not None}}
    pseudo["per_channel"] = d.get("per_channel")
    pseudo["decode"] = spec
    _check_status(e, p, pseudo, readouts, "decode")


def _check_conds(e, p, d, raw, per):
    """unless / only: {control_or_readout: [values]} on a readout, `add`, or enum option."""
    ctrls = raw.get("controls") or {}
    readouts = raw.get("readouts") or {}
    for cond in ("unless", "only"):
        if cond not in d:
            continue
        un = d[cond]
        if not isinstance(un, dict) or not un:
            e.append("%s.%s: a mapping {control: [values]}" % (p, cond))
            continue
        for cname, values in un.items():
            c = ctrls.get(cname) if isinstance(ctrls.get(cname), dict) else readouts.get(cname)
            if not isinstance(c, dict):
                e.append("%s.%s: unknown control or readout %r" % (p, cond, cname))
                continue
            if c.get("per_channel") and not per:
                e.append("%s.%s.%s: a per-channel condition needs a per-channel item" % (p, cond, cname))
            if not isinstance(values, list) or not values:
                e.append("%s.%s.%s: a non-empty list of values" % (p, cond, cname))
                continue
            if c.get("kind") == "enum":
                opts = {str(o).upper() for o in (c.get("options") or {})}
                for v in values:
                    if str(v).upper() not in opts:
                        e.append("%s.%s.%s: %r is not an option" % (p, cond, cname, v))


def _is_num(v, positive=False):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and (v > 0 if positive else v >= 0)


def _check_accuracy(e, p, d, raw):
    """readouts.X.accuracy: an uncertainty computed from another readout and the settings."""
    spec = d["accuracy"]
    readouts, ctrls = raw.get("readouts") or {}, raw.get("controls") or {}
    p += ".accuracy"
    if d.get("query") or d.get("read") or d.get("poll") or d.get("decode"):
        e.append("%s: not with query, read, poll or decode (it comes from its source readout)" % p)
    if d.get("parse", "number") != "number":
        e.append("%s: parse must be number" % p)
    if not isinstance(spec, dict):
        e.append("%s: a mapping {readout, table, tables, ...}" % p)
        return
    known = {"readout", "table", "column", "range", "autorange", "band", "overrange", "tables", "note"}
    for k in sorted(set(spec) - known):
        e.append("%s.%s: unknown key" % (p, k))
    src = readouts.get(spec.get("readout"))
    if not isinstance(src, dict):
        e.append("%s.readout: no such readout %r" % (p, spec.get("readout")))
    elif src.get("decode") or src.get("accuracy"):
        e.append("%s.readout: %r is itself computed" % (p, spec.get("readout")))
    elif bool(src.get("per_channel")) != bool(d.get("per_channel")):
        e.append("%s.readout: per_channel must match" % p)
    for k in ("table", "column", "range", "autorange", "band"):
        if k in spec and spec[k] not in ctrls:
            e.append("%s.%s: %r is not one of the type's controls" % (p, k, spec[k]))
    if "table" not in spec:
        e.append("%s.table: required (the control that picks the table)" % p)
    if "overrange" in spec and not (_is_num(spec["overrange"]) and spec["overrange"] >= 1):
        e.append("%s.overrange: a number >= 1" % p)
    tables = spec.get("tables")
    if not isinstance(tables, dict) or not tables:
        e.append("%s.tables: a mapping {table control value: table}" % p)
        return
    topts = {str(o).upper() for o in ((ctrls.get(spec.get("table")) or {}).get("options") or {})}
    for tname, t in tables.items():
        tp = "%s.tables.%s" % (p, tname)
        if topts and str(tname).upper() not in topts:
            e.append("%s: %r is not an option of %s" % (tp, tname, spec.get("table")))
        if not isinstance(t, dict):
            e.append("%s: a mapping {columns, rows}" % tp)
            continue
        for k in sorted(set(t) - {"columns", "rows", "band_by", "note", "overrange"}):
            e.append("%s.%s: unknown key" % (tp, k))
        cols = t.get("columns")
        if cols is not None:
            if not isinstance(cols, dict) or not cols or not all(
                    _is_num(k, True) and _is_num(v, True) for k, v in cols.items()):
                e.append("%s.columns: a mapping {column control value: counts in one range}" % tp)
                cols = None
            elif "column" not in spec:
                e.append("%s.column: required, since %s has columns" % (p, tname))
        if "overrange" in t and not (_is_num(t["overrange"]) and t["overrange"] >= 1):
            e.append("%s.overrange: a number >= 1" % tp)
        if t.get("band_by") not in (None, "reading"):
            e.append("%s.band_by: only 'reading'" % tp)
        rows = t.get("rows")
        if not isinstance(rows, list) or not rows:
            e.append("%s.rows: a non-empty list" % tp)
            continue
        for i, r in enumerate(rows):
            rp = "%s.rows[%d]" % (tp, i)
            if not isinstance(r, dict):
                e.append("%s: a mapping {range, band, pct, counts}" % rp)
                continue
            for k in sorted(set(r) - {"range", "band", "pct", "counts"}):
                e.append("%s.%s: unknown key" % (rp, k))
            if not _is_num(r.get("pct")):
                e.append("%s.pct: required, %% of reading" % rp)
            if "range" in r and not all(_is_num(x, True) for x in _as_list(r["range"])) or r.get("range") == []:
                e.append("%s.range: a positive number or a list of them" % rp)
            if cols:
                if "range" not in r:
                    e.append("%s.range: required with columns (counts are a fraction of the range)" % rp)
                if not isinstance(r.get("counts"), list) or len(r["counts"]) != len(cols) or \
                        not all(x is None or _is_num(x) for x in r["counts"]):
                    e.append("%s.counts: one number (or null) per column (%d)" % (rp, len(cols)))
            elif "counts" in r:
                e.append("%s.counts: needs columns" % rp)
            if "band" in r:
                b = r["band"]
                if not (isinstance(b, list) and len(b) == 2 and all(_is_num(x) for x in b) and b[0] < b[1]):
                    e.append("%s.band: [low, high]" % rp)
                elif t.get("band_by") != "reading" and "band" not in spec:
                    e.append("%s.band: needs accuracy.band (a control) or band_by: reading" % p)


def _check_display(e, raw):
    """display: what a client draws as the instrument's screen (network_analyzer or oscilloscope)."""
    disp = raw.get("display")
    if disp is None:
        return
    kind = disp.get("kind") if isinstance(disp, dict) else None
    if kind not in ("network_analyzer", "oscilloscope"):
        e.append("display.kind: network_analyzer or oscilloscope")
        return
    controls, readouts = raw.get("controls") or {}, raw.get("readouts") or {}
    if kind == "oscilloscope":
        need = {"waveform": readouts, "scale": controls, "time_scale": controls}
        optional = {"enabled": controls, "position": controls, "offset": controls, "coupling": controls,
                    "time_position": controls, "record_length": controls,
                    "trig_level": controls, "trig_source": controls,
                    "ymult": readouts, "yoff": readouts, "yzero": readouts,
                    "xincr": readouts, "xzero": readouts, "pt_off": readouts}
        extra = {"kind", "divisions_x", "divisions_y", "time_position_per_division", "math"}
        for dk in ("divisions_x", "divisions_y"):
            dv = disp.get(dk)
            if dv is not None and (isinstance(dv, bool) or not isinstance(dv, int) or dv < 2):
                e.append("display.%s: a whole number of 2 or more" % dk)
        tpd = disp.get("time_position_per_division")
        if tpd is not None and (isinstance(tpd, bool) or not isinstance(tpd, (int, float)) or tpd <= 0):
            e.append("display.time_position_per_division: a positive number (10 for a position in percent)")
        if "math" in disp:
            ml = disp["math"]
            if not isinstance(ml, list):
                e.append("display.math: a list of {name, waveform, ...} mappings")
            else:
                for idx, entry in enumerate(ml):
                    mp = "display.math[%d]" % idx
                    if not isinstance(entry, dict) or not entry.get("name") or not entry.get("waveform"):
                        e.append("%s: needs name and waveform" % mp)
                        continue
                    wf = entry["waveform"]
                    if wf not in readouts:
                        e.append("%s.waveform: %r is not one of the type's readouts" % (mp, wf))
                    elif (readouts[wf] or {}).get("parse") != "list":
                        e.append("%s.waveform: %r must have parse: list" % (mp, wf))
                    if "enabled" in entry and entry["enabled"] not in controls:
                        e.append("%s.enabled: %r is not one of the type's controls" % (mp, entry["enabled"]))
                    for pk in ("ymult", "yoff", "yzero", "xincr", "xzero", "pt_off"):
                        if pk in entry and entry[pk] not in readouts:
                            e.append("%s.%s: %r is not one of the type's readouts" % (mp, pk, entry[pk]))
        trace_keys = ("waveform",)
    else:
        need = {"formatted": readouts, "start": controls, "stop": controls, "points": controls, "format": controls}
        pts = disp.get("points")
        if isinstance(pts, int) and not isinstance(pts, bool):     # a fixed number of points (the 3589A's 401)
            need.pop("points")
            if pts < 2:
                e.append("display.points: a control, or a whole number of points of 2 or more")
        if not disp.get("formatted_complex"):
            need["complex"] = readouts      # else the formatted trace has the pairs (8714ES)
        if "formatted_complex" in disp and not isinstance(disp["formatted_complex"], bool):
            e.append("display.formatted_complex: true or false")
        optional = {"enabled": controls, "scale": controls, "ref_level": controls, "ref_position": controls,
                    "measurement": controls, "marker": controls, "marker_freq": controls,
                    "marker_value": readouts, "marker_resistance": readouts, "marker_reactance": readouts,
                    "marker_magnitude": readouts, "marker_phase": readouts, "circle_scale": controls}
        optional.setdefault("complex", readouts)
        extra = {"kind", "formatted_complex", "smith", "ref_position_per_division", "points", "smith_scale",
                 "smith_data"}
        if disp.get("smith_data", "gamma") not in ("gamma", "impedance"):
            e.append("display.smith_data: gamma (reflection coefficient, the default) or impedance (normalized z)")
        ss = disp.get("smith_scale")
        if ss is not None and (isinstance(ss, bool) or not isinstance(ss, (int, float)) or ss <= 0):
            e.append("display.smith_scale: a positive number (the Smith chart's outer circle, 1 for the unit chart)")
        rpd = disp.get("ref_position_per_division")
        if rpd is not None and (isinstance(rpd, bool) or not isinstance(rpd, (int, float)) or rpd <= 0):
            e.append("display.ref_position_per_division: a positive number (10 for a position in percent)")
        if "smith" in disp:
            sm = disp["smith"]
            if not isinstance(sm, dict) or not sm:
                e.append("display.smith: {control: [values]}: a Smith chart in polar format while it holds")
            else:
                for c, vals in sm.items():
                    d = controls.get(c)
                    if not isinstance(d, dict):
                        e.append("display.smith: %r is not one of the type's controls" % c)
                    elif not isinstance(vals, list) or not vals:
                        e.append("display.smith.%s: a list of values" % c)
                    elif d.get("kind") == "enum":
                        for v in vals:
                            if str(v) not in {str(o) for o in (d.get("options") or {})}:
                                e.append("display.smith.%s: %r is not an option" % (c, v))
        trace_keys = ("formatted", "complex")
    for k in set(disp) - set(need) - set(optional) - extra:
        e.append("display.%s: unknown key" % k)
    for k, sec in list(need.items()) + list(optional.items()):
        if k not in disp:
            if k in need:
                e.append("display.%s: required" % k)
            continue
        if disp[k] not in sec:
            e.append("display.%s: %r is not one of the type's %s" % (
                k, disp[k], "readouts" if sec is readouts else "controls"))
        elif k in trace_keys and not (sec[disp[k]] or {}).get("per_channel") and raw.get("channels"):
            e.append("display.%s: %r must be per_channel" % (k, disp[k]))
    for k in trace_keys:
        if disp.get(k) in readouts and (readouts[disp[k]] or {}).get("parse") != "list":
            e.append("display.%s: %r must have parse: list" % (k, disp[k]))


SLOT_NAMES = {"encode": "encode (a setting to its command token)", "inverse": "inverse (a token to its setting)",
              "parse": "parse (an answer to a value)", "fields": "fields (a reading to named values)",
              "sim": "sim (the simulator's answer)"}


def helper_uses(raw):
    """Every helper function the YAML names: [(path, function, slot)]."""
    out = []
    for section in ("controls", "readouts"):
        items = raw.get(section) if isinstance(raw.get(section), dict) else {}
        for name, d in items.items():
            if not isinstance(d, dict):
                continue
            p = "%s.%s" % (section, name)
            enc = d.get("encode")
            if isinstance(enc, dict):
                out.append((p + ".encode.helper", enc.get("helper"), "encode"))
                out.append((p + ".encode.inverse", enc.get("inverse"), "inverse"))
            if isinstance(d.get("parse"), dict) and "helper" in d["parse"]:
                out.append((p + ".parse.helper", d["parse"]["helper"], "parse"))
            if isinstance(d.get("fields"), dict):
                out.append((p + ".fields.helper", d["fields"].get("helper"), "fields"))
    sim = raw.get("sim") if isinstance(raw.get("sim"), dict) else {}
    for name, spec in (sim.get("readouts") if isinstance(sim.get("readouts"), dict) else {}).items():
        if isinstance(spec, dict) and "helper" in spec:
            out.append(("sim.readouts.%s.helper" % name, spec["helper"], "sim"))
    return out


def slot_uses(text):
    """The helper slots a type's YAML names, for a client's stub generator:
    [{fn, kind, where, fields}], fields being the field names read from a fields helper. Works on
    YAML that doesn't validate; [] when it doesn't parse."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    if not isinstance(raw, dict):
        return []
    fields = {}
    for _, readout, field in _field_uses(raw):
        if isinstance(readout, str) and isinstance(field, str) and field not in fields.setdefault(readout, []):
            fields[readout].append(field)
    out = []
    for path, fn, kind in helper_uses(raw):
        if isinstance(fn, str):
            where = ".".join(path.split(".")[:-2 if kind in ("encode", "inverse", "parse", "fields") else -1])
            u = {"fn": fn, "kind": kind, "where": where}
            if kind == "fields":
                u["fields"] = fields.get(where.split(".")[1], [])
            out.append(u)
    return out


def _field_uses(raw):
    """Every `field:` consumer: [(path, source readout, field)]."""
    out = []
    for name, d in ((raw.get("controls") or {}) if isinstance(raw.get("controls"), dict) else {}).items():
        for key in ("readback", "infer"):
            spec = d.get(key) if isinstance(d, dict) else None
            if isinstance(spec, dict) and "field" in spec:
                out.append(("controls.%s.%s.field" % (name, key), spec.get("readout"), spec["field"]))
    for name, d in ((raw.get("readouts") or {}) if isinstance(raw.get("readouts"), dict) else {}).items():
        spec = d.get("decode") if isinstance(d, dict) else None
        if isinstance(spec, dict) and "field" in spec:
            out.append(("readouts.%s.decode.field" % name, spec.get("readout"), spec["field"]))
    return out


def _check_helper_yaml(e, raw):
    """helpers: and the slots that name helper functions (their syntax; the module is checked in
    check_helper_module once it has been run)."""
    uses = helper_uses(raw)
    hs = raw.get("helpers")
    if hs is None:
        if uses:
            e.append("%s: names a helper function, but the type has no helpers: section" % uses[0][0])
        return
    if not isinstance(hs, dict) or hs.get("api") != 1:
        e.append("helpers: a mapping {api: 1, params: {...}}")
    else:
        for k in sorted(set(hs) - {"api", "params"}):
            e.append("helpers.%s: unknown key (api, params)" % k)
        if "params" in hs and not isinstance(hs["params"], dict):
            e.append("helpers.params: a mapping of values passed to every helper call")
    if not uses:
        e.append("helpers: no slot names a helper function (encode, parse, fields or sim.readouts)")
    for path, fn, slot in uses:
        if not isinstance(fn, str) or not KEY.match(fn):
            e.append("%s: a function name in the helper module" % path)
    controls = raw.get("controls") if isinstance(raw.get("controls"), dict) else {}
    readouts = raw.get("readouts") if isinstance(raw.get("readouts"), dict) else {}

    def needs(p, spec):
        n = spec.get("needs")
        if n is None:
            return
        if not isinstance(n, list) or not all(isinstance(x, str) and x in controls for x in n):
            e.append("%s.needs: a list of the type's controls (their values are passed in ctx.settings)" % p)

    for name, d in controls.items():
        if not isinstance(d, dict):
            continue
        p = "controls.%s" % name
        enc = d.get("encode")
        if enc is not None:
            if not isinstance(enc, dict) or "helper" not in enc or "inverse" not in enc:
                e.append("%s.encode: a mapping {helper, inverse, pattern?, needs?}" % p)
                continue
            for k in sorted(set(enc) - {"helper", "inverse", "pattern", "needs"}):
                e.append("%s.encode.%s: unknown key" % (p, k))
            if "pattern" in enc:
                try:
                    re.compile(enc["pattern"])
                except (re.error, TypeError) as exc:
                    e.append("%s.encode.pattern: %s" % (p, exc))
            for k in ("format", "values"):
                if k in d:
                    e.append("%s.%s: not with encode (the helper makes the token)" % (p, k))
            needs(p + ".encode", enc)
    for section, items in (("controls", controls), ("readouts", readouts)):
        for name, d in items.items():
            if not isinstance(d, dict):
                continue
            p = "%s.%s" % (section, name)
            ps = d.get("parse")
            if isinstance(ps, dict) and "helper" in ps:
                for k in sorted(set(ps) - {"helper", "needs"}):
                    e.append("%s.parse.%s: unknown key (helper, needs)" % (p, k))
                needs(p + ".parse", ps)
                if d.get("block"):
                    e.append("%s.parse: not a helper for a binary block" % p)
    for name, d in readouts.items():
        if not isinstance(d, dict) or "fields" not in d:
            continue
        p = "readouts.%s" % name
        f = d["fields"]
        if not isinstance(f, dict) or "helper" not in f:
            e.append("%s.fields: a mapping {helper, needs?}" % p)
            continue
        for k in sorted(set(f) - {"helper", "needs"}):
            e.append("%s.fields.%s: unknown key (helper, needs)" % (p, k))
        needs(p + ".fields", f)
        if d.get("decode") or d.get("accuracy") or d.get("block"):
            e.append("%s.fields: only on a readout that is read (query or read), not decoded or a block" % p)
    sim = raw.get("sim") if isinstance(raw.get("sim"), dict) else {}
    for name, spec in (sim.get("readouts") if isinstance(sim.get("readouts"), dict) else {}).items():
        if isinstance(spec, dict) and "helper" in spec:
            if name not in readouts:
                e.append("sim.readouts.%s: no such readout" % name)
            if set(spec) - {"helper"}:
                e.append("sim.readouts.%s: with helper, nothing else (the helper makes the answer)" % name)


def _tb_line(tb):
    """' (helper.py, line N)' from a traceback, or ''."""
    lines = re.findall(r'File "helper\.py", line (\d+)', tb or "")
    return " (helper.py, line %s)" % lines[-1] if lines else ""


def check_helper_module(raw, info):
    """Problems with a helper module against the YAML that uses it. `info` is what the module
    declared when it was run: {api, functions, slots, examples}."""
    from .helpers import API, SLOT_KINDS
    e = []
    if info.get("api") != API:
        e.append("helpers: the module must set HELPER_API = %d (it has %r)" % (API, info.get("api")))
    functions = set(info.get("functions") or ())
    slots = info.get("slots")
    if not isinstance(slots, dict):
        return e + ["helpers: the module needs SLOTS, a mapping {function name: (slot, field names or None)}"]
    declared = {}
    for fn, v in slots.items():
        kind = v[0] if isinstance(v, list) and v else v
        fields = v[1] if isinstance(v, list) and len(v) > 1 else None
        if kind not in SLOT_KINDS:
            e.append("helpers: SLOTS[%r]: the slot is one of %s" % (fn, ", ".join(SLOT_KINDS)))
            continue
        if fn not in functions:
            e.append("helpers: SLOTS names %r, but the module has no such function" % fn)
        if kind == "fields" and not (isinstance(fields, list) and fields and all(
                isinstance(x, str) and KEY.match(x) for x in fields)):
            e.append("helpers: SLOTS[%r]: a fields helper lists its field names: ('fields', ['range', ...])" % fn)
        declared[fn] = (kind, fields)
    for path, fn, slot in helper_uses(raw):
        if fn not in functions:
            e.append("%s: the helper module has no function %r" % (path, fn))
        elif fn not in declared:
            e.append("%s: %r isn't in the module's SLOTS" % (path, fn))
        elif declared[fn][0] != slot:
            e.append("%s: SLOTS says %r is a %s helper, not %s" % (path, fn, declared[fn][0], SLOT_NAMES[slot]))
    readouts = raw.get("readouts") or {}
    for path, rname, field in _field_uses(raw):
        fn = ((readouts.get(rname) or {}).get("fields") or {}).get("helper")
        names = (declared.get(fn) or (None, None))[1] or []
        if fn in declared and field not in names:
            e.append("%s: %r isn't one of %s's fields (%s)" % (path, field, fn, ", ".join(names)))
    examples = info.get("examples") or []
    tried = {x.get("fn") for x in examples}
    for fn in sorted(declared):
        if fn not in tried:
            e.append("helpers: EXAMPLES has none for %s (every helper function needs at least one)" % fn)
    for x in examples:
        if not x.get("ok"):
            e.append("helpers: EXAMPLES[%d] fails: %s" % (x.get("i", 0), x.get("detail")))
    return e


def validate(raw):
    """Return a list of problems with a parsed type file (empty when valid)."""
    e = []
    if not isinstance(raw, dict):
        return ["top level must be a mapping"]
    if raw.get("schema") != SCHEMA:
        e.append("schema: must be %d" % SCHEMA)
    if not isinstance(raw.get("type"), str) or not TYPE_NAME.match(raw["type"]):
        e.append("type: required, lowercase dotted name like 'agilent.e3631a'")
    if not isinstance(raw.get("version"), str) or not VERSION.match(raw["version"]):
        e.append("version: required, quoted semantic version like '1.0.0'")
    known = {"schema", "type", "version", "title", "manufacturer", "model", "description", "verified",
             "connection", "identify", "errors", "init", "channels", "controls", "readouts", "actions",
             "safe_off", "menu", "panel", "sim", "notes", "references", "roles", "restore", "display",
             "complete", "helpers"}
    for k in raw:
        if k not in known:
            e.append("%s: unknown top-level key" % k)

    conn = raw.get("connection") or {}
    if not isinstance(conn, dict):
        e.append("connection: must be a mapping")
        conn = {}
    for k in ("eos", "write_termination"):
        v = conn.get(k)
        if v is not None and not (isinstance(v, str) and len(v) <= 2):
            e.append("connection.%s: a 1-2 character string or null" % k)
    for k in ("timeout", "delay"):
        try:
            parse_seconds(conn.get(k))
        except ValueError as exc:
            e.append("connection.%s: %s" % (k, exc))

    comp = raw.get("complete")
    if comp is not None:
        if not isinstance(comp, dict) or not isinstance(comp.get("query"), str) or set(comp) - {"query", "timeout"}:
            e.append("complete: a mapping {query: '*OPC?', timeout: 30s}")
        else:
            try:
                parse_seconds(comp.get("timeout"))
            except ValueError as exc:
                e.append("complete.timeout: %s" % exc)
    for section in ("controls", "actions"):
        for name, d in ((raw.get(section) or {}) if isinstance(raw.get(section), dict) else {}).items():
            if isinstance(d, dict) and "wait" in d:
                if not isinstance(d["wait"], bool):
                    e.append("%s.%s.wait: true or false" % (section, name))
                elif d["wait"] and not isinstance(comp, dict):
                    e.append("%s.%s.wait: needs a top-level complete query" % (section, name))

    errs = raw.get("errors") or {}
    codes = errs.get("codes") if isinstance(errs, dict) else None
    if codes is not None:
        if not isinstance(codes, dict) or not all(
                not isinstance(k, bool) and isinstance(k, int) and isinstance(v, str) for k, v in codes.items()):
            e.append("errors.codes: a mapping {error number: meaning}")

    ident = raw.get("identify") or {}
    if ident.get("match") is not None:
        try:
            re.compile(ident["match"])
        except re.error as exc:
            e.append("identify.match: %s" % exc)

    ch = raw.get("channels") or {}
    channels = (ch.get("list") or {}) if isinstance(ch, dict) else {}
    if ch and not isinstance(channels, dict):
        e.append("channels.list: must be a mapping")
        channels = {}
    for name in channels:
        if not KEY.match(str(name)):
            e.append("channels.list.%s: bad channel name" % name)
    if ch.get("select"):
        _check_template(e, "channels.select", ch["select"], ["channel"])

    names = set()
    unnamed = []    # per-channel commands that don't name their channel, so need channels.select
    for section in ("controls", "readouts", "actions"):
        items = raw.get(section) or {}
        if not isinstance(items, dict):
            e.append("%s: must be a mapping" % section)
            continue
        for name, d in items.items():
            p = "%s.%s" % (section, name)
            if not KEY.match(str(name)):
                e.append("%s: bad name (letters, digits, _)" % p)
            if name in names:
                e.append("%s: name used twice" % p)
            names.add(name)
            if not isinstance(d, dict):
                e.append("%s: must be a mapping" % p)
                continue
            per = bool(d.get("per_channel"))
            if per and not channels:
                e.append("%s: per_channel but the type has no channels" % p)
            allowed = ["channel", "value"] if section == "controls" else ["channel"]
            cmds = [d.get(k) for k in ("set", "get", "query") if isinstance(d.get(k), str)]
            cmds += [c for c in (d.get("send") or []) if isinstance(c, str)] if isinstance(d.get("send"), list) else []
            for c in cmds:
                if per and "{channel" not in c:
                    unnamed.append(p)
                for attr in re.findall(r"\{channel\.([A-Za-z_]\w*)\}", c):
                    if not per:
                        e.append("%s: {channel.%s} in a command that isn't per_channel" % (p, attr))
                    elif any(attr not in (v or {}) for v in channels.values()):
                        e.append("%s: not every channel has %r" % (p, attr))
            if section == "controls":
                kind = d.get("kind")
                if kind not in KINDS:
                    e.append("%s.kind: one of %s" % (p, ", ".join(KINDS)))
                if not d.get("set"):
                    e.append("%s.set: required" % p)
                else:
                    _check_template(e, p + ".set", d["set"], allowed)
                if d.get("get"):
                    _check_template(e, p + ".get", d["get"], ["channel"])
                for key in ("infer", "readback"):
                    if key in d:
                        _check_status(e, p, d, raw.get("readouts") or {}, key)
                if "restore" in d and not isinstance(d["restore"], bool):
                    e.append("%s.restore: true or false" % p)
                if "rereads" in d:
                    rr = d["rereads"]
                    known = set(raw.get("controls") or {}) | set(raw.get("readouts") or {})
                    if not isinstance(rr, list) or not rr:
                        e.append("%s.rereads: a non-empty list of control or readout names" % p)
                    else:
                        for other in rr:
                            if other not in known:
                                e.append("%s.rereads: unknown control or readout %r" % (p, other))
                if kind == "enum":
                    if not isinstance(d.get("options"), dict):
                        e.append("%s.options: required mapping for enum" % p)
                    else:
                        for opt_name, opt in d["options"].items():
                            if isinstance(opt, dict):
                                _check_conds(e, "%s.options.%s" % (p, opt_name), opt, raw, per)
                for b in ("min", "max"):
                    v = d.get(b)
                    if isinstance(v, str):
                        m = re.match(r"^\{channel\.([A-Za-z_]\w*)\}$", v.strip())
                        if not m or not per:
                            e.append("%s.%s: a number, or '{channel.attr}' on a per-channel control" % (p, b))
                        elif any(m.group(1) not in (c or {}) for c in channels.values()):
                            e.append("%s.%s: not every channel has %r" % (p, b, m.group(1)))
                    elif v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
                        e.append("%s.%s: must be a number" % (p, b))
            elif section == "readouts":
                if "accuracy" in d:
                    _check_accuracy(e, p, d, raw)
                elif "decode" in d:
                    _check_decode(e, p, d, raw.get("readouts") or {})
                elif not d.get("query") and not d.get("read"):
                    e.append("%s: needs 'query', 'read: true', 'decode' or 'accuracy'" % p)
                if "overload" in d and not _is_num(d["overload"], True):
                    e.append("%s.overload: a positive number (readings this large mean overload)" % p)
                if "add" in d:
                    add = d["add"]
                    if not isinstance(add, dict) or not isinstance(add.get("query"), str) or \
                            set(add) - {"query", "only", "unless"}:
                        e.append("%s.add: a mapping {query, only?, unless?}" % p)
                    else:
                        _check_template(e, p + ".add.query", add["query"], allowed)
                        _check_conds(e, p + ".add", add, raw, per)
                    if not d.get("query") or d.get("parse", "number") != "number" or d.get("block"):
                        e.append("%s.add: needs a query with parse: number" % p)
                if d.get("query"):
                    _check_template(e, p + ".query", d["query"], allowed)
                if "clear_srq" in d and not isinstance(d["clear_srq"], bool):
                    e.append("%s.clear_srq: true or false" % p)
                if "ready_bit" in d:
                    rb = d["ready_bit"]
                    if isinstance(rb, bool) or not isinstance(rb, int) or not (1 <= rb <= 255):
                        e.append("%s.ready_bit: an integer bitmask 1..255" % p)
                    elif not d.get("query") and not d.get("read"):
                        e.append("%s.ready_bit: needs 'query' or 'read: true'" % p)
                _check_conds(e, p, d, raw, per)
                if "block" in d:
                    if d["block"] not in DeviceType.BLOCK_FORMATS:
                        e.append("%s.block: one of %s" % (p, ", ".join(DeviceType.BLOCK_FORMATS)))
                    if d.get("parse") != "list" or not d.get("query"):
                        e.append("%s.block: needs a query and parse: list" % p)
                if d.get("trigger") not in (None, "get"):
                    e.append("%s.trigger: only 'get' is supported" % p)
                try:
                    parse_seconds(d.get("poll"))
                except ValueError as exc:
                    e.append("%s.poll: %s" % (p, exc))
            else:
                if "assumes" in d:
                    am = d["assumes"]
                    ctrls = raw.get("controls") or {}
                    if not isinstance(am, dict) or not am:
                        e.append("%s.assumes: a mapping {control: value after the action}" % p)
                    else:
                        dt = DeviceType.__new__(DeviceType)
                        for cname, v in am.items():
                            if cname not in ctrls:
                                e.append("%s.assumes: unknown control %r" % (p, cname))
                                continue
                            try:
                                dt.coerce(ctrls[cname], v)
                            except ValueRejected as exc:
                                e.append("%s.assumes.%s: %s" % (p, cname, exc))
                send = d.get("send")
                if not isinstance(send, list) or not send:
                    e.append("%s.send: required non-empty list of commands" % p)
                else:
                    for i, c in enumerate(send):
                        _check_template(e, "%s.send[%d]" % (p, i), c, allowed)
            parse = d.get("parse")
            if isinstance(parse, dict) and "helper" in parse:
                pass        # checked in _check_helper_yaml
            elif isinstance(parse, dict):
                try:
                    re.compile(parse.get("regex", ""))
                except re.error as exc:
                    e.append("%s.parse.regex: %s" % (p, exc))
                if parse.get("as", "number") not in PARSERS:
                    e.append("%s.parse.as: one of %s" % (p, ", ".join(PARSERS)))
            elif parse is not None and parse not in PARSERS:
                e.append("%s.parse: one of %s, or {regex, as}" % (p, ", ".join(PARSERS)))

    def check_menu(entries, path):
        if not isinstance(entries, list):
            e.append("%s: must be a list" % path)
            return
        for i, ent in enumerate(entries):
            if isinstance(ent, str):
                if ent not in names:
                    e.append("%s[%d]: unknown item %r" % (path, i, ent))
            elif isinstance(ent, dict) and len(ent) == 1:
                label, children = next(iter(ent.items()))
                check_menu(children, "%s[%d].%s" % (path, i, label))
            else:
                e.append("%s[%d]: an item name or {label: [items]}" % (path, i))
    if raw.get("menu") is not None:
        check_menu(raw["menu"], "menu")
    if unnamed and channels and not ch.get("select"):
        e.append("channels.select: required, since %s doesn't name its channel" % unnamed[0])
    _check_roles(e, raw, channels)
    _check_display(e, raw)
    _check_helper_yaml(e, raw)
    if "restore" in raw and not isinstance(raw["restore"], bool):
        e.append("restore: true or false")
    for k in ("init", "safe_off"):
        v = raw.get(k)
        if v is not None and (not isinstance(v, list) or not all(isinstance(c, str) for c in v)):
            e.append("%s: must be a list of command strings" % k)
    return e
