"""HP 3455A: the four status characters the meter sends after B (binary program).

Layout (decoded on the bench unit, docs/devices/hp-3455a/README.md):
  byte 1  math: 59 ';' off, 62 '>' scale, 61 '=' % error
  byte 2  bits, active low: 0 internal trigger, 1 external, 2 hold (exactly one low),
          3 high resolution on, 4 autorange on; bit 6 (64) set while auto-cal is on and
          bit 5 (32) set while it is off (exactly one of the two); bit 7 clear
  byte 3  range, one bit low: 62 0.1, 61 1, 59 10, 55 100, 47 1000, 95 10000
  byte 4  function, one bit low: 62 DCV, 61 ACV, 59 ACVF, 55 OHM, 47 OHMF

decode_setup checks every rule above, so a garbled answer is reported instead of being decoded
into wrong settings. encode_setup is its inverse, for the simulator.
"""

HELPER_API = 1

MATH = {59: "OFF", 62: "SCALE", 61: "PCT_ERROR"}
RANGE = {62: "0.1", 61: "1", 59: "10", 55: "100", 47: "1000", 95: "10000"}
FUNCTION = {62: "DCV", 61: "ACV", 59: "ACVF", 55: "OHM", 47: "OHMF"}
TRIGGER = ("INT", "EXT", "HOLD")         # bits 0, 1, 2 of byte 2
AUTORANGE_SHOWS = 61                     # range byte the simulator sends under autorange (1, as the bench unit did)


def _lookup(table, code, what, byte):
    if code not in table:
        raise HelperError("byte %d (%d) isn't a %s code (%s)" % (
            byte, code, what, ", ".join([str(k) for k in sorted(table)])))
    return table[code]


def _key(table, value, what):
    for k in table:
        if table[k] == value:
            return k
    raise HelperError("no %s code for %r" % (what, value))


def decode_setup(text, ctx):
    """Fields slot: the four status characters -> the meter's settings."""
    if len(text) != 4:
        raise HelperError("expected 4 status characters, got %d (%r)" % (len(text), text))
    b1, b2, b3, b4 = [ord(c) for c in text]
    low = [bit for bit in (0, 1, 2) if not b2 & (1 << bit)]
    if len(low) != 1:
        raise HelperError("byte 2 (%d): %d trigger bits low, expected exactly 1" % (b2, len(low)))
    if bool(b2 & 64) == bool(b2 & 32):
        raise HelperError("byte 2 (%d): bits 5 and 6 (auto-cal off / on) must differ" % b2)
    if b2 & 128:
        raise HelperError("byte 2 (%d): bit 7 is set" % b2)
    return {
        "math": _lookup(MATH, b1, "math", 1),
        "trigger": TRIGGER[low[0]],
        "high_res": not b2 & 8,
        "autocal": bool(b2 & 64),
        "range": "AUTO" if not b2 & 16 else _lookup(RANGE, b3, "range", 3),
        "range_shown": _lookup(RANGE, b3, "range", 3),
        "function": _lookup(FUNCTION, b4, "function", 4),
    }


def encode_setup(state, ctx):
    """Sim slot: the simulator's settings -> the status characters the meter would send."""
    b2 = 0x1F                                     # bits 0-4 high: nothing active
    b2 &= ~(1 << TRIGGER.index(state.get("trigger", "INT")))
    if state.get("high_res"):
        b2 &= ~8
    rng = str(state.get("range", "AUTO"))
    if rng == "AUTO":
        b2 &= ~16
        b3 = AUTORANGE_SHOWS
    else:
        b3 = _key(RANGE, rng, "range")
    b2 |= 64 if state.get("autocal") else 32
    return "".join([chr(_key(MATH, state.get("math", "OFF"), "math")), chr(b2), chr(b3),
                    chr(_key(FUNCTION, state.get("function", "DCV"), "function"))])


SLOTS = {
    "decode_setup": ("fields", ["math", "trigger", "high_res", "autocal", "range", "range_shown", "function"]),
    "encode_setup": ("sim", None),
}

EXAMPLES = [
    # Answers from the bench unit
    ("decode_setup", ";N=>", {"math": "OFF", "trigger": "INT", "high_res": False, "autocal": True,
                              "range": "AUTO", "range_shown": "1", "function": "DCV"}),
    ("decode_setup", ";F=>", {"math": "OFF", "trigger": "INT", "high_res": True, "autocal": True,
                              "range": "AUTO", "range_shown": "1", "function": "DCV"}),
    ("decode_setup", ">C=>", {"math": "SCALE", "trigger": "HOLD", "high_res": True, "autocal": True,
                              "range": "AUTO", "range_shown": "1", "function": "DCV"}),
    # Garbled answers are refused, not decoded
    ("decode_setup", ";N=", HelperError),          # one character lost
    ("decode_setup", ";L=>", HelperError),         # two trigger bits low
    ("decode_setup", ";n=>", HelperError),         # auto-cal bits 5 and 6 both set
    ("decode_setup", "?N=>", HelperError),         # not a math code
    ("decode_setup", ";N=<", HelperError),         # not a function code
    # The simulator's answer
    ("encode_setup", {"math": "OFF", "trigger": "INT", "high_res": False, "autocal": True, "range": "AUTO",
                      "function": "DCV"}, ";N=>"),
    ("encode_setup", {"math": "PCT_ERROR", "trigger": "EXT", "high_res": False, "autocal": False,
                      "range": "10000", "function": "OHMF"}, "==_/"),
]
