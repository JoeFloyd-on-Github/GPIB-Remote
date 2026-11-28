# Adding a device

How to go from an instrument's manual to a device type that is tested, in use on the bench,
and deployed with the server. You need:
- the manual's programming chapter;
- this software (the web client or `gpibctl`);
- the instrument itself, for the last steps.

**Reading this:** in the web client under **Docs**, or in a terminal with `gpibctl docs adding`
(one step: `gpibctl docs adding 5`; the type format: `gpibctl docs format`).

**Related pages:**
- [device-type-format.md](device-type-format.md): every YAML key.
- [simulation-and-testing.md](simulation-and-testing.md): the simulator and the tests in
  detail.

## The workflow at a glance

| Step | What you do | Where | Needs the instrument |
|---|---|---|---|
| 1 | Collect the manual and fill in the worksheet | the manual | no |
| 2 | Look at the instrument with raw commands (read only) | web **Raw GPIB**, `gpibctl query` | yes (optional at this point) |
| 3 | Write the type | web **Types > New type (wizard)**, the YAML editor, or a `.yaml` file | no |
| 4 | Validate it | **Validate**, `gpibctl type validate FILE` | no |
| 5 | Test it in the simulator | **Test in simulator**, `gpibctl type test FILE` | no |
| 6 | Save it on the server | **Save**, `gpibctl type push FILE` | no |
| 7 | Try it as a simulated instrument | **Simulate instrument**, `gpibctl sim TYPE` | no |
| 8 | Add the real instrument and check it (read only) | **Add an instrument**, **Check**; `gpibctl inst create`, `gpibctl check` | yes |
| 9 | Try each setting on the instrument, carefully | the instrument's page, `gpibctl set` | yes |
| 10 | Fix, raise the version, repeat 4 to 9 | | |
| 11 | Make it a built-in type: file, notes, unit test, commit, deploy | the repository, the Pi | no |

Steps 1 to 7 need no hardware. They can be done anywhere the web client or `gpibctl` reaches
the server, or on your own PC with a local simulated server (see
[simulation-and-testing.md](simulation-and-testing.md#local-simulated-server)).

## Safety first

The server sends whatever the type says. Before any step that talks to a real instrument:
- **Outputs stay off.** Don't turn on supply outputs, RF power or sources while testing a type.
  Test output controls with nothing connected, or not at all until the owner agrees.
- **No ohms or current functions without asking.** On a meter, the ohms functions push a test
  current into whatever is on the input, and current functions put a shunt across it. Ask the
  owner what is connected first.
- **Read before you write.** Start with queries (identity, error, settings). Send settings only
  once the queries work, and set them back afterwards.
- **Return the instrument to local** (`gpibctl local PAD`, or **Raw GPIB > Go to local**) and to its
  free-running state when you finish, so the front panel works again.
- **Instruments others use:** take the control lock (`dev.lock`, or the page's **Take control**)
  while you work.

## 1. Collect the manual and fill in the worksheet

**Which manual:** you need the chapter that lists the remote commands. It may be called
*Programming*, *Remote operation*, *HP-IB* or *Command reference*. You also want the
specifications chapter if you plan an uncertainty readout. Keep a copy in
`docs/devices/<model>/manuals/` (see step 11), and note where it came from.

**The worksheet:** answer these questions from the manual. Each answer becomes a few lines of
YAML (the right column says where).

| Question | Look for | Becomes |
|---|---|---|
| What ends a command and a response? | "terminator", "EOI", "line feed", "CR LF" | `connection.eos`, `write_termination` |
| How long can the slowest operation take? | reading time at the longest integration, sweep time, self-test | `connection.timeout` |
| Does it need a pause between commands? | rarely stated; old instruments that lose commands | `connection.delay` |
| How does it identify itself? | `*IDN?` (SCPI / IEEE 488.2), `ID?`, or nothing | `identify.probe`, `identify.match` |
| How are errors reported? | `SYST:ERR?`, `ERR?`, an error register, a status byte bit | `errors.query`, `errors.none`, `errors.codes` |
| Does a command keep running after it is accepted? | "overlapped", "*OPC?", "*WAI" | `complete`, `wait: true` |
| What must be sent once before use? | output format, EOI on, headers off | `init` |
| What turns the outputs off? | "OUTP OFF", "OUT 0" | `safe_off` |
| Several identical channels or outputs? | "INST:SEL", "CH1/CH2", numbered commands | `channels` |
| For each **setting**: the command, the query, the values, units, limits and power-on value | the command reference | one `controls` entry each |
| For each **measurement**: how to trigger and read it, its format, its overload value | "TRIG", "READ?", "MEAS?", "talk-only" | one `readouts` entry each |
| Can a setting not be queried, but is shown in a status byte or register? | "status", "learn", "B", "STS?" | `infer`, `readback`, `decode` |
| Which **commands with no value** are useful? | reset, self-test, self-cal, clear, single sweep | `actions` |
| What does reset or power-on set? | the reset table | `assumes` on the reset action |
| Does one setting change another? | "selecting a function turns autorange on" | `rereads`, or note it in `description` |
| Does it forget its setup at power-off? | | `restore: true` |
| What is the accuracy? | the specifications table | an `accuracy` readout |

**Tips:**
- **Write down the exact command spelling.** The short form (`VOLT`) is usually safer than the
  long one (`VOLTAGE`), and old HP instruments want upper case.
- **Old instruments often can't be queried at all.** Then the server shows the last value it set,
  marked *assumed*. That is normal. Say so in the type's `description`.
- **Manuals have mistakes.** Anything the instrument does differently goes in the type's
  `notes` and in the device's notes page (step 11).

## 2. Look at the instrument with raw commands

Raw access needs no type. Use it to confirm the basics before writing YAML.

**Web client:** **Raw GPIB** page.
- **Find listeners** lists the addresses that answer.
- Type a command and press **Query** (write, then read) or **Write**.
- **Serial poll**, **Device clear**, **Go to local** and **Trigger** are buttons.
- A simulated board (normally board 9) works here too.

**CLI:**

```
python cli/gpibctl listeners                 # addresses where something answers
python cli/gpibctl query 23 "ID?"            # write, then read the answer
python cli/gpibctl query 23 "NPLC?"
python cli/gpibctl write 23 "END ALWAYS"     # write only
python cli/gpibctl poll 23                   # serial poll (status byte)
python cli/gpibctl local 23                  # back to front-panel control
```

**What to confirm:**
- **Identity:** the probe and the exact answer. Your `identify.match` regular expression must
  match it.
- **Terminator:** whether answers end cleanly. A read that times out although the instrument
  answered usually means a wrong `eos`; try EOI only (`eos: null`).
- **Queries:** which ones answer and what the answers look like. ` 10.000000E+00`, `+1`, `ON`
  and `"DCV"` all need different `parse` rules.
- **Bad commands:** what an unknown command does to the error query. This tells you
  `errors.none`.
- **Timing:** how long the slowest reading takes (set `timeout` above it).

Raw access to an address that belongs to an instance obeys that instance's lock.

## 3. Write the type

Start from one of these:
- **The wizard (web client):** **Types > New type (wizard)...** asks for each part in turn: the
  instrument, how it talks (terminations, timeout, identify, errors), channels, controls,
  readouts and actions, with the simulator's answers alongside. Give it the instrument's address
  and its **Ask** buttons send the query you typed and show the answer, so you can copy the real
  identity and see what a query returns. The last page shows the YAML, lists what is missing, and
  has **Validate**, **Test in simulator** and **Save** (steps 4 to 6). **Open in editor** carries
  the draft on to the YAML editor, for what the wizard doesn't cover (menu, roles, settings
  decoded from status bytes, traces, accuracy). The draft is kept in the browser until you start
  over, so you can leave and come back.
- **The YAML editor (web client):** **Types > New type (YAML)...** opens an editor holding `generic.scpi`. Change
  `type:` to your new name, keep `version: '1.0.0'`, and edit. Or open the type closest to
  yours and press **Edit as new version...**, then change `type:`.
- **As a file:** copy the skeleton below, or the closest built-in type, into a new folder.
  Built-in types are in `devices/types/<type>/<version>.yaml`.

**Pick the closest example:**

| Your instrument | Start from |
|---|---|
| SCPI instrument (answers `*IDN?`, has `SYST:ERR?`) | `generic.scpi`, `agilent.e3631a` |
| SCPI power supply with several outputs | `agilent.e3631a` |
| Pre-SCPI HP supply with a status register | `hp.6632a` |
| Pre-SCPI HP meter whose settings can be queried | `hp.3457a` |
| Old meter that reports its setup only as status bytes | `hp.3455a` |
| Meter with coded commands (`F1R3`) | `hp.3456a` |
| Network or spectrum analyzer with traces | `hp.8714es` |
| Talk-only instrument (no commands) | `generic.talk-meter` |

### Skeleton

```yaml
schema: 1
type: acme.dmm100              # vendor.model, lowercase
version: '1.0.0'
title: ACME DMM-100 Multimeter
manufacturer: ACME
model: DMM-100
verified: false                # true in a later version, once tried on the instrument
description: >
  What it is, and anything a user should know: which settings can't be read back, what
  taking a reading does to the instrument.
references:
  - ACME DMM-100 Programming Manual, part 1234-5678, 1990, chapter 4 (docs/devices/acme-dmm100/manuals)
notes: >
  1.0.0: first version, from the manual.

connection:
  eos: "\n"
  write_termination: "\n"
  timeout: 5s

identify:
  probe: '*IDN?'
  match: '^ACME,DMM-100,'

errors:
  query: 'SYST:ERR?'
  none: '^\+?0,'
  check_after_set: true

init: []

controls:
  function:
    kind: enum
    label: Function
    set: 'FUNC {value}'
    get: 'FUNC?'
    options:
      DCV: {label: DC volts, token: 'VOLT:DC', match: 'VOLT'}
      OHM: {label: 2-wire ohms, token: 'RES', match: 'RES'}
  range:
    kind: number
    label: Range
    unit: V
    min: 0
    max: 1000
    set: 'RANGE {value}'
    get: 'RANGE?'
  autorange:
    kind: bool
    label: Autorange
    set: 'RANGE:AUTO {value}'
    get: 'RANGE:AUTO?'
    values: {'on': 'ON', 'off': 'OFF'}

readouts:
  reading:
    label: Reading
    query: 'READ?'
    parse: number
    poll: 2s
    overload: 9.9e+37

actions:
  reset:
    label: Reset
    send: ['*RST']
    confirm: true
    refresh: true
    resets: true

menu:
  - Measurement: [function, range, autorange, reading]
  - System: [reset]

roles:
  meter:
    function: function
    functions: {dcv: DCV, ohm2: OHM}
    reading: reading
    range: range
    autorange: autorange
    reset: reset

sim:
  identity: 'ACME,DMM-100,0,1.0'
  readouts:
    reading: {value: 1.234567, noise: 0.000005}
```

### Translating the manual: a cookbook

Each row is something a manual says, and how it is written in the type.

| The manual says | Write |
|---|---|
| "Commands end with LF; responses end with CR LF" | `connection: {write_termination: "\n", eos: "\n"}` (only the last byte of `eos` matters) |
| "The instrument asserts EOI with the last byte" and answers have no terminator | `eos: null` |
| "A 100 PLC reading takes up to 7 s" | `timeout: 30s` (allow for autozero and the slowest case) |
| "`*IDN?` returns `HEWLETT-PACKARD,E3631A,0,1.6-5.0-1.0`" | `identify: {probe: '*IDN?', match: '^HEWLETT-PACKARD,E3631A,'}` |
| "`ID?` returns `HP3457A`" | `identify: {probe: 'ID?', match: '3457A'}` |
| "`SYST:ERR?` returns `+0,"No error"` or an error number and message" | `errors: {query: 'SYST:ERR?', none: '^\+?0,', check_after_set: true}` |
| "`ERR?` returns the error register; 0 means no error" | `errors: {query: 'ERR?', none: '^\s*\+?0\s*$'}` |
| "Error 42: voltage out of range" (a table of codes) | `errors: {codes: {42: voltage out of range}}` |
| "`VOLT <value>` sets the output voltage, 0 to 6.18 V; `VOLT?` returns it" | control `voltage: {kind: number, unit: V, min: 0, max: 6.18, set: 'VOLT {value}', get: 'VOLT?'}` |
| "The value is sent with 3 decimals" or the instrument rejects long numbers | `format: '%.3f'` |
| "`OUTP ON` or `OUTP OFF`; `OUTP?` returns 1 or 0" | `kind: bool, set: 'OUTP {value}', get: 'OUTP?', values: {'on': 'ON', 'off': 'OFF'}` (answers 1/0 are understood) |
| "`OUT 1` turns the output on, `OUT 0` off" | `kind: bool, set: 'OUT {value}'` (the default tokens are 1 and 0) |
| "`F1` DC volts, `F2` AC volts, `F3` ohms" | `kind: enum, set: '{value}', options: {DCV: {token: F1}, ACV: {token: F2}, OHM: {token: F3}}` |
| "`FUNC?` returns `"VOLT:DC"`" | enum option `{token: 'VOLT:DC', match: 'VOLT:DC'}`, or `response: '"VOLT:DC"'` |
| "`AZERO?` returns 1 (on) or 0 (off)" | options `'ON': {response: 1}`, `'OFF': {response: 0}` (numbers match numbers) |
| "NPLC 0.0005, 0.005, 0.1, 1, 10 or 100" | an enum with quoted option names `'0.0005'` ... `'100'` (a query answering ` 1.000000E+01` matches `'10'`) |
| "The setting can't be queried" | no `get`: the value shows as *assumed*. Mention it in `description` |
| "Bit 0 of `STS?` is CV, bit 1 is CC" and there is no output query | readout `status: {query: 'STS?', parse: int}`, control `output: {infer: {readout: status, any_bits: 3}}` |
| "`B` returns four status bytes: byte 2 bits 0-3 are the range" | readout `setup: {query: 'B', parse: text}`, controls with `readback: {readout: setup, byte: 2, cases: [...]}` |
| "The status register's bits mean OV, OT, RI, ..." | readout `status_bits: {parse: text, decode: {readout: status, bits: {8: OV, 16: OT}}}` |
| "`MEAS:VOLT?` returns the measured voltage" | readout `v_meas: {query: 'MEAS:VOLT?', parse: number, unit: V, poll: 2s}` |
| "`TRIG SGL` takes one reading and sends it" | readout `reading: {query: 'TRIG SGL'}` (and say in `description` that it leaves the meter in trigger hold) |
| "In talk-only mode the meter sends each reading" | readout `reading: {read: true}` |
| "Send a GET (group execute trigger), then read" | readout `{read: true, trigger: get}` |
| "An overload reads +9.90000E+37" | readout `overload: 9.9e+37` |
| "Responses look like `VOUT 5.000`" | `parse: {regex: 'VOUT\s+(\S+)', as: number}` |
| "`TRAC?` returns 201 comma-separated values" | `parse: list` |
| "`FORM REAL,32` makes `TRAC?` return a definite-length block" | `query: 'FORM:DATA REAL,32;:TRAC? ...;:FORM:DATA ASC'`, `block: float32`, `parse: list` |
| "Channel 1 and 2 have identical commands `SENS1:...`, `SENS2:...`" | `channels: {list: {CH1: {n: 1}, CH2: {n: 2}}}`, `per_channel: true`, `'SENS{channel.n}:...'` |
| "`INST:SEL P6V` selects the output for the following commands" | `channels: {select: 'INST:SEL {channel}', list: {P6V: {...}}}`, `per_channel: true` |
| "Each output has its own limits" | channel attributes `{vmax: 6.18}` and `max: '{channel.vmax}'` |
| "This command is overlapped; use `*OPC?` to wait" | top-level `complete: {query: '*OPC?'}` and `wait: true` on it |
| "`*RST` sets 0 V, output off" | action `reset: {send: ['*RST'], confirm: true, assumes: {voltage: 0, output: 'off'}}` |
| "`ACAL ALL` takes 15 minutes" | action with `confirm: true`; the timeout must cover it, or the action returns before the instrument finishes |
| "Selecting a function also changes the range" | a `get` on the range and `rereads: [range]` on the function |
| "This query is invalid in Smith chart format" | readout `unless: {format: [SMIT]}` |
| "Accuracy: +/-(0.0017% of reading + 6 counts)" | an `accuracy` readout ([format reference, section 12](device-type-format.md#12-uncertainty-from-the-specifications)) |
| "`END ALWAYS` makes the meter assert EOI with each reading" | `init: ['END ALWAYS']` |

### Making it pleasant to use

- **Labels:** give every item a `label` as on the front panel, a `unit`, and a `description`
  where something is surprising.
- **Menu:** use a `menu` to group items into cards. Items you leave out of the menu don't appear
  on the web page.
- **Polling:** poll only the readouts a user watches (`poll: 2s`). Leave the rest on demand.
- **Confirmation:** put `confirm: true` on actions that change outputs or lose settings.
- **Roles:** add `roles` (supply, meter or thermometer), so test scripts can use the instrument
  through the standard API ([api.md](api.md)).
- **Names:** use the usual names where they fit (`voltage`, `output`, `function`, `reading`).

### When the YAML can't express it

Try the YAML first: `format`, enum tokens, `parse: {regex}`, and the status cases of section 11
cover almost every instrument. Reach for a **helper module** only when the manual describes
something they can't:
- a value sent in an encoding no `format` gives (a bit mask as `#H00FF`, a value split over two
  fields);
- an answer no single pattern reads;
- status bytes with rules that must all hold before they are trusted (the HP 3455A's `B` answer:
  exactly one trigger bit low, exactly one of the auto-cal bits set), so a garbled answer is
  reported instead of being decoded into wrong settings.

A helper module is a few Python functions, each named on the control or readout it serves, with
examples taken from the manual or the bench. In the wizard: name the functions on steps 4 and 5,
then on step 7 (Helpers) press **Insert stubs**, fill them in, add `EXAMPLES` and press **Run
examples**. With files: put `acme.dmm100-1.0.0.helpers.py` beside the YAML; `gpibctl type
validate`, `test` and `push` pick it up. The slots, the module's contract and its limits are in
[device-type-format.md, section 20](device-type-format.md#20-helpers); `hp.3455a` 1.1.0 is the
worked example.

Helper code runs in the server's sandbox. A server without it (see
[pi-setup.md](pi-setup.md)) refuses types with helper code from clients.

## 4. Validate

**In the web editor:** press **Validate**. Problems are listed as `path: message`, e.g.
`controls.range.set: required`.

**From a file:**

```
python cli/gpibctl type validate acme.dmm100-1.0.0.yaml
```

Fix every message; [device-type-format.md, section 19](device-type-format.md#19-validator-messages)
explains the common ones. Validation can't catch misspelt keys inside an item (they are
ignored), so look at the controls and readouts tables on the type's page after saving.

## 5. Test in the simulator

The type test builds a simulated instrument from the type, then drives it through the server's
own code. In order:
- the identify probe;
- every control: set a test value and read it back;
- every readout;
- every action.

The report lists each check with the commands that were sent.
- **Web:** **Test in simulator** in the editor (the draft isn't saved) or on a saved type's
  page.
- **CLI:** `gpibctl type test FILE` (or a stored type: `gpibctl type test hp.3457a@1.3.1`).
  Add `-v` to list every check and its commands.

```
python cli/gpibctl type test acme.dmm100-1.0.0.yaml -v
ok   identify     *IDN?                        answer 'ACME,DMM-100,0,1.0' matches '^ACME,DMM-100,'
       > *IDN?
ok   set          function                     set 'OHM', read back 'OHM'
       > SYST:ERR?
       > FUNC RES
       > FUNC?
       > SYST:ERR?
ok   set          range                        set 500, read back 500
       > SYST:ERR?
       > RANGE 500
       > RANGE?
       > SYST:ERR?
ok   set          autorange                    set True, read back True
       > SYST:ERR?
       > RANGE:AUTO ON
       > RANGE:AUTO?
       > SYST:ERR?
ok   read         reading                      1.23456427
       > READ?
ok   action       reset                        sent
       > *RST
       > FUNC?
       > RANGE?
       > RANGE:AUTO?
acme.dmm100@1.0.0: 6 passed, 0 failed, 0 skipped (0.00 s)
```

**What a failure means:**

| Failure | Usual cause |
|---|---|
| `identify ... does NOT match` | `sim.identity` doesn't match `identify.match`. Fix whichever is wrong (use the real instrument's answer from step 2). |
| `set X, read back Y` | `parse` doesn't read the `get` answer back to the same value: an enum's `response`/`match`, a `format` that rounds, or a `get` that queries something else. |
| `the simulator didn't recognise 'CMD'` | The value in a set command can't be read back by its kind. The usual cause is a `format` that adds text (`'%.3fV'` sends `1.000V`, which isn't a number). Enum options that share a token, or bool `values` with the same token for on and off, show up as `set X, read back Y` instead. |
| `no number in response` / `unknown enum response` | `parse` doesn't fit the answer the simulator gives (numbers as `+1.23456780E+00`, bools as 1/0, enums as their token). |

**What a pass doesn't prove:** the simulator is built from your type, so it can't tell you
that a command is wrong for the real instrument. Compare the commands in the report with the
manual; step 8 tests the instrument itself.

**Skipped checks** are things the simulator can't do: settings read back from status bytes,
readouts unavailable in the current mode, types without an identify probe.

## 6. Save it on the server

**Web:** press **Save** in the editor, with a message saying what changed. **CLI:**

```
python cli/gpibctl type push acme.dmm100-1.0.0.yaml -m "First version, from the programming manual"
```

- **Availability:** the type is available at once to every client, with no restart or deploy.
- **Where it is kept:** in the server's data directory, with its history (`gpibctl type history
  acme.dmm100`, or the type page).
- **Versions are permanent:** a saved version never changes. To fix anything, raise `version:`
  (`1.0.1` for a fix, `1.1.0` for an addition) and save again.

## 7. Try it as a simulated instrument

The server has a simulated board, normally board 9 (`sim_board` in its configuration).
- **What it does:** an instrument created there gets a simulator built from its type, and
  behaves like a real one. It has a page, settings, readings, charts, locks and the menu.
- **What to check:** that the page reads well, the menu is right, limits are enforced, and
  polling and charts work.
- **Web:** **Simulate instrument** on the type's page creates `sim-<model>` and opens it.
- **CLI:**

```
python cli/gpibctl sim acme.dmm100           # creates sim-dmm100 on the simulated board
python cli/gpibctl state sim-dmm100 -r
python cli/gpibctl set sim-dmm100 function OHM range 1000
python cli/gpibctl menu sim-dmm100
python cli/gpibctl inst delete sim-dmm100    # when finished
```

Simulated readouts follow the `sim:` section of the type ([format reference, section
17](device-type-format.md#17-simulation)). Give them realistic values there so the page and
charts look like the real thing.

## 8. Add the real instrument and check it

Connect the instrument and set its GPIB address on its front panel. Then create an instance.
- **Web:** **Instruments > Add an instrument**: choose the type and version, the board (0) and the
  address. Leave **Check identity** on.
- **CLI:**

```
python cli/gpibctl inst create dmm100 acme.dmm100 22      # id, type, address
python cli/gpibctl check dmm100                           # read only
```

**Check** (web: the button on the instrument's page) is read only. It identifies the
instrument, reads back every setting that has a query, takes every readout once and reads the
error queue. It never sets anything or runs an action. A failed check tells you which query or
parse rule doesn't fit the real answers. Note that taking a reading can still change state on
some instruments (the 3457A's `TRIG SGL` stops free-running).

## 9. Try each setting on the instrument

With the lock taken (**Take control** on the page, or `gpibctl lock dmm100`), change one
setting at a time and confirm on the instrument's front panel that it did what the label says.

- **Source column:** the page shows each value's source. `read` comes from the instrument;
  `assumed` means it can't be queried.
- **Set it back:** change each setting back afterwards.
- **Outputs and ohms:** follow the safety rules above. Test output controls only with nothing
  connected and the owner's agreement.
- **Record what you find:** which queries answer, what they return, how long readings take,
  anything the manual gets wrong. This goes in the type's `notes` and the device notes.
- **Finish:** return the instrument to local and to free-run.

## 10. Fix, raise the version, repeat

Every fix is a new version (published versions never change).
1. Edit the type: **Edit as new version...** on its page, or edit your file. Then raise
   `version:` and add a line to `notes`.
2. Validate, test in the simulator, and save (steps 4 to 6).
3. Move the instance to the new version: the instrument's **Edit > Version**, or
   `gpibctl inst update dmm100 --type acme.dmm100@1.0.1`.
4. Check and try again (steps 8 and 9).

When every function has been tried on the instrument, set `verified: true` in a new version.

## 11. Make it a built-in type and deploy it

A type saved through the server lives on that server only. To ship it with the software (for
other servers, for the tests, and to keep it in the repository's history), add it to the
repository:

1. **The file:** `devices/types/<type>/<version>.yaml`, byte for byte the version you saved
   (download it with **Download YAML** or `gpibctl type yaml acme.dmm100@1.0.1 -o FILE`). A
   built-in file that differs from a saved version of the same number makes the server skip the
   saved one at start-up (`conflicts with the built-in`). If you change anything, raise the
   version.
2. **The device notes:** `docs/devices/<model>/README.md`. Write down:
   - the sources;
   - the commands, as tried on the instrument;
   - the bench results;
   - what isn't done yet.

   Put the manual in `docs/devices/<model>/manuals/` if its licence and size allow (note the
   download address). Add a row to the table in `docs/devices/README.md`. Use the
   [3457A notes](devices/hp-3457a/README.md) as a model.
3. **The tests** ([simulation-and-testing.md, unit tests](simulation-and-testing.md#unit-tests)):
   - add the version to the valid-types list in `tests/test_phase4.py` (`test_new_types_valid`);
   - add a test of its behaviour on the simulated bench;
   - if it should be on the default simulated bench, give it an address in `DEFAULT_SIM`
     (`server/gpibremote/config.py`).
4. **Run the tests:** `python -m unittest discover -s tests`. All must pass.
5. **Commit and push.** On every push, GitHub Actions runs the tests and builds the Pi installer.
6. **Deploy on the Pi.** From a checkout on the Pi:

   ```
   ssh pi@192.168.1.157 'cd ~/GPIB-Remote && git pull -q && sudo ~/GPIB-Remote/deploy/install.sh'
   ```

   Or with the installer that CI builds: `sudo sh gpibremote-<version>.run` (see the README's
   *Deploying to the Pi*). The service restarts; open web pages reload by themselves.
7. **Verify on the Pi:** check that the type shows as *built-in* on the Types page, that
   `gpibctl check <instance>` passes, and that the instance uses the version you meant.
8. **Save the data history:** types and instances added through the server are committed in
   the Pi's data repository. `python scripts/save_device_data.py` copies that history to the
   `device-data` branch on GitHub.

## Checklist

**Types:**
- [ ] Worksheet filled in from the manual; manual kept or its source noted.
- [ ] `type`, quoted `version`, `title`, `description`, `references`, `notes`; `verified: false`.
- [ ] `connection` timeout covers the slowest operation.
- [ ] `identify` probe and match, and `sim.identity` that matches it.
- [ ] `errors` query and `none` (and `check_after_set` if the queue is reliable).
- [ ] Every setting is a control with a `set`, a `get` where possible, limits and a label.
- [ ] Every measurement is a readout with the right `parse`, a unit and a sensible `poll`.
- [ ] Reset and other useful commands are actions; dangerous ones have `confirm`.
- [ ] `menu` groups everything a user needs; `roles` where it fits.
- [ ] Validates; the simulator test passes (or skips only what it can't simulate).

**The instrument:**
- [ ] Tried as a simulated instrument: the page and menu read well.
- [ ] Check passes on the real instrument; each setting tried one at a time.
- [ ] Instrument returned to local and free-run.

**Shipping it:**
- [ ] Device notes, unit tests, built-in file; tests pass; deployed; `verified: true` in a later
      version once everything was tried.
