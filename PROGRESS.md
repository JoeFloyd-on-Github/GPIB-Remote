# GPIB-Remote: progress

Status as of **2026-11-28**. The Pi runs commit `834ce57` (server 0.3.0). This file is for
people and for LLMs picking up the work: what exists, what each instrument can do, what was hard
and how it was solved, and what is still open.

The working rules (YAML-only devices, web and CLI kept in step, device documentation, bench
safety) are in [CLAUDE.md](CLAUDE.md). The original design is [docs/PLAN.md](docs/PLAN.md).
**Update this file with every significant change:** a new type version, a feature, a fix, or a
bench result.

## At a glance

| Area | State |
|---|---|
| Server on the Pi | Running as a systemd service: TCP 9000 (JSON Lines), HTTP and WebSocket 8080. Board 0 is the real bus; board 9 is a simulated board. |
| Device types | 11 types, 27 versions, all YAML; `hp.3455a` 1.1.0 and `tektronix.tds684b` 1.0.0 also have helper modules. 3 are verified (E3631A, generic SCPI, raw); the rest are partly tried on the bench (see below). |
| CLI `gpibctl` | Everything the server offers, plus menu mode, an interactive shell and `docs`. Standard library only, downloadable from the web client. |
| Web client | Instrument pages, live charts, analyzer traces (rectangular, Smith, polar), multi-channel oscilloscope display, locks, instance editor, type browser, YAML editor, new-type wizard (with a Helpers step), raw console, Docs. |
| Helpers | Types may come with a Python helper module for what the YAML can't express (encode, parse, fields, sim slots), run in a MicroPython seccomp sandbox on the Pi. Built on the Pi by `deploy/build-helper-runtime.sh` (2026-11-28); the helper tests pass there in the sandbox, and in CPython mode on Windows. |
| Testing | 111 unit tests (108 run + 3 sandbox skipped off-Pi) against the simulator. The simulator test of a type or draft (`types.test`), simulated instruments on board 9, and the read-only Check of a real instrument (`dev.check`). CI builds and installs the Pi installer. |
| Documentation | Guides for adding a device, the type format, and simulation and testing (in the web client and `gpibctl docs`); device notes and manuals for 7 instruments. |
| Test scripts | `cli/gpibctl/api.py` with supply, meter and thermometer roles; `scripts/nickel_plating.py` (simulator only so far). |

## Instruments

All on GPIB board 0 of the Pi.

| Address | Instrument | Instance | Type (latest) | Verified | Tried on the bench | Notes |
|---|---|---|---|---|---|---|
| 1 | HP 3455A DVM | `dmm1` | `hp.3455a` 1.1.0 | no | Status bytes decoded; DC volts settings; 1.1.0's settings and readouts read back on the bench (Check) | [hp-3455a](docs/devices/hp-3455a/README.md) |
| 5 | HP 6632A supply | `bench-psu` | `hp.6632a` 1.4.0 | no | All queries (ROM B01); settings are write-only on this unit; output never turned on | [hp-6632a](docs/devices/hp-6632a/README.md) |
| 8 | Agilent E3631A supply | `e3631a` | `agilent.e3631a` 1.1.0 | yes | Settings, output, tracking (phases 1 to 3) | none yet (see open items) |
| 16 | HP 8714ES network analyzer | `vna` | `hp.8714es` 1.3.0 | no | Every query (firmware E.06.02); binary traces, *OPC? waits, single sweep | [hp-8714es](docs/devices/hp-8714es/README.md) |
| 17 | HP 3456A DVM | `dmm17` | `hp.3456a` 1.0.0 | no | Registers, triggered readings | [hp-3456a](docs/devices/hp-3456a/README.md) |
| 30 | HP 3589A spectrum/network analyzer | `sa3589` | `hp.3589a` 1.0.2 | no | Check (all settings and readouts, binary traces) and the web display, read-only; settings not yet changed from here. This unit reports its LO unlocked (error -240 every ~2.5 s) | [hp-3589a](docs/devices/hp-3589a/README.md) |
| 23 | HP 3457A DMM | `dmm3457` | `hp.3457a` 1.3.1 | no | DC volts and ohms (7.5 digits, NPLC 100); AC not yet | [hp-3457a](docs/devices/hp-3457a/README.md) |
| 29 | Tektronix TDS 684B oscilloscope | `scope` | `tektronix.tds684b` 1.1.4 | no | `1.1.4` parses `*OPT?` (`opt_2f`, `opt_1m`) and filters enum options by installed hardware options | [tektronix-tds684b](docs/devices/tektronix-tds684b/README.md) |
| 28 | Tektronix TDS 754C oscilloscope | `tds754c` | `tektronix.tds754c` 1.0.1 | no | Option `1M` (no `2F`); `1.0.1` parses `*OPT?` and hides `DIFF`/`INT`/`FFT` automatically | [tektronix-tds754c](docs/devices/tektronix-tds754c/README.md) |
| 3 | HP 5334A universal counter | `cnt5334a` | `hp.5334a` 1.0.2 | no | `ID`, `TE`, `read`, and `check` on addr 3 (doesn't show in `FindLstn`); `1.0.2` uses `ready_bit: 1` serial-poll readiness check | [hp-5334a](docs/devices/hp-5334a/README.md) |

The E3631A was at address 5 in the first sessions; the 6632A has that address now. Check with
`gpibctl listeners` before assuming an address.

**Still to be written** (from the bench list in PLAN.md 4.4):
- HP 5334B counter;
- HP 8713B and 8714ET network analyzers;
- HP 8591C spectrum analyzer.

Until then, `generic.scpi` or `generic.raw` gives raw access.

## Timeline

| Date | Commit | What |
|---|---|---|
| 2026-11-26 | `9a8080f`..`9d34215` | Pi set up (linux-gpib 4.3.6 on the 2016 Jessie kernel); plan: plain TCP, no TLS, control locks, bench list. |
| 2026-11-26 | `1f09da0` | Phase 0: Python 3.11 built without ssl on the Pi; ctypes linux-gpib backend; JSON Lines TCP server; offline package install. |
| 2026-11-26 | `ec145bf` | Phase 1: YAML device types with a validator; instances; control locks; polling; type-driven simulator. |
| 2026-11-26 | `76cd2ca` | The service keeps no GitHub credentials; `save_device_data.py` copies the Pi's data history to GitHub from a PC. |
| 2026-11-26 | `1936eb8` | Phase 2: full `gpibctl` with shell and menu mode. |
| 2026-11-26 | `1862466` | Phase 3: web client (standard-library HTTP and WebSocket server, plain JavaScript client). |
| 2026-11-26 | `8ba9349` | Test-script API with roles; nickel plating proof of concept. |
| 2026-11-27 | `e4f31d5`, `d7ac412` | CLI download from the web client; Pi installer and CI that builds, installs and releases it. |
| 2026-11-27 | `faa9a9a`..`ec4fe63` | 6632A on the bench; 8714ES and talk-only meter types; 3455A/3456A settings read back from status bytes; settings restore; analyzer trace display. |
| 2026-11-28 | `8289a70` | Stale errors no longer fail sets; 6632A status register decoded. |
| 2026-11-28 | `c77255e` | Device notes and manuals per instrument (docs/devices/). |
| 2026-11-28 | `cb39c5a`, `e65df93` | 8714ES 1.3.0 from the Programmer's Guide: *OPC? waits, binary traces. |
| 2026-11-28 | `c184b8e` | Open web pages reload when the server's web files change. |
| 2026-11-28 | `f046ca3`..`58f9a91` | 3457A 1.2.0 to 1.3.1: HIRES digit, overload, NPLC list, uncertainty from the specifications, read-backs, 30 s timeout; DC volts and ohms on the bench. |
| 2026-11-28 | `834ce57` | Guides for adding a device; simulator test of types; simulated instruments on board 9; read-only Check; web Docs and the new-type wizard; `gpibctl docs`. |
| 2026-11-28 | `779632e`, `1502bfe` | Device helpers ([design](docs/design-device-helpers.md)): helper modules with types, the MicroPython seccomp sandbox (built on the Pi; runner fix: no stdout flush, which is fsync in MicroPython), wizard Helpers step, editor and CLI support, `hp.3455a` 1.1.0. Instrument cards' controls no longer overflow narrow cards. |
| 2026-11-29 | `tektronix.tds684b` | Added `tektronix.tds684b` 1.0.0 + `parse_wfmpre` helper, integer `block` formats (`int8`/`uint8`/`int16`/`uint16`), `display.kind: oscilloscope` multi-channel web display (`web/js/scope.js`), and CLI `get --full` time/volts CSV. |
| 2026-11-29 | `5ead92a` | `hp.3589a` 1.0.0 from the HP-IB Programmer's Reference (Opweb scan, read by OCR). Analyzer display: a fixed number of points (`points: 401`), global sweep settings shared by every trace, Smith chart as polar format plus graticule (`smith`), reference position in percent (`ref_position_per_division`), `circle_scale`; simulator `sweep: <points>`. |
| 2026-11-29 | `41a338d` | NaN and infinities sent as JSON `null` (the 3589A's trace after a measurement-type change stalled Live). |
| 2026-11-29 | `13f9ffd`, (uncommitted) | `hp.3589a` 1.0.1 and 1.0.2: with the Smith graticule the analyzer gives normalized impedance; `smith_data: impedance` makes the web display convert it to gamma, with the reference level as the outer circle, matching the analyzer's screen. |

**Phases of PLAN.md:**
- 0 to 3: done.
- 4 (traces): done for the network analyzer (8714ES); a scope is not done.
- 5 (front panels and authoring): authoring is done (YAML editor, wizard, `types.put`, simulator
  tests); panels, softkeys and a safe bus scan are not.
- 6 (library): in progress (table above).

## What works now

- **Device type format:**
  - enums, bools, numbers, text;
  - channels, with `select` or `{channel.n}` in commands;
  - limits narrowed per instance;
  - error queues with `check_after_set` and code meanings;
  - completion waits (`complete`, `wait`);
  - settings inferred or read back from status readouts (`infer`, `readback`), and status bits
    decoded (`decode`);
  - `rereads`, `assumes`, `unless`/`only`;
  - binary block traces, `add` (an extra digit), `overload`, and `accuracy` (uncertainty from
    the specification tables);
  - menus, displays, roles, restore, and simulator hints;
  - helper modules (section 20 of the format): Python functions in four slots (encode, parse,
    fields, sim), with `field:` consumers for settings decoded by a helper.

  All of it is documented in [docs/device-type-format.md](docs/device-type-format.md).
- **Runtime:**
  - one bus worker per board;
  - polling only while someone watches;
  - control locks with idle expiry and take-over;
  - settings remembered and restored when an instrument comes back;
  - safe state on disconnect, opt-in per instance;
  - an audit log.
- **Authoring and testing:**
  - types are versioned and immutable in a git data directory on the Pi;
  - validator messages are `path: message`;
  - `types.test` runs every control, readout and action of a type or a draft against a
    simulator built from it;
  - simulated instruments go on the virtual board 9;
  - `dev.check` is a read-only check of a real instrument.
- **Clients:** the CLI and the web client in step (parity map in CLAUDE.md). The web client has
  the wizard, the CLI has `menu`/`shell`.
- **Deployment:**
  - the self-extracting installer (`deploy/build_installer.py`) or `install.sh` from a
    checkout;
  - CI on GitHub Actions;
  - the CLI zip is served by the server itself.

## Open items

- **Helper sandbox:** built and tested on the Pi. Not yet tried: the wizard's Helpers step
  against the Pi. CI doesn't build the runtime.
- **`hp.3455a` 1.1.0 on the bench:** `gpibctl check dmm1` passed (2026-11-28, `dmm1` switched
  to 1.1.0 with restore off, then back to 1.0.0): all six settings decoded (DCV, AUTO, INT, high
  resolution on, auto-cal on, math off) and the readouts read (reading -0.119402 V, setup
  `;F=>`, `range_shown` 1, the 1 V range under autorange). Still to do: compare with the front
  panel, and `range_shown` with inputs on other ranges. `dmm1` runs 1.1.0 since 2026-11-28.

- **`hp.3456a` 1.0.0 has three truncated option labels:**
  - `OHM_OC` and `OHMF_OC` (`{label: 2-wire kilohms, offset compensated, ...}`) lose "offset
    compensated" at the comma (YAML flow mapping), which becomes a stray key;
  - `PASS_FAIL` (`Pass/fail (limits L, U)`) is cut the same way.

  Fix them in a new version (1.0.1) with quoted labels.
- **The validator ignores unknown keys** inside controls, readouts, actions, options and sim. A
  misspelt key does nothing. Rejecting them (with a "did you mean") would catch mistakes early;
  check the built-ins first.
- **The E3631A has no device notes or manuals** in `docs/devices/` (its User's Guide,
  chapter 4, is named in the type only).
- **[docs/devices/README.md](docs/devices/README.md) bench list is out of date:** it lists 1,
  5, 16 and 17. The 3457A at 23 and the E3631A at 8 are missing.
- **Out-of-date status text:** README "Status: phase 3" and the PLAN.md progress list stop at
  phase 3. Point them at this file or bring them up to date.
- **3457A:** AC functions, `ACBAND` and an overload not yet seen on the meter.
- **8714ES, 6632A, 3455A, 3456A:** settle what remains and set `verified: true` in a new
  version once everything has been tried.
- **Phase 4/5/6 work:**
  - a scope type (TDS754C) and waveforms;
  - front panels and softkeys;
  - a safe bus scan with identity probes;
  - SRQ-driven reads for slow measurements;
  - the remaining instruments.
- **Nickel plating script:** tried against the simulator only.
- **CLI `docs` in a real console:** colour and paging on Windows are untested; plain output is
  tested.
- **Wizard:** checked by hand in the browser only; no JavaScript test runner (no Node.js on the
  development PC).

## Problems encountered and how they were solved

### The Pi and its platform

| Problem | Solution |
|---|---|
| Root filesystem 99% full | `raspi-config --expand-rootfs`. |
| Jessie's apt mirror is gone | Point `sources.list` at `legacy.raspbian.org`. |
| No kernel headers for the 2016 kernel `4.1.18-v7+ #846` | Rebuilt the source tree from the matching `raspberrypi/linux` commit, `/proc/config.gz` and `Module.symvers` from the firmware repository ([pi-setup.md](docs/pi-setup.md)). |
| linux-gpib's LPVO driver needs kernel 4.12+ | Left it out of the build. |
| Jessie's Python is 3.4, and pip has no ssl | Built Python 3.11 without ssl. Packages are fetched on a PC (`fetch_packages.py`) and installed offline. The server uses the standard library plus PyYAML only. |
| A kernel upgrade would break the GPIB and WiFi modules | Hold the kernel packages; the owner rebuilds modules if it ever changes. |
| The service must not hold GitHub credentials | The data repository stays local. `scripts/save_device_data.py` on a PC fetches and pushes it to the `device-data` branch. |

### Server and protocol

| Problem | Solution |
|---|---|
| The 8714ES refuses the marker-value query in Smith format, so every poll queued an error. The next set then read that old error and was reported as failed, although the analyzer took the setting. | Sets with `check_after_set` empty the error queue first and report only the errors the set caused. The type got `unless` (don't poll in those formats). |
| The 8714ES changes the display format when the measurement changes | `rereads: [format]` on the measurement control. |
| Overlapped commands (sweeps) were read back before they finished | `complete: {query: '*OPC?'}` and `wait: true`, in the same bus operation. |
| ASCII traces were slow | Binary definite-length blocks (`block: float32`); the backend reads until the whole block and its terminator have arrived. |
| Pre-SCPI instruments can't report their setup by query (3455A, 3456A) | Settings decoded from status bytes (`readback` cases on a text readout), or reported as assumed. |
| The 6632A has no setting queries (VSET? etc. give error 8) | Settings are write-only and reported as assumed. Output state is inferred from the STS? CV/CC bits (`infer`). |
| The 3457A gives 7.5 digits only with a second query (RMATH HIRES) | `add`: a second query in the same operation whose number is added. The sum is rounded to 10 significant digits to avoid binary noise. |
| The 3457A answers enum queries as numbers (` 1.0000000E+00`, ` 500.00000E-06`) | Enum answers also match options by number. |
| A 3457A reading at NPLC 100 with autozero took over 10 s | Timeout 30 s in 1.3.1. |
| After a deploy, open pages ran old JavaScript against the new server | The server sends a fingerprint of its web files; a page that reconnects to a different one reloads. |
| The CLI download unpacked one folder too deep on Windows | Files at the top of the zip, plus a `gpibctl.cmd` launcher. |
| PDFs looked modified after checkout (CRLF conversion) | `*.pdf binary` in `.gitattributes`; manuals are left out of the installer. |

### Testing and authoring

| Problem | Solution |
|---|---|
| A type could only be tried on real hardware | `types.test` builds a simulator from the type and exercises every control, readout and action, reporting the commands sent. Simulated instruments on virtual board 9 let the pages and menus be tried. |
| Per-channel actions (8714ES `{channel.n}`) weren't recognised by the simulator | The simulator renders the action commands per channel. |
| Settings read back from status bytes can't be simulated | The test reports them as skipped, with the reason, not failed. |
| Some mistakes can't be caught by a simulator built from the same type (a misspelt query is answered anyway) | The guide says so, and the read-only Check on the real instrument covers it. |
| Truncated YAML labels at a comma (`hp.3456a`) | Documented as a pitfall in the format reference. The wizard's YAML writer quotes anything with a comma. The fix to the type is still open. |
| The wizard's enum choices with number-like names came out reordered (`'10'` before `'0.02'`), because JavaScript objects put integer-like keys first | The YAML writer uses a `Map` for options. |
| `1e38` in YAML is a string to PyYAML (YAML 1.1) | The wizard writes `1.0e+38`; the format reference says so. |

### Working on the code (for LLM sessions)

| Problem | Solution |
|---|---|
| Git Bash heredocs turned `"\n"` in Python source into real newlines, or failed on quotes | Write a script file and run it, or use the Edit tool. |
| A script wrote `r"\3"` as the control character `\x03` | Scan new files for control and non-ASCII characters before committing. |
| The browser pane is too narrow for layout checks | Emulate 1280x900, then reset to desktop. |
| JavaScript can't be checked without Node.js | Load the page in the in-app browser, read the console, and import modules in the page to test pure functions. |
| The server needs ~25 s after a deploy before it listens | Wait before checking; the first command may be refused. |

## Tips and tricks

### Finding out what an instrument does

- **Look before you write a type.** Use `gpibctl listeners` to find addresses, then
  `gpibctl query PAD "ID?"` (or `*IDN?` for SCPI) for the identity. Ask only queries while
  exploring.
- **Manual vs firmware:** the manual and the instrument disagree more often than you'd hope.
  The bench 6632A (ROM B01) answers none of the setting queries (VSET? and the rest give error
  8), and the 8714ES puts its `*IDN?` answer in quotes. Record what the instrument actually does in the device notes.
- **Raw access:** `generic.scpi` and `generic.raw` give raw access to an instrument before it
  has a type.

### Writing and testing types

- **Getting started:** start from the closest built-in type (table in
  [adding-a-device.md](docs/adding-a-device.md)) or the wizard. The wizard's **Ask** buttons
  copy real answers into the identity and the simulator values.
- **Simulator test output:** `gpibctl type test FILE -v` shows every command sent. Compare them
  with the manual line by line; that is the cheapest way to catch a wrong command.
- **Trying it out:** `gpibctl sim TYPE` gives a simulated instrument you can drive with
  `state`, `set`, `menu` and the web page, without touching the bench.
- **First contact:** `gpibctl check INSTANCE` is read-only and the safe first contact with a
  real instrument. `--settings-only` skips readings, which matters where a reading changes the
  instrument (the 3457A's `TRIG SGL`).
- **Status bits:** decode them in the type (`decode`) rather than in a client: both clients and
  the API then get them.
- **Slow readings:** give them a timeout that covers the slowest case, and poll only what users
  watch.

### Reading the docs

- **In a terminal:** `gpibctl docs`, `gpibctl docs format 8`, `gpibctl docs adding cookbook`,
  `gpibctl docs --find check_after_set`, `gpibctl docs hp-3457a`.
- **In the browser:** the Docs page. Both read the server's own copies, so they match the
  software it runs.

### Running things

- **Local server:** run it on spare ports (9100/8190) with a scratch data directory and
  `--no-git`. It never touches the Pi.
- **On the Pi:** `/opt/gpibremote/venv/bin/python /opt/gpibremote/app/cli/gpibctl ls`.
- **Choosing the server:** `--host`, then `GPIBREMOTE_HOST`, then `~/.gpibctl.ini`.
- **Without a client:** `nc 192.168.1.157 9000` and one JSON request per line.
