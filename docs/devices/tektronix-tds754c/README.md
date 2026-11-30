# Tektronix TDS 754C Digital Oscilloscope

500 MHz, 4-channel, 2 GS/s digitizing oscilloscope (Option 1M extended record length). GPIB address **28** on the bench.

- **Type:** `tektronix.tds754c` `1.0.0` ([1.0.0.yaml](../../../devices/types/tektronix.tds754c/1.0.0.yaml),
  [1.0.0.helpers.py](../../../devices/types/tektronix.tds754c/1.0.0.helpers.py))
- **Identity (`*IDN?`):** `TEKTRONIX,TDS 754C,0,CF:91.1CT FV:v5.3e`
- **Options (`*OPT?`):** `13:Rs232/cent, 1M:extended record length, FD:1.44MB floppy drive, CD:color display`

## Sources

- *TDS Family Oscilloscope Programmer Manual*, Tektronix part `070-9876-00` (shared across TDS 400A/500C/600B/700C; kept at
  [docs/devices/tektronix-tds684b/manuals/Tektronix_TDS684B_Programmer_Manual_070-9876-00.pdf](../tektronix-tds684b/manuals/Tektronix_TDS684B_Programmer_Manual_070-9876-00.pdf),
  downloaded from TekWiki `https://w140.com/tekwiki/images/f/fe/070-9876-00.pdf`).

## Remote-control basics

- Same SCPI command structure, `HEADer OFF` init, `ALLEV?` event queue, `MATH<x>?` readback, and 16-field `WFMP?` preamble + `int8` `RIBinary` `CURVe?` waveform transfer as the TDS 684B ([tektronix-tds684b](../tektronix-tds684b/README.md)).
- Option `1M` supports extended record lengths (`500`, `1000`, `2500`, `5000`, `15000`, `50000` points; `DAT:STOP 50000` in `waveform`).
- This bench unit does not have Option `2F` (Advanced DSP Math), so standard math (`+`, `-`, `*`, `/`, `INV`) works while `DIFF`/`INT`/`FFT` require Option `2F`.

## Bench status

- `1.0.0`: `*IDN?`, `*OPT?`, `HEAD?`, `SEL?`, `HOR?`, `CH1?`, `MATH1?`, and `WFMP?` verified on address `28`.
