# Tektronix TDS 684B Digital Oscilloscope

1 GHz, 4-channel, 5 GS/s digitizing oscilloscope. GPIB address **29** on the bench.

- **Type:** `tektronix.tds684b` `1.1.3` ([1.1.3.yaml](../../../devices/types/tektronix.tds684b/1.1.3.yaml),
  [1.1.3.helpers.py](../../../devices/types/tektronix.tds684b/1.1.3.helpers.py))
- **Identity (`*IDN?`):** `TEKTRONIX,TDS 684B,0,CF:91.1CT FV:v4.2e`

## Sources

- *TDS Family Oscilloscope Programmer Manual*, Tektronix part `070-9876-00`
  ([manuals/Tektronix_TDS684B_Programmer_Manual_070-9876-00.pdf](manuals/Tektronix_TDS684B_Programmer_Manual_070-9876-00.pdf)),
  downloaded from TekWiki (`https://w140.com/tekwiki/images/f/fe/070-9876-00.pdf`).

## Remote-control basics

- **Front-panel GPIB menu:** `UTILITY` (`SHIFT` + `DISPLAY`) → `System` → `I/O` → `Port` → `GPIB` → `Configure` → `Talk/Listen Address`.
- **Termination:** LF (`\n`) and EOI.
- **Headers:** `HEADer OFF` is sent in `init:` so queries return bare values rather than `:HEADER VALUE` strings.
- **Compound commands:** After `;`, the SCPI parser stays in the current branch unless preceded by `:`. Root-level compound queries/sets use `;:` (e.g. `DAT:SOU CH1;:WFMP?`). Star commands (`*ESR?`, `*CLS`, `*RST`) must not be preceded by `:`.

## Status and event queue

- `EVM?` returns `0,"No events to report - queue empty"` only after `*ESR?` has been read; otherwise it returns `1,"No events to report - new events pending *ESR?"`.
- `ALLEV?` returns all queued event messages (or `0`/`1,"No events to report ..."`).
- Note: `DAT:STOP` larger than `HORizontal:RECOrdlength` (e.g. `15000` when record length is `500`) truncates cleanly to the record length and queues `531,"Data stop > record length, Curve truncated; "`.

## Waveform transfer

- `WFMP:YMU?` (and other individual `WFMPre` sub-queries) are not accepted as standalone queries on this firmware (`100,"Command error; query not allowed - WFMP:YMU?"`). Instead, `DAT:SOU CH<n>;:DAT:ENC RIB;:DAT:WID 1;:WFMP?` returns the full 16-field semicolon-separated preamble, parsed by `parse_wfmpre` in the helper module.
- `CURVe?` with `DAT:ENC RIB` and `DAT:WID 1` returns an IEEE 488.2 definite-length binary block (`#3500...`) of signed 8-bit integers (`int8`), scaled to volts as `(raw - YOFf) * YMUlt + YZEro` and to time as `(i - PT_Off) * XINcr + XZEro`.

## Bench status

- `1.0.0`: `*IDN?`, `HEAD?`, `SEL?`, `ACQ?`, `HOR?`, `CH1?`, `TRIG:MAI?`, `DAT:SOU CH1;:DAT:ENC RIB;:DAT:WID 1;:WFMP?`, and `CURV?` verified on address `29`.
- `1.0.1`: `gpibctl check scope` passed on address `29` (`67 passed, 0 failed, 8 skipped` for disabled `CH4`). `*OPT?` confirmed Option `2F` (Advanced DSP Math).
- `1.1.0`: added `MATH1`–`MATH3` (enable, expression definition, averaging, preamble, and waveform readout/display).
