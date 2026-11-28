# Simulation and testing

How device types are tested without hardware, and then on the instrument. The steps of adding a
device are in [adding-a-device.md](adding-a-device.md), and every YAML key in
[device-type-format.md](device-type-format.md).

## The levels of testing

| Level | What it checks | How | Hardware |
|---|---|---|---|
| Validation | The file's structure: keys, kinds, references between items, templates | **Validate**; `gpibctl type validate FILE`; `types.validate` | no |
| Simulator test | The type works with itself: answers parse, values read back, every command is recognised | **Test in simulator**; `gpibctl type test FILE\|TYPE`; `types.test` | no |
| Simulated instrument | How the type looks and behaves to a user: pages, menus, limits, polling, charts, locks | **Simulate instrument**; `gpibctl sim TYPE` | no |
| Unit tests | The server and the built-in types, including behaviour you script (readings, errors, the instrument disappearing) | `python -m unittest discover -s tests` | no |
| Check | The type fits the real instrument's answers, read only | **Check** on an instrument's page; `gpibctl check ID`; `dev.check` | yes |
| Bench trial | Each setting does what it says on the instrument | the instrument's page, `gpibctl set`, scripts | yes |

The first four run anywhere: on the Pi's server, or on a PC with a local simulated server.

## The simulator

`server/gpibremote/backends/sim.py` has two parts:
- `SimBackend` is a GPIB bus with simulated instruments at addresses.
- `TypeSimInstrument` imitates one instrument, built from a device type.

### How a simulated instrument answers

It keeps a value for every control, and on every channel for per-channel ones. Each command it
receives is tried in this order:

1. **The identify probe** answers `sim.identity` (default: the type's title).
2. **The `complete` query** answers `+1`.
3. **The error query** answers the oldest queued error, or "no error": `+0,"No error"` when
   `errors.none` contains a comma (SCPI style), otherwise `0`.
4. **A readout's `add` query** answers `sim.readouts.<name>.add` (default 0).
5. **A readout's query** (rendered for each channel) answers from `sim.readouts.<name>`:
   - `value`, plus `noise` if given;
   - `follows`: a control's value, with `when` an on/off control;
   - `value_on`: another value while the `when` control is on;
   - `sweep`: a trace, sent as a binary block when the readout has `block`;
   - `helper`: the type's sim helper builds the answer from the stored settings (status bytes
     for the current setup, say).

   A compound query (`FORM ...;:TRAC? ...;:FORM ...`) is matched as a whole first.
6. **A control's `get`** answers the stored value: numbers as `+1.23456780E+00`, bools as `1`
   or `0`, enums as the option's **token** (not its `response`), text as is.
7. **The `channels.select` command** makes that channel current, for commands that don't name
   it.
8. **Action and `init` commands** are accepted and do nothing.
9. **A control's `set`:** the command is matched against every `set` template, the longest
   literal text first. `{value}` is read back by kind: numbers parsed, bools by their tokens,
   enums by their tokens; a control with an encode helper by its `inverse`, which must give the
   value back (a mismatch fails the simulator test). The value is stored.
10. **Anything else** queues an error (`-113,"Undefined header"`, or `1` for non-SCPI types) and
    is otherwise ignored. A query nobody answers makes the read time out, as on a real bus.

A talk-only readout (`read: true`) answers whenever the instrument is addressed to talk with
nothing queued. A serial poll returns the status byte (0).

### What the simulator doesn't imitate

- **Side effects between settings:** choosing a function doesn't turn autorange on, and `*RST`
  doesn't reset anything. The `assumes` of an action are applied by the server, not the
  simulator.
- **Status bytes and registers that follow the settings.** `sim.readouts` gives fixed values
  (`value` / `value_on`). So a control with `readback` reads back whatever the fixed status
  says, and the simulator test skips those checks.
- **The instrument's own limits:** any value inside the type's `min`/`max` is accepted.
- **Timing:** everything answers at once. Timeouts and `wait` are only exercised on the
  instrument.
- **Overloads, SRQ and odd answers,** unless a test sets them (see *Unit tests*).

So the simulator tests the **type's consistency with itself** and the **server's handling of
it**. It can't show that a command is right for the real instrument. That is what the manual,
the check and the bench trial are for.

### Where simulated instruments come from

1. **The simulator test** (`types.test`) builds a private one for each run. Nothing else sees it.
2. **The simulated board** (server config `sim_board`, default 9) sits beside the real
   boards.
   - **Placing:** an instance created on that board gets an instrument simulated from its type
     version at its address. Moving the instance to another version rebuilds it; deleting the
     instance removes it.
   - **Turning it off:** set `sim_board: null` in `/etc/gpibremote/server.yaml`.
3. **A simulated bench** (`--backend sim`, or `backend: sim` for a board in the config)
   replaces a real board with fixed instruments.
   - **Which instruments:** the config's `instruments: {address: type}` names them; without it,
     the default bench in `config.DEFAULT_SIM` is used (3455A at 1, E3631A at 5, 6632A at 6,
     8714ES at 16, 3456A at 17, 3457A at 22). Each is simulated from the **latest** version of
     its type.
   - **Empty addresses:** an empty address stays empty, like an instrument that is switched off.
   - **Uses:** the unit tests, and a server on a PC.

## The simulator test

**What it does:** it builds a private simulated instrument from the type, then drives it
through the same runtime the server uses for real instruments. In order:

0. **Helpers** (types with a helper module): the module's `EXAMPLES` pass.
1. **Identify:** sends the probe; the answer must match `identify.match`.
2. **Every control, on every channel:** picks a test value and sets it.
   - **Test values:** numbers use half the `max` (or the middle of `min`..`max`), rounded to the
     `resolution`. Bools use the opposite of the present value. Enums use an option other than
     the present one. Text uses `TEST`.
   - **What it checks:** that the simulator recognised every command, and that a `get`, `infer`
     or `readback` gives the same value back. With `errors.check_after_set`, the error queue is
     read around each set, as on the real instrument.
3. **Every readout, on every channel:** reads it once. Readouts that `unless`/`only` rule out
   in the present settings are skipped.
4. **Every action, on every channel:** runs it and checks the simulator recognised every
   command.

**Running it:**
- **Web:** **Test in simulator**, in the type editor (on the draft, without saving) or on a
  stored type's page.
- **CLI:** `gpibctl type test FILE` or `gpibctl type test TYPE[@VERSION]`; `-v` lists every
  check and the commands sent. The exit status is 1 if anything failed.
- **API:** `Bench.test_type(yaml_text_or_ref, helpers=None)`.
- **Protocol:** `types.test` with `yaml` (and `helpers`) or `type`.
- **Helper module alone:** **Run examples** on the wizard's Helpers step or in the editor,
  `gpibctl helpers test FILE.helpers.py`, or `Bench.test_helpers(source)`.

**With a helper module,** the test runs it as the server would: settings read back through a
fields helper are checked like any read-back (1.0.0 of the 3455A had to skip them; 1.1.0's helper
lets the simulator answer `B` for its settings), and a helper that fails or refuses a simulated
answer fails the check that triggered it.

**The report:** `{valid, errors, ok, passed, failed, skipped, seconds, ref, checks}`, where each
check is `{what, key, ok, detail, commands}`. `ok` is true, false or null (skipped).
**Compare the commands sent with the manual:** they are exactly what a real instrument would
receive. [adding-a-device.md, step 5](adding-a-device.md#5-test-in-the-simulator) explains the
common failures.

## Simulated instruments

**Creating one:** an instance on the simulated board behaves like a real instrument everywhere:
- its own web page, with live values, charts and the lock;
- `gpibctl state`, `get`, `set`, `menu`, `watch` and `check`;
- the API;
- raw commands on the **Raw GPIB** page (board 9).

Use it to see the type as a user will, and to try test scripts.

- **Web:** **Simulate instrument** on a type's page creates `sim-<model>` at the first free
  address and opens it. Or use **Add an instrument** with board 9.
- **CLI:** `gpibctl sim TYPE [ID] [--pad N]`; remove it with `gpibctl inst delete ID`.
- **API:** `bench.simulate("hp.3457a")` returns a `Device`.

Readouts follow the type's `sim:` section, so give them realistic values there. The simulator
has the limits listed above: settings that depend on each other won't.

## Local simulated server

To work on a type or the server on a PC, without the Pi:

```
python -m venv .venv
.venv/Scripts/pip install pyyaml          # .venv/bin/pip on Linux
cd server
../.venv/Scripts/python -m gpibremote --backend sim --host 127.0.0.1 --port 9100 --web-port 8190 --data-dir ../data-dev --no-git
```

- **Web client:** at http://127.0.0.1:8190/, with the docs under **Docs**.
- **CLI:** `python cli/gpibctl --host 127.0.0.1 --port 9100 ...`.
- **What it runs:** `--backend sim` turns every configured board into the default simulated
  bench. The simulated board 9 is there too.
- **Data:** `--data-dir` keeps its instances and saved types apart from anything else.
  `--no-git` skips the history.
- **Choosing the instruments:** use a config file:

```yaml
# dev.yaml:  python -m gpibremote --config dev.yaml
boards:
  - board: 0
    backend: sim
    instruments: {5: agilent.e3631a, 22: 'hp.3457a@1.3.1', 23: acme.dmm100}
data_dir: ../data-dev
git: {enabled: false}
```

A type under development can live in the data directory (saved with **Save** or `gpibctl type
push`) or as a built-in file in `devices/types/`. The server reads built-in files at start-up,
so restart it after changing one.

## Unit tests

```
python -m unittest discover -s tests          # from the repository root: all of them
python -m unittest discover -s tests -p "test_phase4.py" -k 3457a   # some of them
```

They need Python 3.9+, PyYAML and git, and run against the simulator; no hardware is touched.
GitHub Actions runs them on every push (Python 3.11 and 3.13), before building the Pi
installer.

| File | Covers |
|---|---|
| `test_phase0.py` | Backends and the bus |
| `test_phase1.py` | Types, instances, control, locks, events (server over TCP); the `Stack` helper |
| `test_phase2.py` | The `gpibctl` CLI |
| `test_phase3.py` | The web server: files, WebSocket, the CLI download |
| `test_phase4.py` | Status-byte types, restore, traces, the 3457A, validation of every built-in type |
| `test_api.py` | The test-script API |
| `test_typetest.py` | The simulator test, simulated instruments, the check, the docs pages |
| `test_installer.py`, `test_plating.py` | The installer; the plating script |

### Testing a new type

1. **Validation.** Add the version to the list in `Phase4Types.test_new_types_valid`
   (`tests/test_phase4.py`), so a later edit can't break it unnoticed.
2. **The simulator test.** `test_typetest.py` runs it on every built-in type and expects no
   failures. A new built-in file is covered automatically.
3. **Behaviour.** Write a test that uses the server the way a client would, on the simulated
   bench. `Stack` starts the whole server (registry, simulated bus, runtimes, TCP) on its own
   thread. `self.stack.sim(pad)` is the simulated instrument at that address, which the test
   can inspect and change:

| Attribute | Use |
|---|---|
| `sim.log` | Every command received, in order: check what was sent |
| `sim.sim_readouts[name]` | Change what a readout answers (`{"value": 1e38}` for an overload) |
| `sim.state[(control, channel)]` | Change a stored setting (channel `None` for global controls) |
| `sim.refuse[COMMAND]` | Make a command fail: the error to queue instead of taking it |
| `sim.errors` | Errors waiting in the error queue |
| `del self.stack.bus.backend.instruments[pad]` | Switch the instrument off (it stops answering) |

To simulate a type that isn't on the default bench, put it at a free address first:

```python
import os, shutil, tempfile, unittest

from test_phase1 import Stack                     # also puts server/ and cli/ on sys.path
from gpibctl.api import Bench
from gpibremote.backends.sim import TypeSimInstrument


class AcmeDmm100(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpibremote-test-")
        self.stack = Stack(os.path.join(self.tmp, "data"))
        t = self.stack.registry.get_type("acme.dmm100@1.0.0")
        self.stack.bus.backend.instruments[23] = TypeSimInstrument(t)
        self.bench = Bench("127.0.0.1", self.stack.port, user="tester")

    def tearDown(self):
        self.bench.close()
        self.stack.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_function_and_reading(self):
        dev = self.bench.add("dmm", "acme.dmm100@1.0.0", 23)
        sim = self.stack.sim(23)
        dev.set("function", "OHM")
        self.assertIn("FUNC RES", sim.log)                    # the command the manual gives
        self.assertEqual(dev.get_entry("function")["source"], "read")
        sim.sim_readouts["reading"] = {"value": 9.9e37}
        self.assertEqual(dev.get("reading"), "OVLD")           # overload
        sim.refuse["RANGE 5000"] = '-222,"Data out of range"'
        with self.assertRaises(Exception):
            dev.set("range", 5000)                             # the error queue fails the set
```

4. **Helpers.** A built-in type's helper module is loaded with the type, so steps 1 and 2 run it.
   Test the helper itself against an independent decoder where one exists:
   `Hp3455aTest` in `tests/test_helpers.py` compares `hp.3455a` 1.1.0's helper with 1.0.0's case
   lists over all 1260 settings, and checks that garbled answers are refused. `SandboxTest` runs
   escape attempts against the real sandbox; it is skipped unless `GPIBREMOTE_HELPER_RUNTIME`
   names a built runtime (on the Pi, `/opt/gpibremote/helper/gpibhelper`).
5. **Validation rules you rely on.** If the type depends on a validation rule, test that a
   broken copy is refused. `Phase4Types.bad(raw, message)` does this:

```python
r = copy.deepcopy(self.raw("acme.dmm100", "1.0.0"))
del r["controls"]["range"]["set"]
self.bad(r, "controls.range.set: required")
```

## Checking a real instrument

The check is read only:
1. sends the identify probe and matches the answer;
2. reads back every control that has a `get`, `infer` or `readback` (others are skipped:
   *can't be read back*);
3. takes every readout once (skipping those ruled out by `unless`/`only`);
4. reads the error queue once.

It never sets a value or runs an action. It needs the control lock to be free or yours, so it
doesn't disturb someone else's work.
- **Web:** **Check** on the instrument's page.
- **CLI:** `gpibctl check ID` (`--settings-only` skips the readouts; `-v` lists every check).
- **API:** `Device.check(readouts=True)`.
- **Protocol:** `dev.check`.

**Caveats:**
- **Readings can change state.** A triggered reading can leave a meter in trigger hold, and the
  error query takes the oldest error from the queue.
- **Readings take time.** At long integration times each one takes seconds, and the check
  takes one of each.
- **What a pass means:** every query answered and parsed. It doesn't show that sets work. That
  is the bench trial ([adding-a-device.md, step 9](adding-a-device.md#9-try-each-setting-on-the-instrument)).

## Bench trials and scripts

For anything beyond the check, use the instrument's page, `gpibctl`, or a short script on the
API ([api.md](api.md)). `scripts/test_e3631a.py` is an example of a stand-alone hardware check.
Follow the safety rules in [adding-a-device.md](adding-a-device.md#safety-first). Record what
you find in the device's notes page (`docs/devices/<model>/README.md`), as the existing pages
do.
