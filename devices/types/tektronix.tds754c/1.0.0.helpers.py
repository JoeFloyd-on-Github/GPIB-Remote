"""Tektronix TDS 684B: parse the 16-field semicolon-separated WFMP? preamble.

Fields (TDS Family Programmer Manual, WFMPre?):
  0  BYT_Nr   bytes per point (1 or 2)
  1  BIT_Nr   bits per point (8 or 16)
  2  ENCdg    ASC or BIN
  3  BN_Fmt   RI (signed) or RP (unsigned)
  4  BYT_Or   MSB or LSB
  5  WFId     quoted description string
  6  NR_Pt    number of points in record
  7  PT_Fmt   Y or ENV
  8  XUNit    horizontal unit ("s")
  9  XINcr    horizontal sampling interval (s/point)
  10 XZEro    horizontal origin offset (s)
  11 PT_Off   trigger point index
  12 YUNit    vertical unit ("Volts")
  13 YMUlt    vertical scale factor (V/count)
  14 YOFf     vertical offset in digitizing levels
  15 YZEro    vertical offset in YUNit (V)
"""

HELPER_API = 1


def _split_semi(text):
    fields = []
    cur = []
    in_q = False
    for ch in text.strip():
        if ch == '"':
            in_q = not in_q
            cur.append(ch)
        elif ch == ";" and not in_q:
            fields.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    fields.append("".join(cur).strip())
    return fields


def parse_wfmpre(text, ctx):
    """Fields slot: WFMP? preamble -> waveform scaling and timing parameters."""
    parts = _split_semi(text)
    if len(parts) < 16:
        raise HelperError("expected 16 WFMP? fields, got %d (%r)" % (len(parts), text))
    try:
        return {
            "nr_pt": float(parts[6]),
            "xincr": float(parts[9]),
            "xzero": float(parts[10]),
            "pt_off": float(parts[11]),
            "ymult": float(parts[13]),
            "yoff": float(parts[14]),
            "yzero": float(parts[15]),
        }
    except ValueError as exc:
        raise HelperError("bad WFMP? number: %s" % exc)


SLOTS = {
    "parse_wfmpre": ("fields", ["nr_pt", "xincr", "xzero", "pt_off", "ymult", "yoff", "yzero"]),
}

EXAMPLES = [
    ("parse_wfmpre",
     '1;8;BIN;RI;MSB;"Ch1, DC coupling, 100.0mVolts/div, 500.0us/div, 500 points, Sample mode";500;Y;"s";10.00E-6;8.47E-6;250;"Volts";4.000E-3;0.0E+0;0.0E+0',
     {"nr_pt": 500.0, "xincr": 10.0e-6, "xzero": 8.47e-6, "pt_off": 250.0,
      "ymult": 4.0e-3, "yoff": 0.0, "yzero": 0.0}),
]
