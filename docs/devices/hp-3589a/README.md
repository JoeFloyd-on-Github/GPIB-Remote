# HP 3589A spectrum/network analyzer (10 Hz - 150 MHz)

Type `hp.3589a` 1.0.2 (1.0.0 and 1.0.1 drew the Smith chart wrongly; see "Polar and Smith
scale" below), written from the HP-IB Programmer's Reference and checked read-only on the
bench unit (2026-11-29). Bench unit at GPIB address 30 (instance `sa3589`), firmware A.00.02.

## Sources

- HP 3589A HP-IB Programmer's Reference, part 03589-90026, March 1995 (`manuals/`, from Opweb).
  It's a 439-page scan without a text layer; the notes here come from OCR of it, so check
  anything surprising against the page images. PDF pages: common commands 108-123, ABORt 124,
  CALCulate 130-145, DISPlay 152-181, FORMat 182, INITiate 184, INPut 188, INSTrument 192,
  MARKer 194-221, SCReen 276, SENSe 284-339, SOURce 340-347, STATus 348-383, SYSTem 384-395,
  TRACe 400-403, TRIGger 404, command summary 410-419, error messages 420-426. Chapter 2 covers
  synchronization, chapter 5 the status registers.
- The bench unit: `*IDN?` answers `HEWLETT-PACKARD,3589A,3129A00381,A.00.02` (no quotes). `ID?`
  isn't supported (the query timed out).

## Connecting it

The analyzer was set as system controller when first connected, and the bus failed (EBUS, then
ECIC) until it was set to addressable on its front panel (System -> HP-IB). With two controllers
on the bus the Pi's adapter had to be reset: stop the service, replug the adapter (or
`echo 0 | sudo tee /sys/bus/usb/devices/1-1.5/authorized`, then 1), `sudo gpib_config --minor 0`,
start the service.

## How the analyzer is organised

- **Measurement types:** `INST:SEL SWEP|FFT|NETW` (swept spectrum, narrow band zoom, network).
  Changing it changes many other settings, so choose it first. `SENS:FUNC 'POW:SWEP'` etc. is
  the same, kept for the HP 3588A.
- **One sweep, two traces.** Frequency, bandwidth, sweep time, averaging, input and source are
  global (`SENS:...`, `SOUR:...`, `INP:...`). Each trace (A = 1, B = 2) has its own result
  (`DISP<n>:RES`), format (`CALC<n>:FORM`), scale (`DISP<n>:Y:...`) and marker (`MARK<n>:...`).
  Leaving the suffix out means trace A. `SCR:FORM SING|ULOW|FBAC` and `SCR:ACT A|B` choose what
  the screen shows.
- **Traces always have 401 points.** `CALC<n>:DATA?` is the displayed data (after the coordinate
  transform), 802 values (real, imaginary pairs) in polar and Smith chart. `TRAC<n>:DATA?` is
  the data before it, in Vrms, pairs for network data.
- **Smith chart is a graticule,** not a format: `CALC<n>:FORM POL` with `DISP<n>:GRAT:TYPE SCH`.
  The formats are `MLIN|MLOG|PHAS|UPH|GDEL|POL|REAL|IMAG|NONE` (no SWR or Smith format; VSWR and
  impedance are results).
- **Reference position is in percent** (`DISP<n>:Y:RPOS`, 0 bottom to 100 top; preset 100, so the
  reference level is the top line). Polar has 4 divisions; a Smith chart has no per-division
  value (setting it is refused).
- **Data format:** `FORM ASC,<digits>` (3-12 significant digits; preset `ASC,3`) or
  `FORM REAL,32|64` (IEEE 754 definite-length blocks). It affects only `CALC:DATA?`,
  `TRAC:DATA` and the limit-line and math-register blocks.
- **No trigger idle state:** `INIT` and `INIT:CONT` are accepted and do nothing. `ABOR` (or
  `SENS:REST`) restarts the measurement, and `*OPC?` / `*WAI` then wait until it is complete,
  including all `AVER:COUN` averages with rms or vector averaging.
- **Overlapped commands:** most settings finish after the next command starts; follow them with
  `*OPC?`.
- **Errors:** `SYST:ERR?` gives `<code>,"<message>"` (0 when empty); the queue holds 20. `*CLS`
  and `SYST:PRES` clear it.

## Commands used by the type (every setting also has a `?` query)

| Setting | Command |
|---|---|
| Measurement type | `INST:SEL SWEP/FFT/NETW` |
| Frequency | `FREQ:STAR/STOP/CENT/SPAN` (0 - 150 MHz; span 0 is zero span) |
| Resolution bandwidth | `BAND` (1.1 Hz - 17 kHz in steps 1.1, 2.3, 4.5, 9.1, 18 ... 17000), coupling `BAND:AUTO` |
| Video bandwidth | `BAND:VID` (0.019 Hz - 26.2 kHz), `BAND:VID:STAT` |
| Sweep | `SWE:TIME` (1 ms - 1.718e6 s), `SWE:SPAC LIN/LOG` (log only in network) |
| Detector | `DET POS/SAMP` (peak for spectrum, sample for network) |
| Averaging | `AVER ON/OFF`, `AVER:COUN` (1-1024), `AVER:TYPE RMS/VECT/MAX` |
| Input | `INP:IMP 50/75/1E6`, `POW:RANG` (-20 to +21.76 dBm), `POW:RANG:AUTO` |
| Source | `SOUR:OUTP ON/OFF`, `SOUR:POW` (-56.7 to +15 dBm) |
| Trace result | `DISP<n>:RES SPEC/TRAN/REFL/VSWR/IMP/S11/S21/S12/S22` (also data and math registers) |
| Format | `CALC<n>:FORM`, `DISP<n>:GRAT:TYPE POL/SCH` |
| Scale | `DISP<n>:Y:PDIV`, `:RLEV`, `:RPOS`, `:RLEV:AUTO` (follows the input range), `:AUTO ONCE` |
| Marker | `MARK:STAT` (all markers), `MARK<n>:X`, `MARK<n>:Y?`, `MARK<n>:Y:COMP?` (polar/Smith), `MARK<n>:MAX/MIN` |
| Screen | `SCR:FORM SING/ULOW/FBAC`, `SCR:ACT A/B` |
| Status | `STAT:OPER:COND?`, `STAT:QUES:POW:COND?`, `STAT:QUES:FREQ:COND?` |

Status bits (chapter 5):
- Standard Operation: 0 calibrating, 1 settling, 2 ranging, 3 sweeping, 4 measuring, 5 waiting
  for trigger, 6 waiting for arm, 8 averaging, 14 program running.
- Questionable Power: 0 input overloaded, 1 uncal oversweep (sweep too fast), 2 input tripped,
  3 source tripped, 4 ADC overloaded. `INP:TRIP:CLE` and `SOUR:OUTP:PROT:CLE` close the
  protection relays again.
- Questionable Frequency: 0 span uncalibrated, 1 LO unlocked, 2 reference unlocked.

## What the type does with it

- Waits for `*OPC?` after the sweep, input and source settings.
- Reads the displayed trace in binary: `FORM REAL,32;:CALC<n>:DATA?;:FORM ASC,3`, putting the
  analyzer back in its preset ASCII format.
- The web display uses four format features added for this analyzer (device-type-format.md,
  section 15): `points: 401`, global start and stop shared by both traces,
  `smith: {graticule: [SCH]}` and `ref_position_per_division: 10`. In polar and Smith chart it
  takes the outer circle's value from the reference level (`circle_scale: ref_level`), and
  1.0.2 converts the Smith chart's impedance data to gamma (`smith_data: impedance`).
- `safe_off` turns the source off.

## Bench results (2026-11-29, raw queries, nothing set)

- **Every query of the type answers**, without quotes: `INST:SEL?` `SWEP`, `DISP<n>:RES?` `INP`
  (the type reads it as spectrum), `CALC<n>:FORM?` `MLOG`, `DISP<n>:GRAT:TYPE?` `POL`,
  `SCR:FORM?` `SING`, `SCR:ACT?` `A`, `SWE:SPAC?` `LIN`, `DET?` `POS`, `AVER:TYPE?` `RMS`;
  numbers as `+1.00000000E+005`, bools as `+0`/`+1`, `DISP<n>:Y:RPOS?` `+100`. Each takes
  20-70 ms (`FREQ:SPAN?` once 1.1 s).
- `MARK<n>:Y:COMP?` outside polar answers `-9.9E+037,-9.9E+037` and queues
  `-221,"Settings conflict; Trace Type must be POLAR or SMITH CHART."` (the type reads it only in
  polar format).
- **Traces:** `CALC<n>:DATA?` gives 401 values (0.66 s in ASCII with 3 digits). With
  `FORM REAL,32` it is a 1604-byte big-endian block (`#41604...`), read in about 0.1 s, and the
  `FORM ASC,3` after it in the same message runs once the block has been read. If the block is
  cut short (a raw read stopping at a newline byte in the data) the next command interrupts it:
  `-410,"Query INTERRUPTED"`, and the rest of the message, `FORM ASC,3` included, is lost.
- `*OPC?` answers `+1` in 0.2 s; `FORM?` answers `ASC,+3`.
- **This unit reports its local oscillator unlocked:** `-240,"Hardware error; Local Oscillator
  Unlocked"` is queued about every 2.5 s (the queue was full, ending in `-350,"Too many
  errors"`), and `STAT:QUES:FREQ:COND?` stays at 2 (LO unlocked). With `check_after_set` such an
  error, arriving while a set is checked, fails the set. The trace read -82 to -52 dBm with
  nothing connected.

- **The type through the server** (commit `5ead92a`): Check passes 53, skips 2 (the polar
  marker), and fails only on the LO-unlocked error above. Both traces read as 401 values. The web
  display draws the spectrum with the analyzer's scale (reference -20 dBm at the top, 10 dB/div).

- **Just after a measurement-type change** (`INST:SEL`) `CALC<n>:DATA?` answers with a NaN for
  every point until the first sweep in the new mode. The server sent those as `NaN` in JSON,
  which the browser couldn't parse, so the web client dropped the answer and the Live loop
  waited for it forever ("reading the sweep..."). Non-finite numbers are now sent as `null`.
- **Network mode turns the source on:** switching to `INST:SEL NETW` set `SOUR:OUTP` to on.
- `DISP<n>:RES REFL` in network mode was refused: `-221,"Settings conflict; NORM REFL COEF
  Measurement Required (See SWEPT NETWORK under Meas Type)"`; the result stayed S21.

- **Polar and Smith scale:** in polar format with the Smith graticule, trace A read PDIV 0.001
  and reference level 0.004 (4 divisions of 0.001: the reference level is the polar chart's
  outer circle).
- **With the Smith graticule the data is impedance, not gamma:** `CALC<n>:DATA?` and the marker
  give normalized impedance z = (1 + gamma) / (1 - gamma). The bench values near 1 + j0 were z
  for a gamma near 0, not |gamma| near 1. The analyzer plots gamma, and the outer circle is still
  the reference level: with RLEV 0.02 its screen shows "20 mUnit" and the trace as a small burst
  in the middle, with the marker reading 995.7 mU 0.1 deg (z). Type 1.0.2 says so
  (`smith_data: impedance`), and the web display converts z to gamma and uses the reference level
  as the outer circle. 1.0.0 drew z as gamma at the polar scale; 1.0.1 drew it on the unit chart
  (`smith_scale: 1`), where the trace was a dot at the centre.

## Still to check on the bench

- The units of the polar data in each result (ratio or volts).
