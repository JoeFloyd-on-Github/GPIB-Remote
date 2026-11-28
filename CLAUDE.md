# GPIB-Remote: notes for Claude and other LLMs

GPIB-Remote is a network server for GPIB (IEEE-488) bench instruments. It runs on a Raspberry Pi
with an NI GPIB-USB-HS adapter. Users control instruments from:
- `gpibctl`, a Python CLI;
- a browser client;
- Python test scripts.

The server knows each instrument through a **device type**: a versioned YAML file describing the
instrument's commands, settings, readings and actions.

Read [PROGRESS.md](PROGRESS.md) for where the project stands, what was learned and what is open.
This file covers the rules and the working knowledge you need to change the code or add an
instrument.

## Rules that are not negotiable

### 1. Every instrument is described in YAML, never in code

- **Where types live:** an instrument is supported by a device type,
  `devices/types/<vendor.model>/<version>.yaml`, validated by `server/gpibremote/devicetypes.py`.
- **No per-model code:** the server, the simulator, the CLI and the web client contain no code
  for a particular model. Never add `if model == ...` anywhere.
- **When an instrument needs something new** (a new kind of answer, a status register decoded
  into settings, a binary trace, a wait for completion), add it to the type format as a general
  feature, so any instrument can use it. That means all of:
  1. the validator (`devicetypes.py`), including its error messages;
  2. the runtime (`runtime.py`) and the bus steps;
  3. the simulator (`backends/sim.py`), so types using the feature can still be tested without
     hardware;
  4. `typetest.py`, if the simulator test has to treat it specially;
  5. the CLI's `type show` and the web client's type page and instrument page;
  6. [docs/device-type-format.md](docs/device-type-format.md) (the key, its default, its
     validator messages) and, if it is a common manual phrase, the cookbook in
     [docs/adding-a-device.md](docs/adding-a-device.md);
  7. unit tests.
- **Talk-only and raw instruments** still get a type: `generic.talk-meter` and `generic.raw`
  are examples.
- **The one exception: a type's helper module** (`<version>.helpers.py`, device-type-format.md
  section 20). It is the only device-specific code, it belongs to the type version, and it runs
  only in the four slots (encode, parse, fields, sim), in the sandbox when it comes from a client
  (`helpers.py`, `helper_runner.py`; the sandbox is `deploy/helper-runtime/`). Use it only for
  what the YAML can't express; when several instruments need the same thing, it is a format
  feature instead. Never let helper code reach the bus, the server's state or other types.

### 2. The web client and the CLI stay in step

Every user-facing feature must be reachable, and tested, from both the web client and `gpibctl`.
- The test-script API (`cli/gpibctl/api.py`) is the CLI's only way to the server, so a CLI
  feature is also an API feature: document it in [docs/api.md](docs/api.md).
- **When you add or change a feature:**
  - add it to both clients in the same change (or say plainly in PROGRESS.md which one lags,
    and why);
  - add a protocol op if needed, documented in [docs/protocol.md](docs/protocol.md);
  - test it in the unit tests (server op, API, and the CLI command through
    `commands.run`);
  - confirm it in the running web client (local sim server plus the in-app browser);
  - confirm it in the CLI against a server.
- **Agreed exceptions:**
  - the New type **wizard** is web only (the owner said the CLI doesn't need one; the CLI has
    `type validate` / `type test` / `type push` on files);
  - charts and Smith/polar drawing are web only; the CLI prints values, `get --full` CSV and
    real/imag pairs;
  - `menu` and `shell` are CLI only.
- **Parity map:** keep it current when features change.

| Feature | Web client | CLI |
|---|---|---|
| Instruments, state, set, read | Instruments, instrument page | `ls`, `state`, `get`, `set`, `watch`, `menu`, `shell` |
| Actions | buttons (confirm) | `do` |
| Control locks | lock bar | `lock`, `unlock`, `locks` |
| Add / edit / delete instruments | Add an instrument, Edit | `inst create/update/delete/show/identify/history` |
| Device types | Types: page, YAML editor, wizard | `types`, `type show/yaml/validate/push/history` |
| Simulator test of a type or draft | Test in simulator (type page, editor, wizard) | `type test FILE\|TYPE` |
| Helper modules | wizard Helpers step, editor's helper module (upload, insert stubs, run examples), type page source, instrument page helper errors | `type validate/test/push FILE` (picks up `FILE.helpers.py` or `--helpers`), `type yaml --helpers`, `type show`, `helpers test FILE` |
| Simulated instrument | Simulate instrument | `sim TYPE` |
| Read-only check of an instrument | Check (instrument page) | `check INSTANCE` |
| Raw GPIB | Raw GPIB console | `query`, `write`, `read`, `poll`, `clear`, `local`, `trigger`, `listeners` |
| Documentation | Docs | `docs` (renders Markdown in the terminal) |
| Server, sessions | Server page | `info` |
| Traces | chart, Smith, polar, CSV | `get --full` (CSV) |

### 3. Every instrument is documented, with the manufacturer's manuals

A new instrument isn't finished until it has:
- `docs/devices/<vendor-model>/README.md`, the device notes:
  - its sources;
  - remote-control basics (terminators, EOI, addressing);
  - the command / program-code tables used;
  - status bytes and registers, and error codes with their meanings;
  - what can and can't be read back;
  - what was found on the bench (quirks, where the manual was wrong or silent);
  - the bench results of each type version;
  - what is not done yet.

  Use the existing pages as models: the 6632A for registers, the 8714ES for SCPI quirks, the
  3457A for bench results.
- `docs/devices/<vendor-model>/manuals/`: the manufacturer's documentation needed to understand
  the GPIB command, control and status interfaces (programming guide, operating manual sections,
  quick reference), as downloaded. Keep the file name recognisable. If a manual is too big to
  keep (the 3457A Service Manual is 37.5 MB) or can't be downloaded, record where it is.
- A row in [docs/devices/README.md](docs/devices/README.md): the device table, the Sources table
  (file, device, URL it came from) and the bench address list.
- `references:` in the type YAML naming the manual and the chapters used.

PDFs are binary in `.gitattributes`, and they're left out of the Pi installer.

### 4. Safety and the owner's standing instructions

- **Outputs:** never turn on an output or energise anything while testing. Supplies stay off.
- **Ohms:** never switch a meter to ohms (or any function that drives a current into the input)
  without asking first. On the 3455A it disturbed the connected circuit.
- **Return the bench:** after a test, put meters back to local (`gpibctl local PAD`, or Raw GPIB
  > Go to local) and to free-run or trigger as you found them.
- **Locks:** don't take or break locks that someone else holds; check the instance first.
- **Commit, push, deploy:** only when the owner asks. Ask before deploying to the Pi.
- **Passwords:** never type them, not even for sudo. If a command needs one, give the owner the
  command.
- **Kernel modules:** the owner does the kernel and module build steps on the Pi
  (linux-gpib, the WiFi driver).
- **GitHub on the Pi:** the Pi's service has no GitHub access and holds no credentials. Device
  data goes to GitHub from a PC (`scripts/save_device_data.py`).
- **Other sessions:** don't touch the owner's other sessions or running instances.

## Where things are

```
server/gpibremote/   the server: devicetypes.py (YAML -> model, validator), runtime.py (instances,
                     polling, locks, sets), bus.py (one worker thread per board), protocol.py (JSON
                     ops), tcp.py, web.py (HTTP + WebSocket + /docs + CLI zip), registry.py (types and
                     instances in a git data dir), typetest.py (simulator test, read-only check),
                     backends/linuxgpib.py (ctypes), backends/sim.py (simulator built from a type)
cli/gpibctl/         CLI: commands.py (argparse), api.py (test-script API), menu.py, shell.py,
                     fmt.py, mdterm.py (Markdown -> terminal)
web/                 plain JavaScript modules, no build step: app.js (router), instrument.js,
                     admin.js (types, editor, raw, server), wizard.js, docs.js, md.js, vna.js, chart.js
devices/types/       built-in types: one folder per type, one file per version
docs/                guides (served in the web client and by `gpibctl docs`), device notes, manuals
deploy/              installer builder, install.sh, systemd unit, Python build, offline packages
scripts/             hardware checks, nickel_plating.py, save_device_data.py
tests/               unittest suite against the simulator
```

Guides (read these before writing a type):
- [docs/adding-a-device.md](docs/adding-a-device.md): the workflow, from manual to deployed
  type, with a skeleton, a cookbook of "the manual says -> write" and a checklist.
- [docs/device-type-format.md](docs/device-type-format.md): every key, default and validator
  message.
- [docs/simulation-and-testing.md](docs/simulation-and-testing.md): what the simulator does and
  doesn't imitate, the type test, simulated instruments, unit tests.
- [docs/protocol.md](docs/protocol.md), [docs/api.md](docs/api.md),
  [docs/pi-setup.md](docs/pi-setup.md), [docs/PLAN.md](docs/PLAN.md) (the original design).

## Adding a new device (short form)

The full procedure is in [docs/adding-a-device.md](docs/adding-a-device.md).

1. **Get the manuals** and put them in `docs/devices/<vendor-model>/manuals/`. Fill in the
   worksheet: terminators, identity query, error query, the settings and their queries, the
   readings, status bytes, slow operations.
2. **Explore read-only** with raw queries (`gpibctl query PAD "ID?"`, the web Raw GPIB console).
   Only queries; nothing that changes the setup. Note the real answers.
3. **Write the type**, using one of these:
   - the web wizard (Types > New type (wizard));
   - the YAML editor;
   - a file copied from the closest built-in type (see the table in the guide).

   Rules for the type:
   - quote the version (`version: '1.0.0'`);
   - give it `verified: false`;
   - add `sim.identity` matching `identify.match`;
   - label every item.
4. **Validate and test it in the simulator.** In the web client use Validate, then Test in
   simulator. From the CLI: `gpibctl type validate FILE` and `gpibctl type test FILE -v`.
   - Compare the commands sent with the manual. A pass only proves the type is consistent with
     itself; the simulator is built from it.
5. **Save it** with Save or `gpibctl type push FILE`. Try it as a simulated instrument (Simulate
   instrument, or `gpibctl sim TYPE`): check the page, the menu and the CLI `state`/`menu`.
6. **Try it on the real instrument:**
   - add the instance;
   - run the read-only Check (`gpibctl check ID`);
   - then try each setting one at a time, following the safety rules above.
7. **Change something?** Make a new version; published versions never change. Set
   `verified: true` only after everything was tried on the instrument.
8. **Make it built-in:**
   - add the file under `devices/types/`;
   - add the device notes and the manuals (rule 3);
   - add tests: `tests/test_typetest.py` checks that every built-in passes the simulator test,
     so add model-specific cases only for behaviour that matters;
   - update PROGRESS.md;
   - run the suite;
   - commit and deploy when asked.

## Build, test, run

From the repository root on Windows (Git Bash or PowerShell). The venv is `.venv` and has PyYAML.

- **Unit tests** (~100 s, about 90 tests; run them before every commit):
  ```
  cd tests && ../.venv/Scripts/python.exe -m unittest discover -s .
  ```
- **One test module:** `cd tests && ../.venv/Scripts/python.exe -m unittest test_typetest`.
- **Local simulated server** (web on 8190; the browser pane can open it):
  ```
  cd server && ../.venv/Scripts/python.exe -m gpibremote --backend sim --host 127.0.0.1 \
      --port 9100 --web-port 8190 --data-dir <scratch dir> --no-git
  ```
  - Run it in the background and stop it by its task or PID, never by process name.
  - It has a simulated bench on board 0 (E3631A at 5, 6632A at 6, 3457A at 22, and others) and
    the empty virtual board 9, where `sim TYPE` puts instruments.
- **CLI against it:** `.venv/Scripts/python.exe cli/gpibctl --host 127.0.0.1 --port 9100 ls`.
- **The Pi:** 192.168.1.157, user `pi` with an SSH key. TCP 9000; the web client is at
  http://192.168.1.157:8080/.
- **Deploy** (only when asked):
  ```
  ssh pi@192.168.1.157 'cd ~/GPIB-Remote && git pull -q && sudo ~/GPIB-Remote/deploy/install.sh'
  ```
  - The installer restarts the service; it takes ~25 s to listen again.
  - Open web pages reload by themselves when the web files change.
- **CI** (`.github/workflows/installer.yml`): tests on Python 3.11 and 3.13, builds the
  installer, installs it under systemd on a runner. Tags `v<version>` publish a release.

## Conventions

- **Files:** LF line endings (`.gitattributes`), ASCII in source and docs. In JavaScript, the
  existing UI strings use a few Unicode characters (an ellipsis, arrows); that is fine there.
- **Server:** Python 3.11 on the Pi, standard library plus PyYAML only. Packages are installed
  offline on the Pi (no ssl), so don't add dependencies without a very good reason.
- **CLI and API:** standard library only, Python 3.9+. They are zipped for download from the
  web client (`/download/gpibctl.zip`, the `CLI_FILES` list in `web.py`).
- **Web client:** plain ES modules, no build step, no frameworks. `h()` from `util.js` builds
  the DOM.
- **Writing style:** user-facing text and docs are plain and short.
- **Type files:**
  - one folder per type, one file per version;
  - published versions are immutable, so a fix is a new version;
  - `notes:` says what changed in each version.
- **Versioning:** bump `server/gpibremote/__init__.py` `__version__` for releases (it's 0.3.0).
- **Docs:** update the matching doc in the same change as the code. The links in the three
  guides are checked by `tests/test_typetest.py`, and every doc must render in the terminal
  within its width (`tests/test_docs.py`).

## Tips for working here

- **YAML pitfalls** (they have bitten this project):
  - In a flow mapping, a comma ends the value: `{label: 2-wire, offset compensated}` silently
    loses the rest. Quote labels with commas.
  - `on`, `off`, `yes`, `no`, `y`, `n` are booleans or special: quote them as keys and values
    (`'on': 'ON'`).
  - `1e38` is a string to PyYAML: write `1.0e+38`.
  - Versions must be quoted strings.
- **Unknown keys are ignored:** the validator does not reject unknown keys inside controls,
  readouts, actions, options or sim. A misspelt key does nothing. Check the format reference.
- **What the simulator can't catch:** it answers the type's own commands, so it can't tell you
  a command is wrong for the real instrument. The read-only Check on the real instrument, and
  comparing the commands sent with the manual, catch that.
- **Simulator answers:** numbers come back as `%+.8E`, bools as 1/0, enums as their token. A
  `parse` must handle those.
- **Writing files from Git Bash:**
  - A `"\n"` inside a heredoc becomes a real newline, which breaks Python strings.
  - Heredocs containing `'''` or unbalanced quotes can fail to parse.
  - Write a script file with the Write tool and run it, or use the Edit tool.
- **Control characters:** a control character once slipped into a Python regex replacement
  (`r"\3"` written through a script as the byte `\x03`). After writing files through scripts,
  scan them for non-ASCII and control characters.
- **Browser checks:**
  - Use the in-app browser on the local sim server.
  - The pane is narrow, so emulate 1280x900 for layout checks, then reset it.
  - `javascript_tool` can import modules (`await import('/js/wizard.js?x=' + Date.now())`) to
    test pure functions against the server's ops.
- **No Node.js on this PC:** JavaScript is checked in the browser only.
- **CLI output in tests:** `Context(lambda: bench, out=io.StringIO())` and
  `run(ctx, build_parser(with_connection=False).parse_args([...]))`.
  `ServerError` takes a dict (`{"code": ..., "msg": ...}`), not a string.
- **Test helper:** `tests/test_phase1.py` `Stack(data_dir, sim_board=9)` runs a whole server
  in a thread with a simulated bench. `stack.sim(pad)` is the simulated instrument, with `.log`
  (commands received) and `.state`.
