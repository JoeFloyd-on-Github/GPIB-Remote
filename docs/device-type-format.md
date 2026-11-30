# Device type format (schema 1): reference

A **device type** is one YAML file that describes an instrument model:
- how to talk to it;
- its **controls** (settings);
- its **readouts** (measurements);
- its **actions** (commands with no value);
- how clients present it;
- how the simulator imitates it.

An **instance** is one physical instrument at a GPIB address that uses a type. One type can
serve many instances.

This page lists every key the server accepts, what it does, its default, and what the
validator checks. To learn the steps of adding an instrument (manual to type to tests to bench
to deployment), read [adding-a-device.md](adding-a-device.md) first. The simulator and the
tests are described in [simulation-and-testing.md](simulation-and-testing.md).

**Examples in the repository:**

| Type | What it shows |
|---|---|
| [`generic.scpi`](../devices/types/generic.scpi/1.0.0.yaml) | The smallest useful type: readouts and actions only |
| [`agilent.e3631a`](../devices/types/agilent.e3631a/1.1.0.yaml) | SCPI, channels selected with a command, roles, safe_off |
| [`hp.6632a`](../devices/types/hp.6632a/1.4.0.yaml) | Pre-SCPI supply: settings inferred from a status register, decoded status bits, error codes |
| [`hp.3455a`](../devices/types/hp.3455a/1.0.0.yaml) | Settings that can only be read back as status bytes (`readback`), `restore` |
| [`hp.3455a` 1.1.0](../devices/types/hp.3455a/1.1.0.yaml) | The same status bytes decoded by a helper module ([`1.1.0.helpers.py`](../devices/types/hp.3455a/1.1.0.helpers.py)), which checks every rule of the layout |
| [`hp.3456a`](../devices/types/hp.3456a/1.0.0.yaml) | Enum tokens that are codes (`S1F4`), registers |
| [`hp.3457a`](../devices/types/hp.3457a/1.3.1.yaml) | Numeric enum options, extra-digit `add`, `overload`, the `accuracy` uncertainty readout |
| [`hp.8714es`](../devices/types/hp.8714es/1.3.0.yaml) | Channels numbered in the commands, binary traces, `complete`/`wait`, `display` |
| [`generic.talk-meter`](../devices/types/generic.talk-meter/1.0.0.yaml) | Talk-only instrument: sends nothing, just reads |

## Contents

1. [Where type files live](#1-where-type-files-live)
2. [YAML rules that catch people out](#2-yaml-rules-that-catch-people-out)
3. [Top-level keys](#3-top-level-keys)
4. [Identity and versioning](#4-identity-and-versioning)
5. [Talking to the instrument](#5-talking-to-the-instrument): `connection`, `identify`, `errors`, `complete`, `init`, `safe_off`
6. [Command templates](#6-command-templates)
7. [Channels](#7-channels)
8. [Controls](#8-controls)
9. [Parsing responses](#9-parsing-responses)
10. [Readouts](#10-readouts)
11. [Settings decoded from status readouts](#11-settings-decoded-from-status-readouts): `infer`, `readback`, `decode`
12. [Uncertainty from the specifications](#12-uncertainty-from-the-specifications): `accuracy`
13. [Actions](#13-actions)
14. [Restoring settings](#14-restoring-settings)
15. [Presentation](#15-presentation): `menu`, `display`, labels
16. [Roles (for test scripts)](#16-roles-for-test-scripts)
17. [Simulation](#17-simulation): `sim`
18. [What happens on the bus](#18-what-happens-on-the-bus)
19. [Validator messages](#19-validator-messages)
20. [Helpers](#20-helpers): Python for what the YAML can't express

---

## 1. Where type files live

- **Built-in types:** `devices/types/<type>/<version>.yaml` in this repository. They ship with
  the server and change only by deploying.
  - The folder name must equal `type:`, and the file name must equal `version:` plus `.yaml`.
    Otherwise the server skips the file and logs `file must be <type>/<version>.yaml`.
- **Types added at run time:** stored through `types.put` (the web client's **Types > New
  type**, or `gpibctl type push FILE`).
  - The server keeps them in its data directory under the same layout (`<data_dir>/types/...`).
  - Each one is a commit on the data repository's `device-data` branch.
- **Loading:** at start-up the server loads the built-ins first, then the data directory. A
  data-directory file with the same type and version as a built-in must be byte-for-byte
  identical. Otherwise it is skipped with `conflicts with the built-in <ref>`.
- **Published versions never change.** `types.put` refuses different content under an existing
  version (`conflict`). To change a type, raise its version (section 4).

## 2. YAML rules that catch people out

The server reads the file with PyYAML (YAML 1.1). These are the mistakes that have happened in
this project, or that are easy to make:

| Write | Not | Why |
|---|---|---|
| `version: '1.0.0'` | `version: 1.0` | The version must be a string with three numbers. |
| `'on'`, `'off'`, `'yes'`, `'no'` as keys or values | `on: ON` | YAML 1.1 reads unquoted on/off/yes/no as true/false. |
| `overload: 1.0e+38` | `1.0e38` | Without a sign in the exponent YAML reads it as text. |
| `'10'`, `'0.1'` as enum option names | `10:` | Option names are text; a bare number key becomes a number. Quote them, so the names stay as written (`'0.0005'`, not `0.0005`, which prints as `5e-04`). |
| `{label: 'Pass/fail (limits L, U)', token: '1'}` | `{label: Pass/fail (limits L, U), token: '1'}` | In a flow mapping `{...}` a comma ends the value, so the unquoted label is cut at the comma and the rest becomes a stray key. `hp.3456a` 1.0.0 has two labels cut like this. Quote any value with `,`, `:` or `#` in it, or use block style. |
| `query: 'MEAS:VOLT?'` | `query: MEAS:VOLT?` | Plain scalars usually survive a `:` with no space after it, but quoting every command is safer. |
| `match: '^\+?0,'` (single quotes) | `"^\+?0,"` | In double quotes `\+` is an escape error. Use single quotes for regular expressions; double quotes only for control characters such as `"\n"`. |
| `set: 'FORM {{ASCII}}'` | `'FORM {ASCII}'` | Commands are Python format strings: a literal brace is doubled (section 6). |
| `x: 'a # b'` | `x: a # b` | ` #` starts a comment. |

**Unknown keys inside an item are ignored.** The validator rejects unknown keys at the top
level, in `accuracy`, `display`, `roles`, `add`, `decode` and the decoding cases. It does not
check the keys of a control, readout, action, enum option or `sim` entry. A misspelt key there
(`per_chanel: true`, `pol: 2s`) is silently ignored. Check the item in `gpibctl type show` or
on the web page after saving.

## 3. Top-level keys

The validator accepts only these keys. Anything else is `unknown top-level key`.

| Key | Required | Type | Section |
|---|---|---|---|
| `schema` | yes | `1` | 4 |
| `type` | yes | string | 4 |
| `version` | yes | quoted string `'X.Y.Z'` | 4 |
| `title` | no (default: the type name) | string | 4 |
| `manufacturer`, `model`, `description` | no | string | 4 |
| `references`, `notes` | no | string or list of strings | 4 |
| `verified` | no (default false) | bool | 4 |
| `connection` | no | mapping | 5 |
| `identify` | no | mapping | 5 |
| `errors` | no | mapping | 5 |
| `complete` | no | mapping | 5 |
| `init` | no | list of commands | 5 |
| `safe_off` | no | list of commands | 5 |
| `channels` | no | mapping | 7 |
| `controls` | no | mapping name to control | 8 |
| `readouts` | no | mapping name to readout | 10 |
| `actions` | no | mapping name to action | 13 |
| `restore` | no (default false) | bool | 14 |
| `menu` | no | list | 15 |
| `panel` | no | anything (reserved for a future web front panel; not checked or used) | 15 |
| `display` | no | mapping | 15 |
| `roles` | no | mapping | 16 |
| `sim` | no | mapping | 17 |
| `helpers` | no | `{api: 1, params: {...}}`: the type has a helper module | 20 |

A minimal valid file is just `schema`, `type` and `version`. A useful one has at least an
`identify` probe and one readout.

**Names:** controls, readouts and actions share one namespace.
- **Rules:** a name is used once across all three, and matches `^[A-Za-z][A-Za-z0-9_]*$`
  (letters, digits and `_`, starting with a letter).
- **Style:** use lowercase `snake_case`.
- **Usual names:** use them where they fit (`voltage`, `current`, `output`, `v_meas`, `i_meas`,
  `function`, `range`, `autorange`, `nplc`, `reading`). The test-script API finds those
  without roles (section 16).

## 4. Identity and versioning

```yaml
schema: 1
type: hp.3457a
version: '1.3.1'
title: HP 3457A 7.5-Digit Multimeter
manufacturer: Hewlett-Packard
model: 3457A
verified: false
description: >
  One paragraph for users: what the instrument is and anything surprising about the type
  (which settings can't be read back, what a reading does to the instrument).
references:
  - HP 3457A Operating Manual, part 03457-90003, May 1986 (docs/devices/hp-3457a/manuals)
notes: >
  Change notes, newest first: what each version added or fixed.
```

| Key | Meaning |
|---|---|
| `schema` | Always `1`. |
| `type` | Lowercase dotted name `vendor.model`, matching `^[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$`, e.g. `hp.3457a`, `agilent.e3631a`, `generic.scpi`. |
| `version` | Quoted semantic version `'MAJOR.MINOR.PATCH'`. |
| `title` | Shown in lists and page heads. |
| `manufacturer`, `model` | Shown to clients. |
| `description` | Shown at the top of the instrument page (web) and by `gpibctl type show`. |
| `references` | The manuals used: title, part number, date, and where the copy is kept. |
| `notes` | For maintainers: the change history between versions, quirks found on the bench. |
| `verified` | `true` once the type has been exercised on a real instrument. The web page shows an "unverified type" badge while it is false. |

Instances name an exact version (`hp.3457a@1.3.1`). An instance uses a new version only when
someone moves it there:
- web: the instance's **Edit**, then **Version**;
- CLI: `gpibctl inst update ID --type hp.3457a@1.3.1`;
- API: `dev.update(type=...)`.

**Which part of the version to raise:**
- **Patch** (`1.3.0` to `1.3.1`): fixes and tuning that don't add or remove keys, e.g. a longer
  timeout or a corrected regex.
- **Minor** (`1.2.0` to `1.3.0`): additions, e.g. a new readout, a `get` on a control that had
  none, or `roles`. Instances on the old version keep working.
- **Major** (`1.x` to `2.0.0`): incompatible changes, e.g. renaming or removing a control,
  changing an enum's option names, or changing channel names. Saved instance limits, poll
  overrides and remembered settings refer to the old names.

## 5. Talking to the instrument

### `connection`

```yaml
connection:
  eos: "\n"               # byte that ends a response; null = end on EOI only
  write_termination: "\n" # appended to every command sent
  timeout: 3s             # per bus operation
  delay: 0                # pause between the commands of one operation
```

| Key | Default | Meaning |
|---|---|---|
| `eos` | `"\n"` | End-of-string byte: a read stops when it arrives (or on EOI). A string of 1 or 2 characters, or `null` for EOI only. Only the **last** character is used, so `"\r\n"` ends reads on `\n`. Use `null` for instruments that never send a terminator but do assert EOI. |
| `write_termination` | `"\n"` | Added to the end of every command written. Use `"\r\n"` for instruments that want CR LF, and `""` or `null` for none. |
| `timeout` | `3s` | Longest wait for one bus operation (all the steps of one get, set or action, see section 18). Write `3s`, `500ms`, `1min` or a number of seconds. Make it longer than the slowest reading: the 3457A needs `30s` at NPLC 100. |
| `delay` | `0` | Pause between the commands of one operation, for instruments that lose commands sent back to back. Same units as `timeout`. |

### `identify`

```yaml
identify:
  probe: '*IDN?'                     # a safe query that identifies the model
  match: '^HEWLETT-PACKARD,E3631A,'  # regular expression the answer must match
```

| Key | Default | Meaning |
|---|---|---|
| `probe` | none | Sent by `instances.identify`, and on `instances.create` unless `verify` is false. `null` or absent: the instrument can't be identified (talk-only meters). |
| `match` | none | Regular expression (Python `re.search`) the probe's answer must match. The validator checks that it compiles. |

Pre-SCPI instruments may misread `*IDN?` and show an error or change mode. Give them a probe
from their own manual (`ID?` on the 3457A) or `probe: null`.

### `errors`

```yaml
errors:
  query: 'SYST:ERR?'     # reads one error from the instrument's error queue
  none: '^\+?0,'         # regular expression for "no error"
  check_after_set: true  # check the queue around every set; an error fails the set
  codes: {42: voltage out of range}   # optional: meanings added to error reports
```

| Key | Default | Meaning |
|---|---|---|
| `query` | none | The error query. The simulator answers it too. |
| `none` | none | Regular expression matching the "no error" answer, e.g. `'^\+?0,'` for SCPI's `+0,"No error"`, `'^\s*\+?0\s*$'` for a plain `0`. |
| `check_after_set` | false | Needs a `query`. Before every set the server reads the queue until `none` matches (at most 32 entries) and discards what it finds, so old errors aren't blamed on this set. After the set it reads the queue again. If that answer doesn't match `none`, the set fails with `device_error` and the instrument's message. Use it when the instrument has a real error queue; leave it off when the error query is slow or clears other status. |
| `codes` | none | `{number: meaning}`. The first integer in an error answer is looked up and its meaning added in brackets. Keys must be integers and values strings. |

### `complete`

```yaml
complete:
  query: '*OPC?'   # answers once every command before it has finished
  timeout: 30s     # longest wait for that answer (default 30 s)
```

Only needed with `wait: true` on a control or action. `wait: true` sends the `complete` query
after the command, in the same bus operation, and waits for its answer before reading the
setting back.
- **When to use it:** for *overlapped* commands, which the instrument keeps working on after
  taking the next command (the 8714ES's frequency, points, IF bandwidth and single sweep).
- **Timeout:** a bus operation that includes the wait gets `max(connection.timeout,
  complete.timeout)`. The bus is busy while it waits, so keep the timeout to what the slowest
  command needs.
- **Validation:** `wait` without a top-level `complete` is an error.

### `init`

```yaml
init: ['END ALWAYS']
```

Commands sent once before the first command to the instrument after the server starts. They are
sent again after the instrument has been offline (switched off) and comes back. Use them for
settings the type depends on but doesn't offer as a control: response format, EOI on every
reading, headers off. The simulator accepts them silently.

### `safe_off`

```yaml
safe_off: ['OUTP OFF']
```

Commands that make the instrument safe (outputs off).
- **When they are sent:** when an instance's `safe_state.on_client_disconnect` or
  `safe_state.on_server_stop` is `outputs_off`. An instance can only choose `outputs_off` when its
  type has `safe_off`.
- **What the server records:** after sending, any bool control whose set command with the value
  off is exactly one of these commands is marked off (`assumed`).
- **What to write:** the same text the control would send. If the output control is
  `set: 'OUTP {value}'` with `values: {'on': 'ON', 'off': 'OFF'}`, write `OUTP OFF`.

## 6. Command templates

`set`, `get`, `query`, `send`, `add.query` and `channels.select` are templates (Python
`str.format`):

| Placeholder | Allowed in | Becomes |
|---|---|---|
| `{value}` | a control's `set` only | The value, formatted for the instrument (section 8). |
| `{channel}` | per-channel items, `channels.select` | The channel's name (`P6V`). |
| `{channel.attr}` | per-channel items | An attribute of the channel's entry (`{channel.n}` gives `1`). Every channel must have that attribute. |

- **Other braces:** anything else in braces is `unknown placeholder`. Write literal braces as
  `{{` and `}}`.
- **No format specifications:** `{value:.3f}` isn't supported, because the value has already
  been formatted as text by then. Use the control's `format:` (section 8) instead.
- **Several commands in one message:** join them with `;` wherever the instrument accepts it
  (`'FORM:DATA REAL,32;:TRAC? CH1FDATA;:FORM:DATA ASC'`). The simulator treats a compound
  query that matches a readout exactly as that readout's query; otherwise it splits on `;`.

## 7. Channels

For instruments with several identical outputs or measurement channels.

```yaml
channels:
  select: 'INST:SEL {channel}'   # makes a channel current, for commands that don't name it
  list:
    P6V:  {label: '+6V', vmin: 0, vmax: 6.18, imax: 5.15}
    P25V: {label: '+25V', vmin: 0, vmax: 25.75, imax: 1.03}
    N25V: {label: '-25V', vmin: -25.75, vmax: 0, imax: 1.03}
```

| Key | Meaning |
|---|---|
| `list` | Mapping of channel name to attributes. The name is an identifier (`^[A-Za-z][A-Za-z0-9_]*$`): use `CH1`, not `1`. The attributes are free. `label` is shown to users, and any others can be used as bounds (`'{channel.vmax}'`) and in commands (`{channel.n}`). |
| `select` | Command that makes `{channel}` current. Required as soon as any per-channel command doesn't contain `{channel` (the validator says which). |

An item (control, readout or action) with `per_channel: true` exists once per channel.
- **Keys:** its key is `<channel>.<name>`, e.g. `P6V.voltage`. Items without `per_channel` are
  global, and their key is just the name.
- **Validation:** a per-channel item in a type without channels is an error.
- **Selecting:** before a per-channel command that doesn't name its channel, the server sends
  `select` in the same bus operation. If the command names the channel, no select is sent:

```yaml
channels:
  list:
    CH1: {label: 'Channel 1', n: 1}
    CH2: {label: 'Channel 2', n: 2}
controls:
  start: {kind: number, per_channel: true, set: 'SENS{channel.n}:FREQ:STAR {value}',
          get: 'SENS{channel.n}:FREQ:STAR?', unit: Hz}
```

## 8. Controls

A control is a setting a client can change: it has a value, a command that sets it, and
optionally a query that reads it back.

```yaml
controls:
  voltage:
    kind: number          # number | bool | enum | text   (required)
    per_channel: true
    label: Voltage
    unit: V
    description: Output voltage setting.
    resolution: 0.001     # step for the web client's arrow keys, and decimals shown
    min: '{channel.vmin}' # number, or '{channel.attr}' on a per-channel control
    max: '{channel.vmax}'
    format: '%.3f'        # printf format for {value} (number kind)
    set: 'VOLT {value}'   # required
    get: 'VOLT?'          # optional: read back after every set and on refresh
    parse: number         # how to read the get answer (default from kind)
```

| Key | Default | Meaning |
|---|---|---|
| `kind` | (required) | `number`, `bool`, `enum` or `text`. |
| `set` | (required) | Template with `{value}`. Every control needs one; a value that can only be read is a readout. |
| `get` | none | Query that reads the setting. Without it the value is the last one set, reported as `assumed`, unless `infer` or `readback` is given (section 11). |
| `parse` | from kind: `number`, `bool`, `enum`; **`number` for `text`** | How to read the `get` answer (section 9). A `text` control with a `get` needs `parse: text`. |
| `per_channel` | false | One control per channel (section 7). |
| `label`, `unit`, `description` | name, none, none | Shown to users. `description` is the tooltip on the web page. |
| `resolution` | 1 | Number kind: the step for the web client's up/down keys, and how many decimals it shows. |
| `min`, `max` | none | Number kind: the accepted range. A number, or `'{channel.attr}'` on a per-channel control. Values outside it are refused (`rejected`) before anything is sent. An instance can narrow it further (`overrides.limits`). |
| `format` | shortest exact form | Number kind: printf format for `{value}`, e.g. `'%.3f'`, `'%E'`, `'%d'`. By default whole numbers print without a decimal point (`5`), others with up to 10 significant digits (`0.0005`). |
| `values` | `{'on': '1', 'off': '0'}` | Bool kind: the text sent for on and off. Quote the keys. |
| `options` | (required for enum) | Enum kind: see below. |
| `wait` | false | Wait for the `complete` query after setting (section 5). |
| `rereads` | none | List of other controls or readouts (same channel) to read again after this set, because the instrument changes them along with this one. The 8714ES brings back the display format last used for a measurement when the measurement changes. |
| `restore` | true | With top-level `restore: true`: `false` keeps this control out of the remembered settings (section 14). |
| `infer`, `readback` | none | The setting is decoded from a status readout (section 11). Not with `get`. |
| `encode` | none | `{helper, inverse, pattern?, needs?}`: a helper function makes the text sent for `{value}`, for encodings a `format` can't give (section 20). Not with `format` or `values`. |

**How each kind takes values from clients and sends them:**

| Kind | A client may send | The server sends `{value}` as | The `get` answer is read by default as |
|---|---|---|---|
| `number` | a number or numeric text | `format`, or shortest form | the first number in the answer |
| `bool` | true/false, `on`/`off`, `1`/`0`, `yes`/`no` (any case) | `values.on` / `values.off` | `1/ON/TRUE/YES` or any non-zero number is on; `0/OFF/FALSE/NO` or zero is off |
| `enum` | an option name (any case), or a number equal to a numeric option name (`10.0` for `'10'`) | the option's `token` | see `options` below |
| `text` | anything | as is | `number` unless `parse: text` |

### Enum options

```yaml
  function:
    kind: enum
    set: '{value}'
    get: 'FUNC?'
    options:
      DCV:    {label: DC volts}                                    # sends DCV, expects DCV
      OHM_OC: {label: '2-wire kilohms, offset compensated', token: 'S1F4'}
      'ON':   {label: 'On', response: 1}                           # sends ON, the answer is 1
      CURR:   {label: Current, match: '^"?CURR'}                   # any answer starting CURR or "CURR
```

The option's name (the key) is what clients see and send. Each option may have:

| Key | Default | Meaning |
|---|---|---|
| `label` | the name | Shown to users. |
| `token` | the name | The text sent for `{value}`. |
| `response` | the token | The answer that means this option (compared without case). |
| `match` | none | A regular expression; an answer it finds means this option. Tried before `response`. |
| `only` / `unless` | none | `{control_or_readout: [values]}`: hides the option in the web UI and refuses `dev.set` unless the condition holds (e.g. `only: {opt_2f: [true]}` for hardware options parsed from `*OPT?`). |

A `get` answer is matched in this order, first hit wins:
1. each option's `match`, then its `response` (or token, or name);
2. each option's own name or token;
3. if the answer is a number: an option whose `response` (or token, or name) is the same
   number. So ` 1.0000000E+00` matches `response: 1`, and ` 500.00000E-06` matches the option
   `'0.0005'`.

No match is a `bad_response` error that quotes the answer. Clients show the options in the
order of the file.

## 9. Parsing responses

`parse` says how an instrument's answer becomes a value, after leading and trailing spaces and
the terminator are stripped. It applies to a control's `get` and to a readout's `query`.

| `parse` | Result | Rule |
|---|---|---|
| `number` | float | The first number anywhere in the text: `+1.23456E+00`, `VOUT 5.000`, `-.5`. No number is an error. |
| `int` | int | As `number`, then truncated: `+5.000E+00` gives 5. Use it for status registers. |
| `bool` | true/false | As for bool controls above. |
| `text` | string | The answer as is. Status bytes, identities, error messages. |
| `enum` | option name | As for enum controls above; the item needs `options`. |
| `list` | list of floats | Comma-separated numbers, e.g. a trace. With `block` (section 10), binary. |
| `{regex: '...', as: number}` | as `as` | Applies the regular expression first, then parses group 1 (or the whole match if it has no group) with `as` (default `number`, any of the above). |
| `{helper: fn, needs: [...]}` | what `fn` returns | A helper function turns the answer text into the value (section 20). Not for binary blocks. |

```yaml
parse: {regex: 'VOUT\s+(\S+)', as: number}   # "VOUT 5.000 V" gives 5.0
```

Readouts with no `parse` use `number`.

## 10. Readouts

A readout is a value the instrument reports: a measurement, a status register, an identity.
Clients can't set it.

```yaml
readouts:
  v_meas:
    per_channel: true
    label: Measured voltage
    unit: V
    query: 'MEAS:VOLT? {channel}'
    parse: number
    poll: 3s
```

Every readout has exactly one source:

| Source | Key | Meaning |
|---|---|---|
| Query | `query: 'MEAS:VOLT?'` | Send the query, read the answer. |
| Talk only | `read: true` | Send nothing: address the instrument to talk and read what it sends (free-running meters, `generic.talk-meter`). |
| Decoded | `decode: {...}` | Computed from another readout's value: status bits (section 11). |
| Uncertainty | `accuracy: {...}` | Computed from another readout and the settings (section 12). |

| Key | Default | Meaning |
|---|---|---|
| `label`, `unit`, `description` | | Shown to users. Numeric readouts can be charted in the web client, one chart per `unit`. |
| `parse` | `number` | Section 9. |
| `per_channel` | false | Section 7. |
| `poll` | none (on demand) | Read at this interval while someone is subscribed to the instance (`3s`, `500ms`). See below. |
| `trigger` | none | `get`: send a GPIB Group Execute Trigger before reading (talk-only) or before the query. |
| `clear_srq` | false | Follow the query with a serial poll, for an instrument that raises SRQ when it answers (the 3455A's `B`). |
| `ready_bit` | none | An integer status-byte bitmask (`1`..`255`) checked by serial poll before reading (`query` or `read: true`). When `(status_byte & ready_bit) == 0`, the server skips the read and returns the last cached value (or `null` with source `not_ready`), keeping the instrument online without stalling the bus (e.g. `ready_bit: 1` for the HP 5334A's Data Ready bit). |
| `unless` | none | `{control: [values]}`: while that control (same channel) has one of those values, the readout isn't polled, and a get is refused with "isn't available while ...". For queries the instrument refuses in some modes (the 8714ES marker value in Smith format). |
| `only` | none | The opposite: read only while the control has one of the values. |
| `block` | none | Read the answer as an IEEE 488.2 definite-length binary block (`#<n><length><bytes>`): `float32`, `float64` (big-endian), `float32_swapped`, `float64_swapped` (little-endian). Needs `query` and `parse: list`. Much faster than ASCII for long traces. |
| `overload` | none | A positive number: readings at or beyond 99% of it (either sign) are an overload, and the readout's value is the text `OVLD`. Charts skip it, and the API's `get_float` gives infinity. Use the instrument's overload value: `1.0e+38` on the 3457A, `9.9e+37` on many SCPI meters. |
| `add` | none | A second query sent after the first in the same bus operation, whose number is added to the reading (rounded to 10 significant digits). See below. |
| `fields` | none | `{helper: fn, needs: [...]}`: a helper decodes each reading into named fields, which controls read back and readouts decode with `field:` (sections 11 and 20). Only on a readout with `query` or `read`. |

**Polling:**
- **Instance settings:** an instance can change a readout's interval (`overrides.poll`, at
  least 0.2 s, or `off`) and choose `poll_mode`: `subscribed` (the default), `always` or `off`.
- **Cost:** poll only what a user wants to watch. Every poll uses the bus, and some instruments
  change state when read (the 3457A's `TRIG SGL` leaves it in trigger-hold).

**`unless` and `only`:** a control whose value isn't known yet doesn't rule anything out. Enum
values must be options of that control. Only a per-channel readout can name a per-channel
control.

### Binary traces

```yaml
  trace:
    per_channel: true
    query: 'FORM:DATA REAL,32;:FORM:BORD NORM;:TRAC? CH{channel.n}FDATA;:FORM:DATA ASC'
    block: float32
    parse: list
```

The server reads until the whole block and its terminator have arrived. A read can end early
wherever the data holds the EOS byte, and the server carries on reading. Setting the data format
and setting it back in the same message keeps every other query in ASCII. Supported `block`
formats: `float32`, `float64`, `float32_swapped`, `float64_swapped`, `int8`, `uint8`, `int16`,
`uint16`, `int16_swapped`, `uint16_swapped`.

### `add`: an extra digit from a second query

```yaml
  reading:
    query: 'TRIG SGL'
    overload: 1.0e+38
    add:
      query: 'RMATH HIRES'              # the 3457A keeps the 7.5th digit in its HIRES register
      only: {nplc: ['10', '100']}       # only / unless as above; an unknown setting allows it
      unless: {function: [FREQ, PER]}
```

`add` needs a `query` with `parse: number` (the default) and no `block`. Its own keys are only
`query`, `only` and `unless`.

## 11. Settings decoded from status readouts

Older instruments often can't answer "what is setting X?". They report a status register or a
few status bytes instead. Three keys turn those into values:
- `infer` and `readback` on a **control**, so the setting shows a real value;
- `decode` on a **readout**, for status that isn't a setting.

### Cases

All three use the same **cases**: a list tested in order, where the first case that matches
gives the value.

```yaml
cases:
  - {clear: 16, value: AUTO}            # all these bits 0
  - {byte: 3, equals: 62, value: '1'}   # byte 3 of a text readout equals 62 ('>')
  - {set: 64, value: 'on'}              # all these bits 1
  - {any: 6, value: 'on'}               # at least one of these bits 1
default: 'off'                          # optional: no case matched
```

| Key in a case | Meaning |
|---|---|
| `value` | The result when the case matches (required). For a control, an option of the enum or `on`/`off`. |
| `equals` | The tested value equals this number. |
| `set` | All these bits are 1 (a bit mask: 1, 2, 4, 8 ... added together). |
| `clear` | All these bits are 0. |
| `any` | At least one of these bits is 1. |
| `byte` | Test byte N (counted from 1) of a **text** readout, as its character code. Without it, the case tests the readout's **integer** value. May also be given once for all cases, next to `cases`. |

- **Required keys:** a case needs `value` and at least one of `equals`, `set`, `clear`, `any`.
  Numbers are non-negative integers.
- **The source readout:** it must have `parse: text` when the cases use `byte`, otherwise
  `parse: int`.
- **No match:** without a `default`, the value stays unknown.

### `infer` (bool controls without `get`)

```yaml
  output:
    kind: bool
    set: 'OUT {value}'
    infer: {readout: status, any_bits: 515}   # on while any of these bits is set
```

The control is judged from a status readout that the instrument can report.
- **Forms:** `infer` takes either `{readout, any_bits}` (on while any of those bits is set, off
  otherwise; the readout has `parse: int`), or the cases form above.
- **Reading:** a get of the control reads the readout, and every reading of it (polled ones
  too) updates the control.
- **Source:** the control's source is shown as `inferred`. After a set it is `assumed` until the
  next reading.
- **Example:** the HP 6632A's output. `STS?` has CV, +CC or -CC set only while the output is on.

### `readback` (bool and enum controls without `get`)

```yaml
  range:
    kind: enum
    set: 'R{value}'
    options: {AUTO: {token: A}, '1': {}, '10': {}}
    readback:
      readout: setup      # parse: text (status bytes) or int
      byte: 2
      cases:
        - {clear: 16, value: AUTO}
        - {equals: 49, value: '1'}
      default: '10'
```

The setting is encoded in a status readout, and decoding it gives the real setting, with source
`read`.
- **Reading:** a get reads the readout. A set is followed by reading it again, so the reply
  shows what the instrument actually took.
- **Keys:** only `readout`, `byte`, `cases` and `default`.
- **Example:** the HP 3455A decodes its whole setup from the four bytes its `B` command sends.

**The `field` form:** when the layout needs more than cases (rules to check, values spread over
several bytes), a helper decodes the readout into named fields (`readouts.X.fields`, section 20),
and the control names one:

```yaml
    readback: {readout: setup, field: range}      # also infer: {readout, field} and decode: {readout, field}
```

A reading the helper refuses leaves every setting read back from it unchanged, and the instrument
page says why; a garbled answer is never decoded into wrong settings.

Both `infer` and `readback`:
- need the source readout to exist and to have the same `per_channel` as the control;
- can't be used together, or with `get`.

### `decode` (readouts)

```yaml
  mode:
    parse: text           # text or bool
    decode:
      readout: status     # the source: parse: int (or text, with byte)
      cases:
        - {set: 8, value: 'OV tripped'}
        - {set: 1, value: CV}
      default: 'Off'
  cv: {parse: bool, decode: {readout: status, cases: [{set: 1, value: 'on'}], default: 'off'}}
  status_bits:
    parse: text
    decode: {readout: status, bits: {1: CV, 2: +CC, 1024: FAST}, none: none}
```

The readout is computed from another readout every time that one is read (polled reads too). A
get of it reads the source.
- **Cases form:** with `parse: text` the values must be strings; with `parse: bool` they are
  on/off.
- **`bits` form:** gives the names of the set bits joined with `, ` (`"CV, FAST"`), or `none`
  (default `"none"`) when no bit is set. It needs `parse: text`, a source with `parse: int`, and
  bit weights that are positive integers.

A decoded readout has no `query`, `read` or `poll` of its own. Its source must not itself be
decoded, and must have the same `per_channel`.

## 12. Uncertainty from the specifications

A readout with `accuracy` is the uncertainty (+/-) of another readout's reading, worked out from
the instrument's accuracy tables each time that reading is taken: % of reading plus counts.

```yaml
  uncertainty:
    label: Uncertainty (+/-, 90 day)
    parse: number
    accuracy:
      readout: reading      # the reading it belongs to (required)
      table: function       # control whose value picks the table (required)
      column: nplc          # control whose value picks the counts column (tables with columns)
      range: range          # optional: the fixed-range control
      autorange: autorange  # optional: the autorange control
      band: ac_band         # optional: control whose value picks a row's band (AC frequency)
      overrange: 1.01       # a range holds readings up to this times its value (default 1)
      tables:
        DCV:
          columns: {100: 3000000, 10: 3000000, 1: 3000000, 0.1: 300000}   # value: counts in one range
          rows:
            - {range: 3, pct: 0.0017, counts: [6, 7, 7, 4]}               # one count per column
        ACV:
          overrange: 1.0834
          columns: {1: 3000000, 0.1: 300000, 0.005: 30000, 0.0005: 3000}
          rows:
            - {range: [0.03, 0.3, 3, 30], band: [20, 45], pct: 0.56, counts: [1120, 116, 16, 6]}
        FREQ:
          band_by: reading                # the band is the reading itself
          rows:
            - {band: [10, 400], pct: 0.05}
```

**Result:** `|reading| x pct / 100 + counts x range / column number`. The readout is blank
(null) when:
- a setting it needs isn't known;
- the reading is an overload;
- the tables have no figure for the present settings.

| Key | Meaning |
|---|---|
| `readout` | The source readout. It must not itself be computed, and must have the same `per_channel`. |
| `table` | Control (usually the function) whose value names a table under `tables`. Table names are compared without case and must be options of that control. |
| `column` | Control (usually the integration time) that picks a column: the largest column key at or below its value (NPLC 10 uses an AC table's NPLC 1 column). Required when any table has `columns`. |
| `range` | Control holding a fixed range, used only when it was **set through the server** after both the `table` control and autorange-on. A range only read back (the one autorange chose) doesn't count. Otherwise the range is the smallest that holds the reading. Either way, the smallest listed range at or above the value. |
| `autorange` | Bool control. Turning it on undoes a fixed range. |
| `band` | Control whose value picks a row by its `band` (the expected AC frequency). |
| `overrange` | A range holds readings up to this multiple of itself (number >= 1; default 1). A table can have its own. |
| `tables.<name>.columns` | `{control value: counts in one range}`. The count size is `range / number`: a 6.5-digit count on the 3 V range is 3 / 3,000,000 = 1 uV. |
| `tables.<name>.rows` | `range` (a number or a list), `pct` (% of reading, required), `counts` (one per column; `null` where the manual gives no figure), `band` (`[low, high]`). Rows need `range` when the table has columns. |
| `tables.<name>.band_by` | `reading`: the band is the reading itself (frequency, period). |
| `note` | Free text, in `accuracy` or in a table. |

**Band rule:** the row whose `[low, high]` holds the band value is used.
- **Gaps:** between bands, the next band up is used.
- **Overlaps:** the band that starts highest wins (the 3457A's fast-filter row from 400 Hz).
- **Below the lowest band:** there is no figure.

## 13. Actions

An action is a command with no value: reset, self-calibration, trigger, clear.

```yaml
actions:
  reset:
    label: Reset (*RST)
    description: Returns every setting to its power-on value.
    send: ['*RST']        # required: one or more commands
    confirm: true         # clients ask before running it
    wait: false           # wait for the complete query afterwards
    refresh: true         # read every readable setting afterwards
    resets: true          # power-on settings: forget remembered settings
    assumes: {voltage: 0, output: 'off'}   # settings known afterwards
```

| Key | Default | Meaning |
|---|---|---|
| `send` | (required) | Non-empty list of command templates, sent in order in one bus operation. `{channel}` on per-channel actions. |
| `label`, `description` | | Shown on the button and in the confirmation. |
| `per_channel` | false | The action takes a channel (`dev.action` with `channel`). `select` is sent first unless a command names the channel. |
| `confirm` | false | Clients ask "are you sure?" and show a red button. Use it for anything that changes outputs, loses settings or takes a long time. |
| `wait` | false | Send the `complete` query afterwards and wait (a single sweep). |
| `refresh` | false | Forget the `assumed` values, then read back every control that has a `get`, `infer` or `readback`. |
| `resets` | false | The action returns the instrument to its power-on settings, so the remembered settings (section 14) are cleared. |
| `assumes` | none | `{control: value}`: values known after the action (power-on defaults from the manual), shown as `assumed`. Each value must be valid for its control. A per-channel control gets the value on every channel (or on the action's channel). |

## 14. Restoring settings

```yaml
restore: true             # top level; default false
```

With `restore: true` the server remembers the last value set through it for each control, in
`<data_dir>/state/<instance>.json`. Every 5 s it checks with a serial poll that the instrument
is there; a serial poll doesn't put it in remote. When the instrument comes back after being off
or absent, the server reapplies the remembered settings in the type's control order, then sends
a `restored` event.

- **When to use it:** for instruments that forget their setup at power-off and can't report it.
- **Order matters:** list controls in the order they must be applied, the function before the
  range.
- **Opting out:** a control with `restore: false` isn't remembered, and an instance can opt out
  with `restore: false`.
- **Clearing:** an action with `resets: true` clears the saved settings.

## 15. Presentation

### `menu`

The grouping clients use: cards on the web page, and the `gpibctl menu` tree.

```yaml
menu:
  - Output: [output, tracking]
  - '{channel}': [voltage, current, v_meas, i_meas]   # one group per channel, named by its label
  - 'Marker {channel}': [marker, marker_freq]         # the channel's label replaces {channel}
  - System: [identity, error, reset]
  - reading                                           # a bare name at the top: a "General" card
```

- **Entries:** each entry is an item name (control, readout or action), or a one-key mapping
  `{label: [entries]}`. Mappings can nest in the CLI menu.
- **Checks:** every name must exist.
- **Items left out:** they aren't shown on the web page, but are still reachable with
  `get`/`set`.
- **Without a menu:** clients make one, with *Settings* for the global items, one group per
  channel, and *Actions*.

### Labels and units

`label`, `unit`, `description` and `resolution` on items are only for people. Choose labels as
on the instrument's front panel, and units as SI symbols (`V`, `A`, `Ohm`, `Hz`, `s`, `dB`).

### `panel`

Reserved for a future front-panel layout in the web client. It is accepted, sent to clients,
and not checked.

### `display`

A graphical display for the web client: `network_analyzer` (HP 8714ES, HP 3589A) or
`oscilloscope` (Tektronix TDS 684B).

For `kind: network_analyzer`:

```yaml
display:
  kind: network_analyzer
  formatted: trace        # readout, parse: list: one value per point, in the display format
  complex: complex        # readout, parse: list: real, imaginary pairs (Smith and polar)
  formatted_complex: true # optional: instead of `complex`, the formatted trace has the pairs in
                          # Smith and polar formats (two values per point)
  start: start            # controls giving the sweep (per channel)
  stop: stop
  points: points
  format: format          # enum: MLOG, PHAS, SMIT, POL, ... picks the plot
  enabled: enabled        # optional: which channels are shown
  scale: scale            # optional: per division, reference value and position
  ref_level: ref_level
  ref_position: ref_position
  measurement: measurement
  marker: marker          # optional marker 1: on/off, frequency, value
  marker_freq: marker_freq
  marker_value: marker_value
  marker_resistance: marker_resistance   # optional: marker in Smith format (R + jX)
  marker_reactance: marker_reactance
  marker_magnitude: marker_magnitude     # optional: marker in polar format
  marker_phase: marker_phase
  circle_scale: ref_level  # optional: the setting that is the outer circle's value in Smith and
                           # polar (default: scale)
  smith: {graticule: [SCH]}        # optional: polar format is drawn as a Smith chart while this holds
  smith_scale: 1                   # optional: a Smith chart's fixed outer circle (instead of the scale)
  smith_data: impedance            # optional: the Smith chart trace is normalized impedance, not gamma
  ref_position_per_division: 10    # optional: ref_position units per division (10: percent)
```

- **Required:** `formatted`, `start`, `stop`, `points` and `format`, plus `complex` unless
  `formatted_complex: true`.
- **References:** every name refers to one of the type's own controls or readouts, and the traces
  need `parse: list`. In a type with channels the traces must be per channel; a setting may be
  global when the instrument has one for every trace (the 3589A's single sweep: `start`, `stop`).
- **`points`:** a control, or a whole number for an instrument whose sweep always has that many
  points (`points: 401`; 2 or more).
- **`smith`:** `{control: [values]}`, for an analyzer that draws a Smith chart as its polar format
  with a Smith graticule (the 3589A: `CALC:FORM POL` with `DISP:GRAT:TYPE SCH`). Values must be
  options of an enum control.
- **`smith_scale`:** for an analyzer whose Smith chart has no scale setting (the 3589A draws the
  unit chart whatever its reference level): the Smith chart's outer circle, normally 1. Polar
  charts still take `circle_scale`.
- **`smith_data`:** `gamma` (the default: the trace is the reflection coefficient, real and
  imaginary) or `impedance`: in a Smith chart the formatted trace is normalized impedance
  z = (1 + gamma) / (1 - gamma), as on the 3589A, and the display draws (z - 1) / (z + 1). The table
  and CSV keep the analyzer's own values.
- **`ref_position_per_division`:** the reference position is divided by it to give graticule
  divisions (of 10). 1 by default (the 8714ES counts divisions); 10 for a position in percent.

| Validator message | Meaning |
|---|---|
| `display.<key>: required` | One of the required keys is missing. |
| `display.<key>: 'x' is not one of the type's controls` (or `readouts`) | A name that isn't defined. |
| `display.formatted: 'x' must be per_channel` | A trace in a type with channels must be per channel. |
| `display.points: a control, or a whole number of points of 2 or more` | |
| `display.smith: {control: [values]} ...` | `smith` isn't a mapping of controls to lists. |
| `display.smith.<control>: 'x' is not an option` | |
| `display.ref_position_per_division: a positive number ...` | |
| `display.smith_scale: a positive number ...` | |
| `display.smith_data: gamma ... or impedance ...` | |

For `kind: oscilloscope`:

```yaml
display:
  kind: oscilloscope
  waveform: waveform            # required: readout (parse: list, per_channel)
  scale: scale                  # required: vertical V/div control (per_channel)
  time_scale: time_scale        # required: horizontal s/div control
  enabled: enabled              # optional: per_channel bool
  position: position            # optional: vertical position (divisions, per_channel)
  offset: offset                # optional: vertical offset (V, per_channel)
  coupling: coupling            # optional: DC/AC/GND (per_channel)
  time_position: time_position  # optional: trigger position (%)
  record_length: record_length  # optional: points per record
  trig_level: trig_level        # optional: trigger level (V)
  trig_source: trig_source      # optional: trigger source
  ymult: ymult                  # optional: preamble scaling (raw counts -> Volts, s)
  yoff: yoff
  yzero: yzero
  xincr: xincr
  xzero: xzero
  pt_off: pt_off
  divisions_x: 10               # optional: horizontal divisions (default 10)
  divisions_y: 8                # optional: vertical divisions (default 8)
  time_position_per_division: 10  # optional: time_position units per division (10: percent)
  math:                         # optional: list of math waveforms (time-domain or FFT)
    - {name: MATH1, waveform: math1_waveform, enabled: math1_enabled, ymult: math1_ymult,
       yoff: math1_yoff, yzero: math1_yzero, xincr: math1_xincr, xzero: math1_xzero, pt_off: math1_pt_off}
```

All enabled channels and time-domain `math` traces are drawn time-aligned on the same graticule,
each channel with its own vertical scale, position, and offset. Frequency-domain `math` traces
(FFT, `Hz`) are drawn on a separate spectrum graticule below. When `ymult` (and optionally `yoff`,
`yzero`, `xincr`, `xzero`, `pt_off`) are given, raw integer samples are scaled to Volts and seconds
(or Hz and dB) before plotting and CSV export.

## 16. Roles (for test scripts)

`roles` says what a type can stand in for, so a test script written against the API
([api.md](api.md)) works with any instrument whose type declares the role. Each field names one
of the type's own controls, readouts or actions; the server checks that they exist.

```yaml
roles:
  supply:                       # Supply: set(voltage, current), on(), off(), measure_*()
    voltage: voltage            # control: voltage setting (required)
    current: current            # control: current limit (required)
    output: output              # control: output on/off (required)
    v_meas: v_meas              # readout: measured voltage   (optional)
    i_meas: i_meas              # readout: measured current   (optional)
    ovp: ovp                    # control: overvoltage trip   (optional)
    channel: P6V                # default channel for per-channel keys (optional)
  meter:                        # Meter: configure(function, range, nplc, ...), read(), measure(n)
    reading: reading            # readout: one fresh reading (required)
    function: function          # enum control choosing the function
    functions: {dcv: DCV, ohm4: OHMF}   # standard name -> option of that control
    range: range                # control: fixed range (largest expected value)
    autorange: autorange        # control: autorange on/off
    nplc: nplc                  # control: integration time in power-line cycles
    autozero: autozero          # control
    offset_comp: offset_comp    # control: offset-compensated ohms
    ranges:                     # named ranges: {function: {range option: full scale}} (optional)
      dcv: {R2: 0.1, R3: 1, R4: 10}
    autocal: autocal_ohms       # action: self-calibration
    reset: reset                # action
  thermometer:                  # Thermometer: read() in C
    temperature: temp           # readout (required)
    unit: C                     # C, F or K (default C)
```

- **Meter functions:** the standard names are `dcv acv acdcv dci aci acdci ohm2 ohm4 freq
  period temp cap diode cont`. `functions` needs `function`.
- **Meter ranges:** `ranges` needs `range` to be an enum control. With it,
  `configure(range=5)` picks the smallest range that covers 5 in the present function, and
  `range="auto"` uses an `AUTO` range option when there is no autorange control.
- **Types without roles** still work with the API when their keys use the usual names
  (`voltage`, `current`, `output`, `v_meas`, `i_meas`; `function`, `reading`, ...).
- **Versioning:** adding a role changes the type, so it is a new (minor) version.

## 17. Simulation

The simulator (`--backend sim`, and every test) builds a fake instrument from the type itself.
It answers the type's own commands:
- a set stores the value;
- a `get` returns it;
- the identity probe, the error query and the `complete` query get sensible answers.

`sim` tells it what it can't infer: the identity and how readouts behave.

```yaml
sim:
  identity: 'HEWLETT-PACKARD,E3631A,0,1.6-5.0-1.0'   # answer to the identify probe (default: title)
  state: {points: 201, format: MLOG}                  # starting values of controls
  readouts:
    v_meas: {follows: voltage, when: output}          # same channel's setting while output is on
    reading: {value: 1.2345678, noise: 0.0000005, add: 0.00000003}
    status: {value: 1024, value_on: 1025, when: output}
    setup: {value: ';F=>'}                            # text: status bytes
    trace: {sweep: points}                            # a list, one value per point
    complex: {sweep: points, complex: true}           # real, imaginary pairs
    # trace: {sweep: points, complex_when: {format: [SMIT, POL]}}
```

| Key | Meaning |
|---|---|
| `identity` | The answer to `identify.probe`. Make it match `identify.match`. |
| `state` | Starting values of controls. A per-channel control gets the value on every channel. Without it, numbers start at 0 (or `min` if that is above 0), bools off, enums at their first option, and text empty. |
| `readouts.<name>.value` | A fixed answer: a number (sent as `+1.23456780E+00`) or text (sent as is). Default 0. |
| `readouts.<name>.noise` | Adds a uniform random amount of up to +/- this to a numeric value. |
| `readouts.<name>.follows` | Answer the value of this control (same channel). |
| `readouts.<name>.when` | With `follows`: answer 0 while this global bool control is off. With `value_on`: answer `value_on` while it is on and `value` while it is off. |
| `readouts.<name>.add` | The answer to the readout's `add` query (default 0). |
| `readouts.<name>.sweep` | A trace: one value per point of this control, or this many points (`sweep: 401`); a peak shape with noise. With `block` on the readout, it is sent as a binary block. |
| `readouts.<name>.complex` | With `sweep`: real, imaginary pairs (a spiral). |
| `readouts.<name>.complex_when` | With `sweep`: pairs only while `{control: [values]}` holds. |
| `readouts.<name>.helper` | A helper function builds the answer from the simulated settings (section 20), e.g. the status bytes for the current setup. |

[simulation-and-testing.md](simulation-and-testing.md) covers how the simulator works, what it
doesn't imitate, and how tests change it while they run.

## 18. What happens on the bus

Each get, set or action is one **bus operation**: a list of steps run together, so no other
client's commands come in between. `connection.timeout` covers the whole operation, and
`connection.delay` is the pause between its commands.

| Operation | Steps |
|---|---|
| First contact (and after the instrument comes back) | configure EOS; send `init` |
| Get a control with `get` | [`select`] query `get`; parse; source `read` |
| Get a control with `infer`/`readback` | get the source readout; decode |
| Get a control with neither | no bus traffic: the last value set (`assumed`) or `unknown` |
| Get a readout with `query` | [serial poll if `ready_bit`, skip if unset] [`select`] [GET trigger] query; [`add` query]; [serial poll if `clear_srq`]; parse; overload check; publish to subscribers; update decoded readouts and inferred controls |
| Get a talk-only readout | [serial poll if `ready_bit`, skip if unset] [GET trigger] read |
| Set | check the kind and limits (refused before sending if wrong); [drain errors] [`select`] write `set`; [`complete` query if `wait`]; [query `get`]; [read errors]; publish; [read the `readback` source]; [`rereads`]; remember for `restore` |
| Action | [`select`] write each `send`; [`complete` if `wait`]; then `resets`, `refresh`, `assumes` |
| Identify | query `identify.probe`, match it against `identify.match` |
| Presence (types with `restore`) | serial poll every 5 s |

A value's `source` tells clients how much to trust it:
- `read`: read back from the instrument.
- `inferred`: judged from a status reading.
- `assumed`: the last value set, or what an action left.
- `unknown`: never set or read.

## 19. Validator messages

`types.validate` (the web editor's **Validate**, `gpibctl type validate FILE`) returns every
problem as `path: message`, e.g. `controls.range.set: required`. The most common:

| Message | Fix |
|---|---|
| `version: required, quoted semantic version` | `version: '1.0.0'` with quotes. |
| `<key>: unknown top-level key` | A typo, or a key that belongs inside an item. |
| `controls.X.set: required` | Every control needs `set`. A value that can't be set is a readout. |
| `controls.X.kind: one of number, bool, enum, text` | Add or fix `kind`. |
| `controls.X.options: required mapping for enum` | Enum controls need `options`. |
| `readouts.X: needs 'query', 'read: true', 'decode' or 'accuracy'` | Give the readout a source. |
| `X: unknown placeholder {v} (allowed: channel, value)` | Use `{value}` or `{channel}`, or double literal braces. |
| `X: {channel.n} in a command that isn't per_channel` | Add `per_channel: true`, or remove the placeholder. |
| `X: not every channel has 'n'` | Give every channel in `channels.list` that attribute. |
| `channels.select: required, since X doesn't name its channel` | Add `select`, or put `{channel}` in the command. |
| `X: per_channel but the type has no channels` | Add `channels`, or remove `per_channel`. |
| `X: name used twice` | Controls, readouts and actions share one namespace. |
| `X.wait: needs a top-level complete query` | Add `complete: {query: '*OPC?'}`. |
| `X.readout: 'Y' must have parse: int` (or `text`) | The status source's parse must suit the cases. |
| `X.infer: not with get` | A control is read with `get` or decoded, not both. |
| `menu[2]: unknown item 'Z'` | Menu names must be items of the type. |
| `roles.meter.functions.dcv: 'VDC' is not an option of function` | Map standard names to real options. |
| `yaml: ...` | The file isn't valid YAML; the message gives the line and column. |
| `helpers: ...` | A problem with the helper module or the slots that name it: section 20 lists them. |

## 20. Helpers

Some instruments encode things no YAML key can describe: a mask sent as `#H00FF`, an answer with
two numbers in an odd layout, status bytes whose rules must all hold before they can be trusted.
For those a type may come with a **helper module**: a few Python functions, each named on the
control or readout it serves. Everything else stays YAML. Most types need none.

- **Files:** the module sits beside the YAML as `<version>.helpers.py`
  (`devices/types/hp.3455a/1.1.0.helpers.py`). It is part of the type version: published
  versions never change, and the type's hash covers both files.
- **Adding one:** the web wizard's step 7 (Helpers), the YAML editor's **Add a helper module**, or
  `gpibctl type push FILE.yaml` (it picks up `FILE.helpers.py`, or `--helpers PATH`).
- **Where it runs:** on the server, in the **helper sandbox**: a cut-down MicroPython in seccomp
  strict mode, which can compute and nothing else (no files, network, clock, other programs or
  the bus). On a server without the sandbox (Windows, or a Pi where
  `deploy/build-helper-runtime.sh` hasn't been run) built-in types' helpers run in CPython, and
  helper code from clients is refused unless the server's `helpers.allow_unsandboxed` is set.
  `helpers.uploads: false` refuses helper code from clients altogether.

### Slots

| Slot | In the YAML | The function | Called |
|---|---|---|---|
| encode | `controls.X.encode: {helper: to_hex, inverse: from_hex, pattern: '^#H[0-9A-F]{4}$'}` | `to_hex(value, ctx)` returns the text sent for `{value}`; `from_hex(text, ctx)` returns the value (the simulator and checks use it) | on every set, after kind and limits are checked |
| parse | `parse: {helper: parse_level}` on a control or readout | `parse_level(text, ctx)` returns the value | on every answer to `get` or `query` |
| fields | `readouts.X.fields: {helper: decode_setup}` | `decode_setup(reading, ctx)` returns a dict of named fields | on every reading of X; consumers name a field: `readback`/`infer: {readout: X, field: range}`, `decode: {readout: X, field: range_shown}` |
| sim | `sim.readouts.X: {helper: encode_setup}` | `encode_setup(state, ctx)` returns the simulator's answer text | when the simulator answers X's query |

Each slot may add `needs: [control, ...]`: those controls' current values are passed in
`ctx["settings"]` (a value not known yet is `None`).

**`ctx`** is plain data: `type` (the type's ref), `params` (`helpers.params` from the YAML, the
same for every call), `channel` (the channel's attributes and `name`, or `None`) and `settings`.
For the sim slot `settings` is the simulator's whole state, and the first argument is the same.

### The module

```python
"""Acme M1: the mask is sent in hex, the status is two letters (manual section 4.2)."""

HELPER_API = 1

def to_hex(value, ctx):
    if value != int(value):
        raise HelperError("the mask is a whole number")
    return "#H%04X" % int(value)

def from_hex(token, ctx):
    if not token.startswith("#H"):
        raise HelperError("not a #H token: %r" % token)
    return int(token[2:], 16)

def status_fields(text, ctx):
    if len(text) != 2 or text[0] not in "AB" or text[1] not in "01":
        raise HelperError("bad status %r" % text)
    return {"mode": text[0], "busy": text[1] == "1"}

SLOTS = {"to_hex": ("encode", None), "from_hex": ("inverse", None),
         "status_fields": ("fields", ["mode", "busy"])}

EXAMPLES = [
    ("to_hex", 255, "#H00FF"),
    ("from_hex", "#H00FF", 255),
    ("status_fields", "B1", {"mode": "B", "busy": True}),
    ("status_fields", "C1", HelperError),          # garbled: must be refused
]
```

| Name | Required | Meaning |
|---|---|---|
| `HELPER_API` | yes | `1`. |
| `SLOTS` | yes | `{function: (slot, fields)}`: the slot is `encode`, `inverse`, `parse`, `fields` or `sim`; `fields` lists a fields helper's field names (else `None`). The validator checks the YAML against it. |
| `EXAMPLES` | yes, at least one per function | `(function, input, expected)` or `(..., ctx)`. `expected` may be `HelperError` for input that must be refused. They run when the type is validated, tested, saved and loaded; a failing example refuses the type. Numbers compare to 1e-9. |
| `HelperError` | (provided) | Raise it with a message for input the function refuses. The message reaches the user: the set is refused (`rejected`), or the reading is a `bad_response`. Any other exception is a `helper_error`, with the traceback for the type's author. |

The web wizard's **Insert stubs** (and the YAML editor's) writes a function, `SLOTS` entry and
empty `EXAMPLES` for each slot the type names. **Run examples** runs them on the server
(`gpibctl helpers test FILE.helpers.py` from the CLI). `print` works: up to 50 lines per call are
returned with the result, for debugging.

### The language

MicroPython (Python 3 syntax) with only these modules: `json`, `re`, `struct`, `math`, `cmath`,
`binascii`, `collections`, `array`, `io`, `gc` and `micropython`. Write plain functions with no
imports from the server, so the module runs the same in the sandbox and in CPython. MicroPython
differs from CPython in details (its regular expressions are basic: no lookbehind and no named
groups), so check the module with **Run examples**, which uses the server's own runtime.

### Limits

| Limit | Value |
|---|---|
| Module size | 64 KB |
| Time per call | 200 ms (`helpers.call_timeout`); a worker that misses it is restarted |
| Memory | 512 KB heap per worker (`helpers.heap`) |
| Result | 4 KB of JSON; an encoded command at most 256 printable ASCII characters, without the instrument's terminators, and matching `pattern` if one is given |
| Failures | after 5 in a minute (timeouts, crashes) the module is disabled until the type is reloaded |

Results are checked like any answer: a value from a parse or fields helper must still suit the
consumer's kind and options. A helper never sees the bus, other types or instances, or settings
it didn't list in `needs`.

### Validator messages

| Message | Fix |
|---|---|
| `helpers: the type needs its helper module (1.1.0.helpers.py)` | Give the module (the wizard's Helpers step, `--helpers`, or the file beside the YAML). |
| `X: names a helper function, but the type has no helpers: section` | Add `helpers: {api: 1}`. |
| `helpers: no slot names a helper function` | Name the functions on the controls and readouts, or remove `helpers:`. |
| `X: the helper module has no function 'f'` | Write it (Insert stubs), or fix the name. |
| `X: 'f' isn't in the module's SLOTS` / `SLOTS says 'f' is a parse helper, not fields` | Make `SLOTS` match how the YAML uses the function. |
| `X: 'range' isn't one of decode_setup's fields (...)` | Use a field the fields helper lists in `SLOTS`. |
| `helpers: EXAMPLES has none for f` | Add at least one example per function. |
| `helpers: EXAMPLES[3] fails: f('x') gave 1; expected 2` | Fix the function or the example. |
| `helpers: the module doesn't load: SyntaxError: ...` | The message gives the line. |
| `helpers: this server has no helper sandbox ...` / `... doesn't accept helper code` | See "Where it runs" above. |
| `controls.X.format: not with encode` | The helper makes the token: remove `format` or `values`. |
