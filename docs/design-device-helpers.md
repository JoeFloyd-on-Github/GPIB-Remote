# Design: device helpers (user-supplied Python encoders and decoders)

Status: **implemented** (2026-11-28, revision 2). The sandbox spike (step 0) passed on the Pi
(section 5.6); the open questions were settled with the proposed answers (section 11). Where the
code differs from the proposal, this document has been updated. The user-facing description is
in `device-type-format.md` (Helpers).

Revision 2 follows the owner's decisions:
- users can supply helpers as part of a new device type, from the web wizard (and the CLI);
- uploaded code runs in the most lightweight sandbox that is safe on the Pi; containers only if
  they are easy there (they aren't, see section 5);
- the helper language doesn't have to match the server's Python, and MicroPython is a good
  candidate.

## 1. The problem

Device types describe instruments in YAML, and the built-in features cover most of what manuals
ask for:
- `format`, `token` and `values` for sending a value;
- `parse` for reading an answer;
- `cases`, `bits`, `infer`, `readback` and `decode` for status registers and bytes.

Some fields don't map onto those:
- **Several fields packed into one answer, with rules between them.** The HP 3455A's four `B`
  status characters mix character codes, active-low bit groups and a set-high bit. Case lists
  silently decode a garbled answer to a wrong setting, and the simulator can't build the answer,
  so the type test skips those read-backs.
- **Encodings with arithmetic:** BCD, checksums, fixed-digit mantissa/exponent formats, masks
  built from named flags (the 6632A's `UNMASK`), values scaled by another setting.
- **Values that need more than one source,** or a consistency check before they are shown.

## 2. The idea

A device type may come with a **helper module**: small Python functions called at a few fixed
**slots** where the server encodes or decodes a value.

The YAML still declares everything else:
- every control, readout and action, with its kind, options, limits and labels;
- the commands and queries;
- the menu, roles, polling and confirmations.

Helpers turn values into text and text into values, nothing more. They never reach the bus,
never choose commands, and can't widen a limit or skip a confirmation.

**When to use one** (for the format reference and CLAUDE.md):
- Only when no built-in key can express the field, or the built-in form can't check the data
  well enough to be safe.
- Never for command sequences, timing, polling, waits, bus access, state machines, labels, units
  or limits.
- If several instruments need the same helper, it should become a built-in format feature
  instead.

## 3. Slots (unchanged from revision 1)

| Slot | YAML | Function | Replaces |
|---|---|---|---|
| 1. Encode a setting | control `encode: {helper: fn, inverse: fn2}` | `fn(value, ctx) -> str` | `format` / `token` / `values` |
| 2. Parse an answer | control or readout `parse: {helper: fn}` | `fn(text, ctx) -> value` | built-in `parse` |
| 3. Fields from a reading | readout `fields: {helper: fn}` | `fn(value, ctx) -> {name: value}` | `cases` lists |
| 4. Simulator answer | `sim.readouts.<name>: {helper: fn}` | `fn(state, ctx) -> str` | `value` / `follows` |

- **Slot 1 needs an inverse** (text -> value). The simulator uses it to understand a set
  command, and the type test round-trips every test value.
- **Slot 3:** the source readout keeps its raw value (shown and logged). Fields are computed
  once per reading and cached. Consumers name one: `readback: {readout: setup, field: range}`,
  `infer: {..., field: output_on}`, `decode: {..., field: mode}`. The consumer's kind and
  options check the result.
- **`ctx`** is plain data passed with each call:
  - `params`: from the YAML;
  - `channel`: name and attributes;
  - `settings`: the cached values of the controls the slot lists in `needs: [range]`;
  - `type_ref`.

  The helper can't ask the server for anything; it gets only what the call carries.

## 4. A helper module is part of a type version

- **Files:** a type version may have one helper module stored next to its YAML:
  `types/<type>/<version>.yaml` and `types/<type>/<version>.helpers.py`. This is the same in
  `devices/types/` for built-ins and in the server's data directory for uploaded types.
- **Hash:** the type's hash covers both files.
- **Immutable:** a published version is immutable, helpers included. A change is a new version,
  so a type never changes behaviour under an instrument.
- **YAML:** says `helpers: {api: 1}` and names the functions in the slots.
- **No sharing:** there is no sharing between types in the first version. Copying a module into
  a new type is how it is reused.
- **Protocol:**
  - `types.put`, `types.validate` and `types.test` take `helpers` (the module source) next to
    `yaml`;
  - `types.get` returns it (`format: both`);
  - `types.history` covers it.
- **Size:** a module is limited to 64 KB of source.
- **Audit:** the upload is recorded (who, when, hash).

## 5. How uploaded code is run

### What the Pi offers

Checked on the Pi on 2026-11-28 (kernel 4.1.18, Raspbian 8, armv7, 925 MB):

| Mechanism | Available? | Notes |
|---|---|---|
| Docker / containers | No | Not installed. Docker's armv7 packages for Jessie are long unsupported, and it needs overlay and cgroup setup on a 2016 kernel. Not "minimal effort". |
| User namespaces (rootless containers, bubblewrap) | No | `CONFIG_USER_NS` is not set. |
| seccomp filter (syscall allow-lists, firejail, systemd `SystemCallFilter`) | No | `CONFIG_SECCOMP_FILTER` is not set. |
| **seccomp strict mode** | **Yes** | `CONFIG_SECCOMP=y`. After `prctl(PR_SET_SECCOMP, SECCOMP_MODE_STRICT)` a process may only `read` and `write` its open file descriptors, and exit. Any other system call kills it. |
| Net, PID, IPC namespaces; cgroups (memcg) | Yes, as root | The server runs unprivileged, so not used in the first version (section 5.4). |
| rlimits (`setrlimit`) | Yes | CPU time, address space, file size, open files, processes. |

So: **no container.** The sandbox is a separate process with strict seccomp, running a cut-down
MicroPython, under rlimits. Strict seccomp is the strongest mechanism the kernel has, and it
suits helpers exactly, because a helper needs nothing but computation and its stdin/stdout.

### 5.1 The helper runtime: MicroPython

**MicroPython** (unix port) is the runtime:
- **Small and quick:** about 300-400 KB, starting in milliseconds on a Pi 2.
- **No dynamic memory growth:** it runs from a fixed heap allocated at start (`-X heapsize`), so
  after start-up it needs no system calls except `read` and `write`. That is exactly what strict
  seccomp allows.

**The build:** a custom unix variant, `gpibhelper`:
- **Kept:** the language, `math`, `struct`, `re`, `json`, `binascii`, `collections` and
  `sys.stdin`/`sys.stdout`.
- **Removed at build time:**
  - file I/O and `open`;
  - `os`, `socket`, `select`, `ffi`, `termios`, `time`, `_thread`;
  - importing from the filesystem (`MICROPY_ENABLE_EXTERNAL_IMPORT 0`);
  - the REPL.
- **Added:** a tiny C module, `_sandbox.enter()`, added with MicroPython's standard
  `USER_C_MODULES` mechanism, not a fork. It switches strict seccomp on.
- **Frozen in:** a runner script, which:
  1. starts;
  2. calls `_sandbox.enter()` **before any uploaded code is read**;
  3. then reads requests from stdin and answers on stdout, one JSON line each.

**The helper language is MicroPython's.** Helpers use the subset that also runs in CPython 3
(the same syntax, `math`, `struct`, `re`), so they can be tried on a PC. The differences that
matter (MicroPython's `re` has no lookbehind; some `str` methods are missing) go into the format
reference.

### 5.2 The layers

| Layer | Protects against |
|---|---|
| Strict seccomp, entered before untrusted code loads | Everything outside computation: no files, network, processes, GPIB, clock, `exec`, `mmap`. A bug or escape in MicroPython still can't make a system call. Any attempt kills the process. |
| MicroPython built without I/O modules | Mistakes and obvious misuse, with a clear error ("no module named os") instead of a kill. |
| Spawned with `close_fds`, an empty environment, cwd `/`, only stdin/stdout/stderr open | Inherited file descriptors (the server's sockets, the GPIB device) being reachable through `read`/`write`. |
| rlimits: `RLIMIT_CPU` 10 s per worker (recycled after 1,000 calls), `RLIMIT_AS` 32 MB, `RLIMIT_STACK` 1 MB, `RLIMIT_FSIZE` 0, `RLIMIT_NOFILE` 4, `RLIMIT_NPROC` 0, `RLIMIT_CORE` 0 | Runaway CPU and memory, and files and processes in the instant before seccomp is entered. |
| Fixed MicroPython heap (`-X heapsize=512K`) | Memory use; an allocation beyond it is a `MemoryError` inside the sandbox. |
| Supervisor in the server: a per-call deadline (200 ms, `helpers.call_timeout`), kill and restart, back-off, disable after repeated failures | Hangs, infinite loops, and crash loops. |
| Results are untrusted data (section 6) | A helper returning something harmful: a command with a terminator in it, or a value outside the control's options. |

### 5.3 The supervisor (in the server)

- **One worker per type version in use,** started on first use. Workers run on the Pi's other
  cores while the event loop waits on their pipes. They are limited to 8 at once, with the least
  recently used stopped first.
- **Startup:** the worker is sent its module source and the type's params once. It compiles the
  module and runs the module's `EXAMPLES` (section 7) before it is used.
- **Calls:** `{"id", "fn", "args", "ctx"}` -> `{"id", "ok", "value" | "error"}`. Values are JSON
  (numbers, strings, bools, lists, dicts), so bytes are passed as Latin-1 text.
- **Failures:**
  - A call that misses its deadline, or a worker that dies (a seccomp kill, an rlimit), is
    reported as `helper_error`. The worker is restarted after a growing pause.
  - After 5 failures in a minute the helper is disabled until the type is reloaded. Its values
    are unknown, and the reason is shown on the instrument page.
- **Cost:** measured at 0.6-0.9 ms per call on the Pi (section 5.6). Fields are
  computed once per reading, and readings come at most a few per second, so this is small.
- **Without the sandbox** (Windows and macOS development, where there is no strict seccomp):
  - the server runs helpers with CPython in a plain subprocess, marked "not sandboxed";
  - it then refuses uploaded helpers unless the config says `helpers: {allow_unsandboxed: true}`;
  - built-in helpers still run.

  The Pi and CI always use the sandbox.

### 5.4 Possible later hardening (not needed for the first version)

- A dedicated system user and a separate systemd service hosting the workers (PrivateNetwork,
  ReadOnlyDirectories).
- Net/PID namespaces and memcg, which need root, so they would go through that service.

Strict seccomp already blocks what these would block, so they would only add depth.

### 5.5 Getting MicroPython onto the Pi

Option A (preferred): **CI builds a static armv7 binary.**
- GitHub Actions cross-compiles the `gpibhelper` variant with an `arm-linux-gnueabihf` static
  toolchain, plus an x86_64 one for CI's own tests.
- The installer ships the binary in `/opt/gpibremote/helper/`.
- Nothing is built on the Pi, and the owner has no extra build step.

Option B: **build on the Pi** with its gcc 4.9.2 (as Python 3.11 was), if the cross build has
problems.

For development on Windows: MicroPython has a Windows port with a Visual Studio project. It can
be used to try helpers locally, unsandboxed.

The spike used option B: MicroPython v1.29.0 builds on the Pi with gcc 4.9.2 in a few minutes,
using the server's venv Python (3.11) for the build scripts. **The first version ships option B:**
`deploy/build-helper-runtime.sh` clones (or unpacks) MicroPython, builds the variant in
`deploy/helper-runtime/`, checks the sandbox and installs `/opt/gpibremote/helper/gpibhelper`.
Option A remains the tidier way to ship it later.

### 5.6 Spike results (Pi, 2026-11-28)

The spike's harness stood in for the supervisor: it started each worker with the rlimits of the
first draft (CPU 2 s, 16 MB), an empty environment, cwd `/` and only fds 0-2, and used a 100 ms
deadline per call. Its escape tests are now `SandboxTest` in `tests/test_helpers.py` (run against
a built runtime with `GPIBREMOTE_HELPER_RUNTIME`); the variant and `_sandbox` module are in
`deploy/helper-runtime/`.

**The build:**
- The interpreter is 203 KB.
- Its modules are `json`, `re`, `struct`, `math`, `cmath`, `binascii`, `collections`, `array`,
  `io`, `gc`, `micropython` and `_sandbox`.
- `uctypes` (raw memory access) was in the first build and has been removed.
- **`open` and `execfile` are still built in,** because the unix port always includes its
  filesystem layer. They can't be removed by configuration, so seccomp is what stops them, and
  it does (below).

**The sandbox is on:** `/proc/<pid>/status` shows `Seccomp: 1` for every worker.

**Escape and failure tests:** all 18 behaved as intended, and the server was unaffected.

| Attempt | Result |
|---|---|
| `open('/etc/passwd')`, `execfile(...)` | Worker killed by the kernel (SIGKILL) |
| A raw system call (`getpid`, through a test hook) | Killed (SIGKILL) |
| `import os` / `socket` / `ffi` / `time` / `uctypes` | `ImportError`; the worker stays up |
| An infinite loop | Supervisor deadline (100 ms); worker killed |
| The same loop with no supervisor deadline | `RLIMIT_CPU` kills it at 2.0 s |
| `bytearray(10**8)`; a list grown forever | `MemoryError` inside the 512 KB heap; the worker stays up |
| Unbounded recursion | `RuntimeError: maximum recursion depth exceeded` |
| A helper writing to `sys.stdout` itself | Protocol error (not a JSON answer); worker killed |
| Results of 200 KB, or nested ones | Refused: "result larger than 4096 bytes"; a 4,000-character result passes |
| A syntax error in the module | Reported at load, with the message |

**Costs:**

| Measure | Result |
|---|---|
| Worker start, including loading a small module | 20-30 ms |
| Loading a 60 KB module | 135 ms (once per worker) |
| Call round trip, 3455A-style decode | 0.6-0.9 ms |
| Memory per worker | 3 MB virtual; 0.5 MB resident at start, 1.6 MB after 2,000 calls |

**What the spike changed in the design:**
- **Framing.** MicroPython's `readline` reads one byte per system call, which made a 60 KB module
  take 295 ms to arrive. The module is now sent length-prefixed (`<bytes>\n<json>`) and read in
  bulk. Calls and answers stay JSON lines, since they are small.
- **Result size.** MicroPython's `json.dumps` costs about 4 us per character (200 KB took
  0.8 s). The runner therefore refuses any result over 4 KB before serializing it. Helper
  results are small by design (an encoded command is at most 256 characters).
- **`print`.** A helper's `print` is captured, at most 50 lines per call, and returned with the
  answer for the type author to see. It never reaches the protocol stream. Writing to
  `sys.stdout` directly corrupts the stream, so the supervisor kills that worker.
- **Leaving.** Strict mode forbids `exit_group`, which libc's `exit()` uses, so the runner
  leaves with the plain `exit` call. A worker killed for any other reason exits with SIGKILL,
  which the supervisor reports as a failure.
- **`_sandbox` is importable by helpers.** That is harmless: in production it will only have
  `enter()` (already on) and `exit()`. The spike's `probe()` won't be built.
- **Not frozen.** The runner (`server/gpibremote/helper_runner.py`) is passed with `-c`, so
  the worker needs no file on disk and the binary doesn't change when the runner does.
- **Deadline and limits.** The server uses 200 ms per call (100 ms left too little margin for a
  worker the scheduler is slow to run on a busy Pi), and recycles each worker after 1,000 calls,
  because `RLIMIT_CPU` counts the worker's whole life; it is 10 s for that reason.

## 6. Treating helper results as untrusted

- **Limits first:** the server checks kind, options and `min`/`max` before calling an encoder.
- **Encoder output:**
  - must be printable ASCII;
  - must not contain the write termination, the EOS character, `\r` or `\n`;
  - at most 256 characters;
  - must match the slot's `pattern` if one is given (`pattern: '^[0-9]{4}$'`).

  Anything else refuses the set (`rejected`, with the reason) before the bus is touched.
- **Parser and field output:** checked by the consumer's kind and options. A value that doesn't
  fit gives `bad_response`, and the value stays unknown; it is never guessed.
- **Helper errors:** a helper's own `HelperError("byte 2 has two bits low")` reaches the user as
  the message. Other exceptions are `helper_error` with MicroPython's traceback (shown to the
  type's author, logged on the server).
- **Helpers never see:**
  - other types or instances;
  - the server's configuration, or the bus;
  - the cached settings they didn't declare in `needs`.

## 7. The helper module contract

```python
"""HP 3455A: the B (binary program) status bytes. See docs/devices/hp-3455a/README.md."""

HELPER_API = 1

class HelperError(Exception):        # provided by the runner; shown here for clarity
    pass

RANGE = {62: "0.1", 61: "1", 59: "10", 55: "100", 47: "1000", 95: "10000"}

def decode_setup(text, ctx):
    """Slot 3. Four status characters -> the meter's settings (Table 3-5 and the bench notes)."""
    if len(text) != 4:
        raise HelperError("expected 4 status characters, got %r" % text)
    b1, b2, b3, b4 = [ord(c) for c in text]
    low = [bit for bit in (0, 1, 2) if not b2 & (1 << bit)]
    if len(low) != 1:
        raise HelperError("byte 2 (%d): %d trigger bits low, expected 1" % (b2, len(low)))
    ...

def encode_setup(state, ctx):
    """Slot 4. The simulator's answer to B for its settings (the inverse of decode_setup)."""
    ...

SLOTS = {"decode_setup": ("fields", ["math", "trigger", "high_res", "autocal", "range",
                                     "range_shown", "function"]),
         "encode_setup": ("sim", None)}

EXAMPLES = [   # real answers from the bench unit where possible
    ("decode_setup", ";N=>", {"math": "OFF", "trigger": "INT", "high_res": False, "autocal": True,
                              "range": "AUTO", "range_shown": "1", "function": "DCV"}),
    ("decode_setup", ";L=>", HelperError),      # two trigger bits low: garbled
]
```

**Required in every module:**
- `HELPER_API`;
- `SLOTS`, declaring which function serves which slot and, for slot 3, its field names. The
  validator checks the YAML against it;
- `EXAMPLES`, at least one per function. They are run at upload, at worker start and in the type
  test, and a module whose examples fail is refused.

**Plain functions only:** no decorators or imports from the server, so a module runs unchanged
in the sandbox and in CPython.

## 8. Clients

Both clients in the same change (CLAUDE.md rule 2).

### Web wizard

A new step, **7. Helpers (optional)**, placed before "Check and save":
- **Starting the module:** a switch "This type has a helper module", with a short "when to use
  one" and links to the docs. Then a table of the functions the type names, a code editor (a
  monospace textarea: Tab and Shift+Tab indent, Enter keeps the indentation, the caret's line and
  column are shown), **Upload .py**, **Insert stubs** and **Download .py**.

  The stubs are generated from the slots chosen in the control and readout cards, with
  `SLOTS`, docstrings and an empty `EXAMPLES` filled in.
- **In the control and readout cards** (while helpers are on): controls get an encode helper,
  its inverse, a token pattern and "Read back from" a readout's field; readouts get "a helper
  function" as a parse choice, a fields helper and a simulator helper. Function names are typed;
  the finish step lists any the module doesn't define.
- **Run examples** sends the source to the server (`helpers.test`) and shows each example's
  result, and the error or traceback, from the real sandbox.
- **The last step:** Test in simulator and Save send the helper with the YAML. The preview shows
  both files, and Download gives both.

### Web type page and YAML editor

- **The type page** shows the helper source read-only, with its hash.
- **The YAML editor** shows the helper module below the YAML (edit, upload, insert stubs, run
  examples), or an "Add a helper module" button; validate, test and save send both.
  `types.validate` returns the slots the YAML names, even when it doesn't validate, for Insert
  stubs.
- **The instrument page** shows a banner listing the readings the helper couldn't decode (the
  settings read back from them keep their last value), updated by the `helper_error` event.

### CLI and API

- **Files:** `type validate FILE`, `type test FILE` and `type push FILE` pick up
  `FILE.helpers.py`, or `--helpers PATH`.
- **Reading:** `type yaml TYPE --helpers -o DIR` writes both files, and `type show` lists the
  helper functions.
- **Running examples:** `gpibctl helpers test FILE.helpers.py` runs them in the server's
  sandbox.
- **API:** `Bench.test_type(source, helpers=...)`, `push_type(..., helpers=...)` and
  `test_helpers(source)`.

### Docs

- **The format reference:** a "Helpers" section covering the slots, contract, language subset,
  limits and validator messages.
- **adding-a-device.md:** "When the YAML can't express it".
- **simulation-and-testing.md:** how helpers are tested.
- **Other pages:** protocol.md and api.md; CLAUDE.md rule 1 amended (helpers are the only
  device-specific code, only in these slots, always sandboxed when uploaded); PROGRESS.md.

## 9. Test device: the HP 3455A (`hp.3455a` 1.1.0)

**Why the 3455A:**
- **It needs a helper.** Its `B` status characters are the most packed status on the bench, and
  1.0.0's case lists decode a garbled answer silently and can't let the simulator build the
  answer.
- **It is safe.** The bench trial only needs the read-only `B` query (the SRQ it raises is
  cleared by the existing serial poll). No outputs, no ohms.
- **It can be checked exactly.**
  - 1.0.0's case lists are an independent decoder. A unit test compares the helper with them over
    every valid combination of settings (5 functions x 7 ranges x 3 triggers x 2 x 2 x 3 math =
    1260), each built by `encode_setup`.
  - Garbled answers (wrong length, two bits low, no bit low) must give an error.
  - The bench answers in the device notes (`;N=>`, `;F=>`, `>C=>`) are the EXAMPLES.
- **It is on the bench:** address 1, instance `dmm1`.

**How it is tested end to end, the way a user would:**
1. Build `hp.3455a` 1.1.0 **in the web wizard** from 1.0.0's settings, **upload
   `hp_3455a.helpers.py`** on the Helpers step, run its examples in the Pi's sandbox, test it in
   the simulator (the read-backs now pass instead of being skipped), and save it.
2. The same with the CLI: `type test` and `type push` of the file pair.
3. **Sandbox tests** on the Pi and in CI. Each of these must kill or refuse the worker without
   affecting the server:
   - helpers that try `open`, `import os`, `socket`, `__import__`;
   - an infinite loop and a memory bomb;
   - a raw system call attempt;
   - output with `\n` in an encoded command.
4. **Bench trial** (read only, with your OK):
   1. switch `dmm1` to 1.1.0 and run `gpibctl check dmm1 --settings-only`;
   2. compare with the front panel;
   3. change trigger and high resolution on the front panel and read again;
   4. return the meter to local.
5. Make it built-in: the file pair in `devices/types/hp.3455a/`, device notes, the comparison
   test.

**Not covered by the 3455A:** slot 1 (encoding a setting), since its commands are plain codes.
Slot 1 is covered by a test module, and the 6632A's `UNMASK` flags would be the first real use.

## 10. Implementation steps (after approval)

0. **Done (section 5.6).** **Spike: prove the sandbox on the Pi before anything else.** Build the `gpibhelper`
   MicroPython (cross-compiled in CI, or on the Pi), then:
   - run the runner under strict seccomp;
   - check that a request loop works and that the escapes in section 9 step 3 are killed or
     refused;
   - measure start-up time, per-call latency and memory.

   If strict seccomp turns out to be unworkable with MicroPython (for example, if it needs a
   system call after start-up), fall back to rlimits and the cut-down build, and report that
   before going on.
1. **Server:** the supervisor and worker protocol; the dev-mode CPython runner; config
   (`helpers.allow_unsandboxed`, limits).
2. **Validator:** `helpers`, the slots, `SLOTS`, `field:` on consumers; type storage and hash of
   the file pair; `types.put/validate/test/get/history` with helpers.
3. **Runtime:** the slots on the set, get and readout paths; field caching; the checks of
   section 6.
4. **Simulator and type test:** slots 1, 2 and 4, EXAMPLES and round trips.
5. **Installer and CI:** build and ship the MicroPython binary; sandbox tests in CI.
6. **Clients:** the wizard Helpers step and slot options, the editor tab, the type page, the
   instrument page errors; CLI and API.
7. **`hp.3455a` 1.1.0 and its helper:** the 1260-combination comparison; device notes; docs.
8. **Checks:** the full suite; a local server and browser run; deploy (when you say); the
   wizard upload on the Pi; the bench trial with your OK.

## 11. Open questions (settled: the proposed answers were taken)

The decisions: uploads allowed for everyone, with the audit log and `helpers.uploads` to switch
them off; built-in helpers run in the sandbox when the runtime is there, else in CPython; the
runtime is built on the Pi with `deploy/build-helper-runtime.sh`; the editor is a plain textarea.

1. **Who may upload helpers?** Everyone on the LAN can already push types. Is the sandbox
   enough, or should helper uploads need a server setting (`helpers.uploads: true`), or be
   limited to certain users? Proposed: allowed for everyone, with the sandbox and the audit log,
   and a setting to switch uploads off.
2. **Built-in helpers:** should they run in the sandbox too? Proposed: yes, one path for all,
   so built-ins are tested the way uploads run.
3. **MicroPython build:** CI cross-compile (preferred) or build on the Pi?
4. **The wizard's code editor:** a plain textarea with line numbers and tab handling (no build
   step, no library) is proposed. A full editor (CodeMirror) would need vendoring a library into
   `web/`.
