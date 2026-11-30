"""gpibctl commands. Each handler takes (ctx, args); output goes to ctx.out.

The same parser serves one-shot use (`gpibctl set ...`) and the interactive shell, where one
connection is kept so a control lock lasts until you release it or leave.

Everything goes through the test-script API (gpibctl.api, docs/api.md): `ctx.bench` is a
Bench, instruments are Device handles. What the CLI can do, a script can do the same way.
"""

import argparse
import json
import sys
import time

from . import ServerError, fmt

EPILOG = """examples:
  gpibctl ls                                   instruments, their types and lock state
  gpibctl state bench-psu                      every setting and reading
  gpibctl set bench-psu P6V.voltage 5          change a setting (refused if someone else holds the lock)
  gpibctl get bench-psu P6V.v_meas             read a measurement now
  gpibctl watch bench-psu                      live readings and changes (Ctrl-C to stop)
  gpibctl menu bench-psu                       menu-driven control, with the lock
  gpibctl shell                                interactive session (keeps locks)
  gpibctl type show agilent.e3631a             what a type offers
  gpibctl inst create psu2 hp.6632a@1.0.0 6    add an instrument
  gpibctl query 5 "*IDN?"                      raw GPIB
  gpibctl docs adding                          how to add a new instrument (gpibctl docs lists the guides)
"""


class Context:
    """The CLI's connection: `bench` (a gpibctl.api.Bench, opened on first use) plus where
    output goes and where answers come from."""

    def __init__(self, connect, out=None, inp=None, interactive=False):
        self._connect = connect
        self._bench = None
        self.out = out or sys.stdout
        self.inp = inp or input
        self.interactive = interactive

    @property
    def bench(self):
        if self._bench is None:
            self._bench = self._connect()
        return self._bench

    def dev(self, iid):
        return self.bench.device(iid)

    def say(self, *parts):
        print(*parts, file=self.out)

    def model(self, ref):
        return self.bench.type_model(ref)

    def instance_model(self, iid):
        st = self.dev(iid).snapshot()
        return st, self.model(st["type"])

    def notices(self):
        """Print lock/status notices that arrived between commands; drop the rest."""
        if self._bench is None:
            return
        for ev in self._bench.events():
            kind = ev.get("event")
            if kind == "lock_broken":
                self.say("!! your lock on %s was broken by %s: %s" % (ev["instance"], ev["by"], ev.get("reason", "")))
            elif kind == "lock_expired":
                self.say("!! your lock on %s expired (idle)" % ev["instance"])
            elif kind == "status" and ev.get("online") is False:
                self.say("!! %s is not responding: %s" % (ev["instance"], ev.get("error")))
            elif kind == "restored":
                self.say("!! %s came back; the server reapplied: %s" % (ev["instance"], ", ".join(ev.get("keys") or [])))

    def close(self):
        if self._bench is not None:
            self._bench.close()
            self._bench = None


# -- server and listing ---------------------------------------------------------------------
def cmd_info(ctx, a):
    info = ctx.bench.info()
    ctx.say("server %s, protocol %s, up %s" % (info["version"], info["protocol"], fmt.age(time.time() - info["uptime"]).replace(" ago", "")))
    for b in info["boards"]:
        ctx.say("  board %d: %s" % (b["board"], b["backend"]))
    for s in info.get("sessions", []):
        ctx.say("  session #%d %s %s" % (s["id"], s["who"], s["peer"]))


def cmd_ls(ctx, a):
    rows = []
    for i in ctx.bench.instances():
        ad = i["address"]
        addr = "%d:%d" % (ad["board"], ad["pad"]) + (":%d" % ad["sad"] if ad["sad"] else "")
        online = {True: "online", False: "OFFLINE", None: "-"}[i["online"]]
        rows.append([i["id"], i["type"], addr, online, fmt.lock_text(i["lock"]), i["name"]])
    ctx.say(fmt.table(rows, ["INSTANCE", "TYPE", "ADDR", "STATUS", "LOCK", "NAME"]) if rows else "no instances")


def cmd_types(ctx, a):
    rows = [[t["type"], ", ".join(t["versions"]), "yes" if t["verified"] else "no",
             ("built-in" if t["builtin"] else "added") + (" +helpers" if t.get("helpers") else ""), t["title"]]
            for t in ctx.bench.types()]
    ctx.say(fmt.table(rows, ["TYPE", "VERSIONS", "VERIFIED", "SOURCE", "TITLE"]))


def cmd_type_show(ctx, a):
    m = ctx.model(a.type)
    ctx.say("%s  %s%s" % (m["ref"], m["title"], "" if m["verified"] else "  (not verified on hardware)"))
    if m.get("description"):
        ctx.say("  " + " ".join(m["description"].split()))
    if m["channels"]:
        ctx.say("channels: " + ", ".join("%s (%s)" % (k, v.get("label", k)) for k, v in m["channels"].items()))
    rows = []
    for name, d in m["controls"].items():
        kind = d.get("kind")
        if kind == "enum":
            kind = "enum: " + "|".join(d.get("options") or {})
        rng = fmt.range_text(m, d, next(iter(m["channels"]), None)) if d.get("kind") == "number" else ""
        if d.get("get"):
            how = ""
        elif d.get("readback"):
            how = "read from " + d["readback"]["readout"]
        elif d.get("infer"):
            how = "inferred from " + d["infer"]["readout"]
        else:
            how = "set-only"
        rows.append(["control", ("<ch>." if d.get("per_channel") else "") + name, kind, rng, how, d.get("label", "")])
    for name, d in m["readouts"].items():
        if d.get("decode"):
            how = "from " + d["decode"]["readout"]
        elif d.get("accuracy"):
            how = "uncertainty of " + d["accuracy"]["readout"]
        elif d.get("unless"):
            how = "not while " + ", ".join("%s %s" % (c, "/".join(map(str, v))) for c, v in d["unless"].items())
        elif d.get("only"):
            how = "only while " + ", ".join("%s %s" % (c, "/".join(map(str, v))) for c, v in d["only"].items())
        else:
            how = ""
        if d.get("add"):
            how = (how + "; " if how else "") + "plus " + d["add"]["query"]
        if d.get("overload"):
            how = (how + "; " if how else "") + "OVLD at %g" % d["overload"]
        kind = d.get("unit", "") or ({"list": "list", "bool": "bool", "text": "text"}.get(d["parse"], "") if isinstance(d.get("parse"), str)
                                       else "helper" if "helper" in (d.get("parse") or {}) else "")
        rows.append(["readout", ("<ch>." if d.get("per_channel") else "") + name, kind,
                     ("poll %s" % d["poll"]) if d.get("poll") else "", how, d.get("label", "")])
    for name, d in m["actions"].items():
        rows.append(["action", name, "", "", "confirm" if d.get("confirm") else "", d.get("label", "")])
    if rows:
        ctx.say(fmt.table(rows, ["", "KEY", "KIND/UNIT", "RANGE", "", "LABEL"]))
    if m.get("restore"):
        ctx.say("settings sent through the server are reapplied when the instrument comes back (restore)")
    if m.get("display"):
        ctx.say("display: %s (drawn by the web client; `get --full` prints traces)" % m["display"].get("kind"))
    if m.get("helpers"):
        h = m["helpers"]
        ctx.say("helpers %s: %s" % (h["hash"], ", ".join(
            "%s (%s)" % (fn, (h.get("slots") or {}).get(fn, ["?"])[0]) for fn in h.get("functions") or ())))


def cmd_type_yaml(ctx, a):
    text = ctx.bench.type_yaml(a.type)
    helpers = ctx.bench.type_helpers(a.type) if a.helpers else None
    if a.output:
        with open(a.output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        ctx.say("saved %s" % a.output)
        if helpers:
            hp = _helpers_path(a.output)
            with open(hp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(helpers)
            ctx.say("saved %s" % hp)
        elif a.helpers:
            ctx.say("(the type has no helper module)")
    else:
        ctx.out.write(text)
        if helpers:
            ctx.out.write("\n# ---- helper module (save as <version>.helpers.py) ----\n" + helpers)


def _read_file(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _helpers_path(yaml_path):
    """1.1.0.yaml -> 1.1.0.helpers.py: where a type file's helper module is kept."""
    import os
    base = yaml_path[:-5] if yaml_path.endswith(".yaml") else os.path.splitext(yaml_path)[0]
    return base + ".helpers.py"


def _type_files(ctx, path, helpers_arg=None):
    """A type file and its helper module (--helpers, or FILE.helpers.py next to it, if present)."""
    import os
    text = _read_file(path)
    hp = helpers_arg or _helpers_path(path)
    if helpers_arg or os.path.exists(hp):
        ctx.say("with helper module %s" % hp)
        return text, _read_file(hp)
    return text, None


def _say_helpers(ctx, h):
    if h:
        bad = [x for x in h.get("examples") or () if not x.get("ok")]
        ctx.say("helpers %s: %s; %d examples%s; %s" % (
            h.get("hash", ""), ", ".join(h.get("functions") or ()), len(h.get("examples") or ()),
            " (%d FAIL)" % len(bad) if bad else " pass", "sandboxed" if h.get("sandboxed") else "NOT sandboxed"))


def cmd_type_validate(ctx, a):
    text, helpers = _type_files(ctx, a.file, a.helpers)
    r = ctx.bench.validate_type(text, helpers)
    if r["valid"]:
        ctx.say("valid: %s%s" % (r["ref"], " (this version already exists on the server)" if r["exists"] else ""))
        _say_helpers(ctx, r.get("helpers"))
    else:
        ctx.say("invalid:")
        for e in r["errors"]:
            ctx.say("  " + e)
        return 1


def cmd_type_push(ctx, a):
    text, helpers = _type_files(ctx, a.file, a.helpers)
    r = ctx.bench.push_type(text, a.message, helpers)
    ctx.say("%s %s" % ("added" if r["added"] else "unchanged (identical version already stored):", r["ref"]))


def cmd_helpers_test(ctx, a):
    r = ctx.bench.test_helpers(_read_file(a.file))
    if r.get("error"):
        err = r["error"]
        ctx.say("the module doesn't load: %s: %s" % (err.get("type"), err.get("msg")))
        if err.get("tb"):
            ctx.say(err["tb"].rstrip())
        return 1
    ctx.say("HELPER_API %s; functions: %s; %s" % (r.get("api"), ", ".join(r.get("functions") or ()),
                                                   "sandboxed" if r.get("sandboxed") else "NOT sandboxed"))
    for fn, slot in sorted((r.get("slots") or {}).items()) if isinstance(r.get("slots"), dict) else ():
        ctx.say("  slot %-8s %s%s" % (slot[0], fn, "  fields: " + ", ".join(slot[1]) if slot[0] == "fields" and slot[1] else ""))
    for x in r.get("examples") or ():
        ctx.say("%s EXAMPLES[%d] %s%s" % ("ok  " if x["ok"] else "FAIL", x["i"], x.get("fn"),
                                          ": " + x["detail"] if x.get("detail") else ""))
    n = len(r.get("examples") or ())
    ctx.say("%d of %d examples pass" % (sum(1 for x in r.get("examples") or () if x["ok"]), n))
    return 0 if r.get("ok") and n else 1


def print_report(ctx, r, verbose=False):
    """A types.test / dev.check report: one line per check, then a summary."""
    if r.get("valid") is False:
        ctx.say("invalid:")
        for e in r["errors"]:
            ctx.say("  " + e)
        return 1
    mark = {True: "ok  ", False: "FAIL", None: "skip"}
    for c in r["checks"]:
        if c["ok"] is True and not verbose:
            continue
        ctx.say("%s %-12s %-28s %s" % (mark[c["ok"]], c["what"], c["key"], c["detail"]))
        if verbose or c["ok"] is False:
            for cmd in c.get("commands") or ():
                ctx.say("       > %s" % cmd)
    ctx.say("%s: %d passed, %d failed, %d skipped (%.2f s)%s" % (
        r.get("ref") or r.get("instance"), r["passed"], r["failed"], r["skipped"], r.get("seconds", 0),
        "" if verbose else "  (-v lists the passed checks and their commands)"))
    return 0 if r["ok"] else 1


def cmd_type_test(ctx, a):
    import os
    if os.path.exists(a.source):
        src, helpers = _type_files(ctx, a.source, a.helpers)
    else:
        src, helpers = a.source, None
    return print_report(ctx, ctx.bench.test_type(src, helpers), a.verbose)


def cmd_check(ctx, a):
    return print_report(ctx, ctx.dev(a.instance).check(readouts=not a.settings_only), a.verbose)


def cmd_sim(ctx, a):
    d = ctx.bench.simulate(a.type, a.id, pad=a.pad)
    board, pad = d.address
    ctx.say("created %s: %s simulated at %d:%d" % (d.id, d.type, board, pad))
    ctx.say("  use it like a real instrument (state, set, menu, check; the web page); remove it with: "
            "inst delete %s" % d.id)


# -- documentation --------------------------------------------------------------------------------
# The guides in reading order, with the short names `docs` accepts for them.
GUIDES = (
    ("adding-a-device.md", ("adding", "add", "new", "workflow"), "from the manual to a tested, deployed device type"),
    ("device-type-format.md", ("format", "yaml", "type", "reference"), "every key of the type YAML, defaults, validator messages"),
    ("simulation-and-testing.md", ("simulation", "sim", "testing", "test", "tests"), "the simulator, type tests, simulated instruments, unit tests"),
    ("devices/README.md", ("devices", "notes"), "manuals and GPIB notes for each instrument"),
    ("api.md", ("api", "scripts"), "the Python API for test scripts (gpibctl.api)"),
    ("protocol.md", ("protocol",), "the JSON protocol on TCP port 9000"),
    ("pi-setup.md", ("pi",), "how the server's Raspberry Pi was built"),
)


def _local_docs():
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.path.join(here, "..", "..", "docs"), os.path.join(here, "..", "docs")):
        if os.path.isdir(d):
            return os.path.realpath(d)
    return None


def _not_found(msg):
    return ServerError({"code": "not_found", "msg": msg})


class _Docs:
    """Documents from the server (they match the software it runs), or from the docs folder next
    to this CLI when the server can't be reached or `--local` is given."""

    def __init__(self, ctx, local):
        self.ctx, self.where, self.paths, self.note = ctx, None, None, None
        if not local:
            try:
                self.paths = [d["path"] for d in ctx.bench.docs()]
                self.where = "server"
            except (OSError, ServerError) as exc:
                self.note = "(the server's docs aren't available: %s; these are the local copies)" % exc
        if self.paths is None:
            import os
            root = _local_docs()
            if root is None:
                raise _not_found("no documentation: the server's can't be read and there is no docs folder here")
            self.root, self.where, self.paths = root, "local", []
            for d, dirs, files in os.walk(root):
                dirs[:] = sorted(dirs)
                self.paths += sorted(os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/")
                                     for n in files if n.endswith(".md"))

    def text(self, path):
        if self.where == "server":
            return self.ctx.bench.doc(path)
        import os
        with open(os.path.join(self.root, *path.split("/")), encoding="utf-8") as fh:
            return fh.read()

    def find(self, name):
        """The document a name means: a path, a short name, or part of one."""
        n = name.strip().replace("\\", "/").lower()
        n = n[:-3] if n.endswith(".md") else n
        for path, aliases, _ in GUIDES:
            if n in aliases and path in self.paths:
                return path
        exact = [p for p in self.paths if p.lower()[:-3] in (n, n + "/readme", "devices/" + n + "/readme")]
        if exact:
            return exact[0]
        hits = [p for p in self.paths if n in p.lower()]
        if len(hits) == 1:
            return hits[0]
        readmes = [p for p in hits if p.lower().endswith("readme.md")]
        if len(readmes) == 1:
            return readmes[0]
        if hits:
            raise _not_found("'%s' could mean %s" % (name, ", ".join(p[:-3] for p in hits[:12])))
        raise _not_found("no document '%s' (gpibctl docs lists them)" % name)


def _enable_ansi():
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        return bool(k.SetConsoleMode(h, mode.value | 4))      # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:                                         # noqa: BLE001  (not a console)
        return False


def cmd_docs(ctx, a):
    import os
    import shutil
    from . import mdterm
    docs = _Docs(ctx, a.local)
    tty = ctx.out is sys.stdout and sys.stdout.isatty()
    size = shutil.get_terminal_size((100, 40))
    width = a.width or (min(size.columns, 110) - 1 if tty else 100)
    note = [docs.note] if docs.note else []
    if a.find:
        words = a.find.lower()
        found = 0
        for path in docs.paths:
            heading = ""
            fence = False
            for line in docs.text(path).split("\n"):
                if line.lstrip().startswith("```"):
                    fence = not fence
                if line.startswith("#") and not fence:
                    heading = line.lstrip("#").strip()
                if words in line.lower():
                    found += 1
                    where = path[:-3] + (" " + mdterm.slug(heading) if heading else "")
                    ctx.say("%s: %s" % (where, line.strip()[:max(20, width - len(where) - 2)]))
        if not found:
            ctx.say("'%s' isn't in any document" % a.find)
        for n in note:
            ctx.say(n)
        return 0 if found else 1
    if not a.name:
        ctx.say("Documentation (%s):" % ("from the server" if docs.where == "server" else "local copies"))
        listed = set()
        for path, aliases, what in GUIDES:
            if path in docs.paths:
                listed.add(path)
                ctx.say("  %-12s %s" % (aliases[0], what))
        notes = sorted({p.split("/")[1] for p in docs.paths if p.startswith("devices/") and p.count("/") >= 2})
        others = [p[:-3] for p in docs.paths if p not in listed and not p.startswith("devices/")]
        if notes:
            ctx.say("  device notes: " + ", ".join(notes))
        if others:
            ctx.say("  other: " + ", ".join(others))
        ctx.say("")
        ctx.say("gpibctl docs NAME [SECTION]   show one; SECTION is a number, an anchor or words of a heading")
        ctx.say("gpibctl docs NAME --toc       list its sections")
        ctx.say("gpibctl docs --find TEXT      search them all")
        for n in note:
            ctx.say(n)
        return 0
    path = docs.find(a.name)
    md = docs.text(path)
    if a.toc:
        for level, title, anchor in mdterm.headings(md):
            if level > 1:
                ctx.say("%s%-*s  %s" % ("  " * (level - 2), 60 - 2 * (level - 2), title, anchor))
        return 0
    if a.section:
        part = mdterm.section(md, " ".join(a.section))
        if part is None:
            raise _not_found("no section '%s' in %s (gpibctl docs %s --toc lists them)" % (
                " ".join(a.section), path[:-3], a.name))
        md = part
    if a.raw:
        ctx.out.write(md if md.endswith("\n") else md + "\n")
        return 0
    page = tty and not a.no_pager and md.count("\n") > size.lines
    color = tty and not os.environ.get("NO_COLOR") and not (page and sys.platform == "win32") and _enable_ansi()
    text = mdterm.render(md, width, color) + "".join("\n" + n + "\n" for n in note)
    if page and text.count("\n") > size.lines:
        import pydoc
        pydoc.pager(text)
    else:
        ctx.out.write(text)
    return 0


def cmd_history(ctx, commits):
    for c in commits:
        ctx.say("%s  %s  %-24s %s" % (c["rev"], c["date"][:16], c["author"], c["message"]))


# -- instances ------------------------------------------------------------------------------------
def _overrides(a, base=None):
    ov = json.loads(json.dumps(base or {}))
    for spec in a.limit or []:
        try:
            key, rng = spec.split("=", 1)
            lo, hi = (float(x) for x in rng.split(":", 1))
        except ValueError:
            raise SystemExit("--limit expects KEY=MIN:MAX, e.g. P6V.voltage=0:5.5")
        ov.setdefault("limits", {})[key] = [lo, hi]
    for key in a.unlimit or []:
        (ov.get("limits") or {}).pop(key, None)
    for spec in a.poll or []:
        name, _, iv = spec.partition("=")
        if not iv:
            raise SystemExit("--poll expects READOUT=INTERVAL, e.g. v_meas=1s or v_meas=off")
        ov.setdefault("poll", {})[name] = iv
    return {k: v for k, v in ov.items() if v}


def _instance_fields(a, inst):
    if a.name is not None:
        inst["name"] = a.name
    if a.notes is not None:
        inst["notes"] = a.notes
    if a.poll_mode:
        inst["poll_mode"] = a.poll_mode
    if a.restore is not None:
        inst["restore"] = a.restore
    ss = dict(inst.get("safe_state") or {})
    if a.off_on_disconnect is not None:
        ss["on_client_disconnect"] = "outputs_off" if a.off_on_disconnect else "leave"
    if a.off_on_stop is not None:
        ss["on_server_stop"] = "outputs_off" if a.off_on_stop else "leave"
    if ss:
        inst["safe_state"] = ss
    ov = _overrides(a, inst.get("overrides"))
    if ov or inst.get("overrides"):
        inst["overrides"] = ov
    return inst


def cmd_inst_show(ctx, a):
    d = ctx.dev(a.instance)
    s = d.summary()
    ctx.out.write(json.dumps(d.config, indent=2) + "\n")
    ctx.say("status: %s; lock: %s" % ({True: "online", False: "OFFLINE", None: "not contacted yet"}[s["online"]],
                                       fmt.lock_text(s["lock"])))
    m = ctx.model(d.config["type"])
    if m.get("restore"):
        ctx.say("restore: %s" % ("off for this instance" if d.config.get("restore") is False
                                 else "on (settings are reapplied when the instrument comes back)"))


def cmd_inst_create(ctx, a):
    f = _instance_fields(a, {})
    d = ctx.bench.add(a.id, a.type, a.pad, board=a.board, sad=a.sad, name=f.get("name"), notes=f.get("notes"),
                      verify=not a.no_verify, poll_mode=f.get("poll_mode"), overrides=f.get("overrides"),
                      safe_state=f.get("safe_state"), restore=f.get("restore"))
    ctx.say("created %s (%s at %d:%d)" % (a.id, d.type, a.board, a.pad))
    ident = d.identify_result
    if ident:
        if ident.get("error"):
            ctx.say("  identify: no answer (%s)" % ident["error"])
        else:
            ctx.say("  identify: %s -> %r %s" % (ident["probe"], ident["response"],
                                                 "(matches)" if ident["match"] else "(DOES NOT MATCH the type)"))


def cmd_inst_update(ctx, a):
    d = ctx.dev(a.instance)
    inst = d.reload().config
    changes = _instance_fields(a, dict(inst))
    if a.type:
        changes["type"] = ctx.bench.type_ref(a.type)
    if a.pad is not None or a.board is not None or a.sad is not None:
        ad = dict(inst["address"])
        for k in ("board", "pad", "sad"):
            if getattr(a, k) is not None:
                ad[k] = getattr(a, k)
        changes["address"] = ad
    changes = {k: v for k, v in changes.items() if inst.get(k) != v and k != "revision"}
    if not changes:
        ctx.say("nothing to change")
        return
    new = d.update(revision=inst["revision"], **changes)
    ctx.say("updated %s (revision %d): %s" % (a.instance, new["revision"], ", ".join(sorted(changes))))


def cmd_inst_delete(ctx, a):
    if not a.yes and not confirm(ctx, "delete instance %s?" % a.instance):
        return 1
    ctx.bench.remove(a.instance)
    ctx.say("deleted %s" % a.instance)


def cmd_inst_identify(ctx, a):
    r = ctx.dev(a.instance).identify()
    if not r["probe"]:
        ctx.say("this type has no identity query")
    else:
        ctx.say("%s -> %r %s" % (r["probe"], r["response"], "(matches)" if r["match"] else "(DOES NOT MATCH)"))


# -- device control -----------------------------------------------------------------------------
def show_state(ctx, iid, keys=None):
    st, m = ctx.instance_model(iid)
    s = st["summary"]
    ctx.say("%s  %s at %d:%d  %s  %s" % (iid, st["type"], s["address"]["board"], s["address"]["pad"],
                                       {True: "online", False: "OFFLINE", None: "-"}[s["online"]],
                                       fmt.lock_text(s["lock"])))
    rows = []
    for key, e in st["state"].items():
        if keys and key not in keys:
            continue
        section, d, ch = fmt.item_of(m, key)
        rows.append([key, fmt.value(e["value"], d, e["source"]),
                     "setting" if section == "controls" else "reading", fmt.age(e["t"]), d.get("label", "")])
    ctx.say(fmt.table(rows, ["KEY", "VALUE", "", "UPDATED", "LABEL"]))
    errs = s.get("helper_errors") or {}
    if errs:
        ctx.say("The type's helper couldn't decode these readings; settings read back from them keep their last value:")
        for key, msg in sorted(errs.items()):
            ctx.say("  %s: %s" % (key, msg))


def cmd_state(ctx, a):
    if a.refresh:
        d = ctx.dev(a.instance)
        d.refresh()
        st, m = ctx.instance_model(a.instance)
        for key in st["state"]:
            if fmt.item_of(m, key)[0] == "readouts":
                try:
                    d.get_entry(key)
                except ServerError:
                    pass
    show_state(ctx, a.instance)


def _trace_lines(ctx, iid, m, key, values):
    """CSV lines for a list reading; with frequency for analyzers or time/volts for scopes."""
    disp = m.get("display") or {}
    ch, name = key.split(".", 1) if "." in key else (None, key)
    sweep = None
    time_axis = None
    pairs = name == disp.get("complex")
    kind = disp.get("kind")
    if kind in ("network_analyzer", "oscilloscope"):
        dev = ctx.dev(iid)

        def k(n):   # per channel, or global (a sweep shared by every trace)
            d = (m.get("controls") or {}).get(n) or (m.get("readouts") or {}).get(n) or {}
            return "%s.%s" % (ch, n) if ch and d.get("per_channel") else n

        def setting(dname):   # the server's cached value, or read it when it has none yet
            if isinstance(disp[dname], (int, float)):     # a fixed value (display.points: 401)
                return disp[dname]
            v = dev.get_entry(k(disp[dname]), fresh=False)["value"]
            return dev.get_entry(k(disp[dname]))["value"] if v is None else v

        if kind == "network_analyzer" and name in (disp.get("formatted"), disp.get("complex")):
            try:
                start, stop = setting("start"), setting("stop")
                sweep = (float(start), float(stop))
            except (KeyError, TypeError, ValueError, ServerError):
                sweep = None
            try:   # in Smith and polar formats the formatted trace is real, imaginary pairs too
                points = int(float(setting("points")))
                pairs = pairs or (points > 0 and len(values) == 2 * points)
            except (KeyError, TypeError, ValueError, ServerError):
                pass
        elif kind == "oscilloscope":
            spec = disp if name == disp.get("waveform") else next(
                (me for me in (disp.get("math") or []) if isinstance(me, dict) and me.get("waveform") == name), None)
            if spec is not None:
                def opt(dname, default):
                    if dname not in spec:
                        return default
                    try:
                        v = dev.get_entry(k(spec[dname]), fresh=False)["value"]
                        if v is None:
                            v = dev.get_entry(k(spec[dname]))["value"]
                        return default if v is None else float(v)
                    except (KeyError, TypeError, ValueError, ServerError):
                        return default
                ymult = opt("ymult", None)
                if ymult is not None:
                    yoff = opt("yoff", 0.0)
                    yzero = opt("yzero", 0.0)
                    values = [None if v is None else (v - yoff) * ymult + yzero for v in values]
                xincr = opt("xincr", None)
                if xincr is not None:
                    xzero = opt("xzero", 0.0)
                    pt_off = opt("pt_off", 0.0)
                    time_axis = lambda i, _n: (i - pt_off) * xincr + xzero
                elif spec is disp:
                    ts = opt("time_scale", None)
                    if ts is not None:
                        dx = float(disp.get("divisions_x", 10))
                        tp = opt("time_position", 50.0) / float(disp.get("time_position_per_division", 10))
                        time_axis = lambda i, n: ((i / max(1, n - 1)) * dx - tp) * ts
    rows = [values[i:i + 2] for i in range(0, len(values), 2)] if pairs else [[v] for v in values]
    n = len(rows)
    xhead = "frequency_hz" if sweep else "time_s" if time_axis else "point"
    yhead = ["real", "imag"] if pairs else ["volts" if kind == "oscilloscope" and "ymult" in disp else "value"]
    out = [",".join([xhead] + yhead)]
    for i, r in enumerate(rows):
        if sweep:
            x = "%.0f" % (sweep[0] + (sweep[1] - sweep[0]) * i / (n - 1) if n > 1 else sweep[0])
        elif time_axis:
            x = "%.10g" % time_axis(i, n)
        else:
            x = str(i)
        out.append(",".join([x] + ["" if v is None else "%.10g" % v for v in r]))   # None: no value (NaN)
    return out


def cmd_get(ctx, a):
    st, m = ctx.instance_model(a.instance)
    for key in a.keys:
        e = ctx.dev(a.instance).get_entry(key, fresh=not a.cached)
        if a.full and isinstance(e["value"], list):
            for line in _trace_lines(ctx, a.instance, m, key, e["value"]):
                ctx.say(line)
            continue
        if a.bare:
            v = e["value"]
            ctx.say("" if v is None else ("on" if v else "off") if isinstance(v, bool) else v)
        else:
            ctx.say("%s = %s" % (key, fmt.value(e["value"], fmt.item_of(m, key)[1], e["source"])))


def cmd_set(ctx, a):
    st, m = ctx.instance_model(a.instance)
    pairs = list(a.pairs)
    if len(pairs) % 2:
        raise SystemExit("set expects KEY VALUE pairs")
    for key, val in zip(pairs[::2], pairs[1::2]):
        e = ctx.dev(a.instance).set_entry(key, val)
        ctx.say("%s = %s" % (key, fmt.value(e["value"], fmt.item_of(m, key)[1], e["source"])))


def confirm(ctx, question):
    try:
        return ctx.inp("%s [y/N] " % question).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cmd_do(ctx, a):
    st, m = ctx.instance_model(a.instance)
    d = (m.get("actions") or {}).get(a.action)
    if d is None:
        raise SystemExit("no action %r; actions: %s" % (a.action, ", ".join(m.get("actions") or {}) or "none"))
    if d.get("confirm") and not a.yes and not confirm(ctx, "%s: %s?" % (a.instance, d.get("label", a.action))):
        ctx.say("cancelled")
        return 1
    ctx.dev(a.instance).action(a.action, a.channel)
    ctx.say("done: %s" % d.get("label", a.action))


def cmd_lock(ctx, a):
    if not ctx.interactive:
        ctx.say("note: a lock lasts only while this connection is open; use it in `gpibctl shell` or `gpibctl menu`")
    lk = ctx.dev(a.instance).lock(a.reason or "", force=a.force)
    ctx.say("%s: locked by you (%s)" % (a.instance, lk.info["holder"]))


def cmd_unlock(ctx, a):
    ctx.dev(a.instance).unlock()
    ctx.say("%s: released" % a.instance)


def cmd_locks(ctx, a):
    locks = ctx.bench.locks()
    rows = [[iid, l["holder"], fmt.age(l["since"]), "%ds" % l["idle"]] for iid, l in locks.items()]
    ctx.say(fmt.table(rows, ["INSTANCE", "HOLDER", "SINCE", "IDLE"]) if rows else "no locks held")


def cmd_watch(ctx, a):
    st, m = ctx.instance_model(a.instance)
    keys = set(a.keys or [])
    dev = ctx.dev(a.instance)
    ctx.bench.events()                      # drop anything queued before the watch
    dev.subscribe()
    ctx.say("watching %s (Ctrl-C to stop)" % a.instance)
    end = time.monotonic() + a.seconds if a.seconds else None
    count = 0
    try:
        while a.count is None or count < a.count:
            left = None if end is None else end - time.monotonic()
            if left is not None and left <= 0:
                break
            try:
                ev = ctx.bench.wait_event(timeout=min(1.0, left) if left else 1.0)
            except TimeoutError:
                continue
            if ev.get("instance") != a.instance and ev.get("event") not in ("lock_broken",):
                continue
            kind = ev.get("event")
            if kind in ("reading", "state"):
                if keys and ev["key"] not in keys:
                    continue
                d = fmt.item_of(m, ev["key"])[1]
                extra = ("  (set by %s)" % ev["by"]) if ev.get("by") else ""
                ctx.say("%s  %-16s %s%s" % (fmt.clock(ev["t"]), ev["key"], fmt.value(ev["value"], d, ev.get("source")), extra))
                count += 1
            elif kind == "lock":
                ctx.say("%s  lock: %s" % (fmt.clock(), fmt.lock_text(ev["lock"])))
            elif kind == "status":
                ctx.say("%s  %s" % (fmt.clock(), "online" if ev["online"] else "NOT RESPONDING: %s" % ev.get("error")))
            elif kind == "restored":
                ctx.say("%s  came back; settings reapplied: %s" % (fmt.clock(), ", ".join(ev.get("keys") or [])))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            dev.unsubscribe()
        except Exception:
            pass


def cmd_menu(ctx, a):
    from .menu import Menu
    return Menu(ctx, a.instance, lock=not a.no_lock).run()


def cmd_shell(ctx, a):
    from .shell import Shell
    Shell(ctx).cmdloop()


def cmd_config(ctx, a):
    from . import config
    ctx.say("saved %s:%d to %s" % (a.host, a.port, config.save(a.host, a.port)))


# -- raw ------------------------------------------------------------------------------------------
def cmd_raw(ctx, a):
    if a.cmd == "listeners":
        ctx.say(" ".join(str(p) for p in ctx.bench.listeners(a.board)) or "none")
        return
    raw = ctx.bench.raw(a.pad, a.board)
    if a.cmd == "query":
        ctx.say(raw.query(a.data, timeout=a.timeout))
    elif a.cmd == "write":
        raw.write(a.data, timeout=a.timeout)
    elif a.cmd == "read":
        ctx.say(raw.read(timeout=a.timeout))
    elif a.cmd == "poll":
        ctx.say(raw.serial_poll())
    else:
        {"clear": raw.clear, "local": raw.local, "trigger": raw.trigger}[a.cmd]()


# -- parser ---------------------------------------------------------------------------------------
class Parser(argparse.ArgumentParser):
    """In the shell, errors raise instead of exiting the program."""

    def error(self, message):
        raise SystemExit("%s: %s" % (self.prog, message))


def build_parser(prog="gpibctl", with_connection=True):
    p = Parser(prog=prog, description="Command-line client for the GPIB-Remote server.",
               epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    if with_connection:
        from . import config
        host, port = config.defaults()
        p.add_argument("--host", default=host, help="server (default %(default)s; see `gpibctl config`)")
        p.add_argument("--port", type=int, default=port)
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND", parser_class=Parser)
    sub.required = True

    def add(name, fn, help, aliases=()):
        sp = sub.add_parser(name, help=help, description=help, aliases=list(aliases))
        if fn is not None:
            sp.set_defaults(fn=fn)
        return sp

    add("info", cmd_info, "server version, boards and connected clients")
    add("ls", cmd_ls, "list instruments (instances)", aliases=["list"])
    add("types", cmd_types, "list device types")
    sp = add("state", cmd_state, "show every setting and reading of an instrument")
    sp.add_argument("instance")
    sp.add_argument("-r", "--refresh", action="store_true", help="read everything from the instrument first")
    sp = add("get", cmd_get, "read settings or measurements from the instrument")
    sp.add_argument("instance")
    sp.add_argument("keys", nargs="+", metavar="KEY")
    sp.add_argument("--cached", action="store_true", help="last known value, without asking the instrument")
    sp.add_argument("--bare", action="store_true", help="print only the value (for scripts)")
    sp.add_argument("--full", action="store_true",
                    help="print a trace (list reading) in full, as CSV; with frequency for analyzer sweeps")
    sp = add("set", cmd_set, "change settings: set INSTANCE KEY VALUE [KEY VALUE ...]")
    sp.add_argument("instance")
    sp.add_argument("pairs", nargs="+", metavar="KEY VALUE")
    sp = add("do", cmd_do, "run an action (reset, ...)")
    sp.add_argument("instance")
    sp.add_argument("action")
    sp.add_argument("--channel")
    sp.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    sp = add("watch", cmd_watch, "print live readings and changes")
    sp.add_argument("instance")
    sp.add_argument("keys", nargs="*", metavar="KEY", help="only these keys")
    sp.add_argument("-n", "--count", type=int, help="stop after N updates")
    sp.add_argument("-t", "--seconds", type=float, help="stop after this many seconds")
    sp = add("menu", cmd_menu, "menu-driven control of an instrument")
    sp.add_argument("instance")
    sp.add_argument("--no-lock", action="store_true", help="observe only; take the lock later with 'l'")
    add("shell", cmd_shell, "interactive session on one connection (locks persist)")
    sp = add("lock", cmd_lock, "take the control lock (useful in the shell)")
    sp.add_argument("instance")
    sp.add_argument("--force", action="store_true", help="break someone else's lock")
    sp.add_argument("--reason")
    sp = add("unlock", cmd_unlock, "release the control lock")
    sp.add_argument("instance")
    add("locks", cmd_locks, "list held locks")

    sp = add("check", cmd_check, "read-only check of an instrument against its type (nothing is set)")
    sp.add_argument("instance")
    sp.add_argument("--settings-only", action="store_true", help="identify and read back settings; no readouts")
    sp.add_argument("-v", "--verbose", action="store_true", help="list every check")
    sp = add("sim", cmd_sim, "add an instrument simulated from a type, on the server's simulated board")
    sp.add_argument("type", help="type, or type@version (default: latest)")
    sp.add_argument("id", nargs="?", help="instance id (default sim-<model>)")
    sp.add_argument("--pad", type=int, help="address on the simulated board (default: the first free one)")

    sp = add("docs", cmd_docs, "read the documentation: adding a device, the type format, testing, the API")
    sp.add_argument("name", nargs="?", help="a document: adding, format, sim, api, protocol, devices, or a device's notes (hp-3457a)")
    sp.add_argument("section", nargs="*", help="only this section: its number (8), anchor (enum-options) or words of its heading")
    sp.add_argument("--toc", action="store_true", help="list the document's sections")
    sp.add_argument("--find", metavar="TEXT", help="search every document for TEXT")
    sp.add_argument("--raw", action="store_true", help="print the Markdown as it is")
    sp.add_argument("--width", type=int, help="wrap to this many columns (default: the terminal's)")
    sp.add_argument("--no-pager", action="store_true", help="don't page long output")
    sp.add_argument("--local", action="store_true", help="read the docs folder next to this CLI, not the server's")

    sp = add("type", None, "device types: show, yaml, validate, test, push, history")
    tsub = sp.add_subparsers(dest="sub", metavar="SUBCOMMAND", parser_class=Parser)
    tsub.required = True
    t = tsub.add_parser("show", help="controls, readouts and actions of a type")
    t.add_argument("type")
    t.set_defaults(fn=cmd_type_show)
    t = tsub.add_parser("yaml", help="print or save a type's YAML file")
    t.add_argument("type")
    t.add_argument("-o", "--output")
    t.add_argument("--helpers", action="store_true",
                   help="also its helper module (with -o: saved as <file>.helpers.py beside it)")
    t.set_defaults(fn=cmd_type_yaml)
    hhelp = "its helper module (default: FILE.helpers.py beside it, if there is one)"
    t = tsub.add_parser("validate", help="check a type file without storing it")
    t.add_argument("file")
    t.add_argument("--helpers", metavar="PY", help=hhelp)
    t.set_defaults(fn=cmd_type_validate)
    t = tsub.add_parser("test", help="run a type (a file or a stored type) against a simulated instrument")
    t.add_argument("source", metavar="FILE|TYPE")
    t.add_argument("--helpers", metavar="PY", help=hhelp)
    t.add_argument("-v", "--verbose", action="store_true", help="list every check and the commands sent")
    t.set_defaults(fn=cmd_type_test)
    t = tsub.add_parser("push", help="store a new type (or new version) on the server")
    t.add_argument("file")
    t.add_argument("--helpers", metavar="PY", help=hhelp)
    t.add_argument("-m", "--message")
    t.set_defaults(fn=cmd_type_push)
    t = tsub.add_parser("history", help="change history of a type")
    t.add_argument("type", nargs="?")
    t.add_argument("--limit", type=int, default=30)
    t.set_defaults(fn=lambda ctx, a: cmd_history(ctx, ctx.bench.type_history(a.type, a.limit)))

    sp = add("helpers", None, "device helper modules: test (run a module's examples in the server's sandbox)")
    hsub = sp.add_subparsers(dest="sub", metavar="SUBCOMMAND", parser_class=Parser)
    hsub.required = True
    t = hsub.add_parser("test", help="run a helper module's EXAMPLES in the server's sandbox")
    t.add_argument("file", metavar="FILE.helpers.py")
    t.set_defaults(fn=cmd_helpers_test)

    sp = add("inst", None, "instances: show, create, update, delete, identify, history")
    isub = sp.add_subparsers(dest="sub", metavar="SUBCOMMAND", parser_class=Parser)
    isub.required = True

    def inst_options(q, update):
        q.add_argument("--name")
        q.add_argument("--notes")
        q.add_argument("--limit", action="append", metavar="KEY=MIN:MAX", help="narrow a setting's range (repeatable)")
        q.add_argument("--unlimit", action="append", metavar="KEY", help="remove a limit (repeatable)")
        q.add_argument("--poll", action="append", metavar="READOUT=INTERVAL", help="poll interval, e.g. v_meas=1s or off")
        q.add_argument("--poll-mode", choices=["subscribed", "always", "off"])
        q.add_argument("--off-on-disconnect", dest="off_on_disconnect", action="store_true", default=None,
                       help="switch outputs off when the controlling client disconnects")
        q.add_argument("--leave-on-disconnect", dest="off_on_disconnect", action="store_false")
        q.add_argument("--off-on-stop", dest="off_on_stop", action="store_true", default=None,
                       help="switch outputs off when the server stops")
        q.add_argument("--leave-on-stop", dest="off_on_stop", action="store_false")
        q.add_argument("--restore", dest="restore", action="store_true", default=None,
                       help="reapply settings when the instrument comes back (types with restore; the default)")
        q.add_argument("--no-restore", dest="restore", action="store_false")

    i = isub.add_parser("show", help="an instance's stored settings")
    i.add_argument("instance")
    i.set_defaults(fn=cmd_inst_show)
    i = isub.add_parser("create", help="add an instrument: create ID TYPE PAD")
    i.add_argument("id")
    i.add_argument("type", help="type, or type@version (default: latest)")
    i.add_argument("pad", type=int, help="GPIB primary address")
    i.add_argument("--board", type=int, default=0)
    i.add_argument("--sad", type=int, default=0)
    i.add_argument("--no-verify", action="store_true", help="don't send the identity query")
    inst_options(i, False)
    i.set_defaults(fn=cmd_inst_create)
    i = isub.add_parser("update", help="change an instance's settings")
    i.add_argument("instance")
    i.add_argument("--type", help="move to another type version, e.g. agilent.e3631a@1.1.0")
    i.add_argument("--pad", type=int)
    i.add_argument("--board", type=int)
    i.add_argument("--sad", type=int)
    inst_options(i, True)
    i.set_defaults(fn=cmd_inst_update)
    i = isub.add_parser("delete", help="remove an instance (the instrument is not touched)")
    i.add_argument("instance")
    i.add_argument("-y", "--yes", action="store_true")
    i.set_defaults(fn=cmd_inst_delete)
    i = isub.add_parser("identify", help="send the type's identity query")
    i.add_argument("instance")
    i.set_defaults(fn=cmd_inst_identify)
    i = isub.add_parser("history", help="change history of an instance")
    i.add_argument("instance")
    i.add_argument("--limit", type=int, default=30)
    i.set_defaults(fn=lambda ctx, a: cmd_history(ctx, ctx.dev(a.instance).history(a.limit)))

    for name, hlp in (("listeners", "addresses with a device present"),):
        sp = add(name, cmd_raw, "raw: " + hlp)
        sp.add_argument("--board", type=int, default=0)
    for name, hlp in (("query", "raw: write a command and read the answer"), ("write", "raw: write a command")):
        sp = add(name, cmd_raw, hlp)
        sp.add_argument("pad", type=int)
        sp.add_argument("data")
        sp.add_argument("--board", type=int, default=0)
        sp.add_argument("--timeout", type=float, default=3.0)
    for name, hlp in (("read", "read from a device"), ("poll", "serial poll (status byte)"), ("clear", "device clear"),
                      ("local", "return to front-panel control"), ("trigger", "group execute trigger")):
        sp = add(name, cmd_raw, "raw: " + hlp)
        sp.add_argument("pad", type=int)
        sp.add_argument("--board", type=int, default=0)
        sp.add_argument("--timeout", type=float, default=3.0)
    if with_connection:
        sp = add("config", cmd_config, "save --host/--port as the default server")
    return p


def run(ctx, args):
    """Run one parsed command; returns an exit status."""
    try:
        return args.fn(ctx, args) or 0
    except ServerError as exc:
        ctx.say("error: %s" % exc)
        return 1
    finally:
        ctx.notices()
