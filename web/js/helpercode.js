// A type's helper module in the browser: the code editor, Run examples, stub functions for the
// slots a type names, and what the server says about running helper code. Used by the wizard's
// Helpers step and the YAML editor. See docs/device-type-format.md, Helpers.

import { h, clear, toast, errText, download } from "./util.js";
import { docRef } from "./docs.js";

export const HELPERS_DRAFT = "gpib.typedraft.helpers";   // module handed to the editor with DRAFT
const FMT = "device-type-format.md";
const MAX_SOURCE = 64 * 1024;

// A plain textarea for Python: Tab indents (4 spaces), Shift+Tab dedents, Enter keeps the
// indentation, and the caret's line and column are shown (helper errors name a line).
export function codeEditor(value, oninput, rows = 24) {
  const pos = h("span", { class: "muted small mono" }, "line 1, col 1");
  const ta = h("textarea", { class: "code-edit mono", rows, spellcheck: "false", wrap: "off",
    "aria-label": "helper module (Python)" }, value || "");
  const where = () => {
    const before = ta.value.slice(0, ta.selectionStart).split("\n");
    pos.textContent = "line " + before.length + ", col " + (before[before.length - 1].length + 1);
  };
  const changed = () => { oninput(ta.value); where(); };
  const replace = (start, end, text, caret) => {
    ta.setRangeText(text, start, end, "end");
    if (caret != null) ta.setSelectionRange(caret, caret);
    changed();
  };
  ta.addEventListener("input", changed);
  ta.addEventListener("keyup", where);
  ta.addEventListener("click", where);
  ta.addEventListener("keydown", (e) => {
    const s = ta.selectionStart, en = ta.selectionEnd, v = ta.value;
    const lineStart = v.lastIndexOf("\n", s - 1) + 1;
    if (e.key === "Tab" && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      if (s === en && !e.shiftKey) { replace(s, en, "    "); return; }
      // indent or dedent every line in the selection
      const block = v.slice(lineStart, en);
      const out = e.shiftKey ? block.replace(/^ {1,4}/gm, "") : block.replace(/^/gm, "    ");
      ta.setRangeText(out, lineStart, en, "select");
      changed();
    } else if (e.key === "Enter" && !e.ctrlKey && !e.altKey && !e.shiftKey) {
      const line = v.slice(lineStart, s);
      let ind = line.match(/^ */)[0];
      if (/:\s*(#.*)?$/.test(line)) ind += "    ";
      e.preventDefault();
      replace(s, en, "\n" + ind);
    }
  });
  return { ta, pos };
}

// The slots a type names, as [{fn, kind, where, fields?}], from the parsed type or a wizard draft.
export function slotUses(t) {
  const out = [];
  const add = (fn, kind, where, fields) => { if (fn) out.push({ fn, kind, where, fields }); };
  for (const [n, c] of Object.entries(t.controls || {})) {
    if (c && c.encode) { add(c.encode.helper, "encode", "controls." + n); add(c.encode.inverse, "inverse", "controls." + n); }
    if (c && c.parse && c.parse.helper) add(c.parse.helper, "parse", "controls." + n);
  }
  const fieldsOf = {};
  for (const c of Object.values(t.controls || {})) {
    const rb = c && (c.readback || c.infer);
    if (rb && rb.field) (fieldsOf[rb.readout] = fieldsOf[rb.readout] || []).push(rb.field);
  }
  for (const r of Object.values(t.readouts || {})) {
    if (r && r.decode && r.decode.field) (fieldsOf[r.decode.readout] = fieldsOf[r.decode.readout] || []).push(r.decode.field);
  }
  for (const [n, r] of Object.entries(t.readouts || {})) {
    if (r && r.parse && r.parse.helper) add(r.parse.helper, "parse", "readouts." + n);
    if (r && r.fields && r.fields.helper) add(r.fields.helper, "fields", "readouts." + n, [...new Set(fieldsOf[n] || [])]);
  }
  for (const [n, s] of Object.entries((t.sim && t.sim.readouts) || {})) {
    if (s && s.helper) add(s.helper, "sim", "sim.readouts." + n);
  }
  return out;
}

const STUB = {
  encode: (fn, w) => ["def " + fn + "(value, ctx):", '    """Encode slot (' + w + '): the value -> the text sent for {value}."""',
    "    return str(value)"],
  inverse: (fn, w) => ["def " + fn + "(token, ctx):", '    """Inverse of the encode slot (' + w + '): a token -> the value it stands for."""',
    "    return token"],
  parse: (fn, w) => ["def " + fn + "(text, ctx):", '    """Parse slot (' + w + '): the answer text -> the value."""',
    "    try:", "        return float(text)", "    except ValueError:", '        raise HelperError("not a number: %r" % text)'],
  fields: (fn, w, f) => ["def " + fn + "(reading, ctx):", '    """Fields slot (' + w + '): the reading -> named settings."""',
    "    return {" + (f || []).map((x) => '"' + x + '": None').join(", ") + "}"],
  sim: (fn, w) => ["def " + fn + "(state, ctx):", '    """Simulator slot (' + w + '): the simulated settings -> the answer text."""',
    '    return ""'],
};

// Stub functions for the slots the module doesn't define yet, and the SLOTS entries for them.
// With no module, a whole one: header, stubs, SLOTS and an empty EXAMPLES.
export function stubs(source, uses) {
  const src = source || "";
  const has = (fn) => new RegExp("^def\\s+" + fn + "\\s*\\(", "m").test(src);
  const seen = new Set();
  const funcs = [], slots = [];
  for (const u of uses) {
    if (seen.has(u.fn)) continue;
    seen.add(u.fn);
    if (!has(u.fn)) funcs.push(STUB[u.kind](u.fn, u.where, u.fields).join("\n"));
    slots.push('    "' + u.fn + '": ("' + u.kind + '", ' + (u.kind === "fields" ? "[" + (u.fields || []).map((x) => '"' + x + '"').join(", ") + "]" : "None") + "),");
  }
  if (!src.trim()) {
    return ['"""Helpers for this type: what each function does, and the manual pages it follows."""', "",
      "HELPER_API = 1", "", "", funcs.join("\n\n\n"), "", "", "SLOTS = {", ...slots, "}", "",
      "EXAMPLES = [", "    # (function, input, expected) or (function, input, expected, ctx);",
      "    # expected may be HelperError for input that must be refused", "]", ""].join("\n");
  }
  if (!funcs.length) return null;
  // only the functions SLOTS doesn't mention yet
  const missing = slots.filter((x) => !src.includes(x.trim().split(":")[0]));
  const note = /^SLOTS\s*=/m.test(src) && missing.length ? "# add to SLOTS:\n# " + missing.join("\n# ") + "\n" : "";
  return src.replace(/\s*$/, "") + "\n\n\n" + funcs.join("\n\n\n") + "\n" + (note ? "\n" + note : "");
}

// The server's helper settings (server.info), cached per page load.
let infoPromise = null;
export function serverHelpers(client) {
  if (!infoPromise) infoPromise = client.request("server.info").then((i) => i.helpers || null).catch(() => null);
  return infoPromise;
}

export function statusLine(info) {
  if (!info) return h("p", { class: "muted small" }, "This server doesn't report helper support (an older version?).");
  if (!info.uploads) {
    return h("p", { class: "wproblems small" }, "This server won't run helper code from here: ",
      info.sandboxed ? "uploads are switched off (helpers.uploads in its settings)."
        : "it has no helper sandbox. Build it on the server with deploy/build-helper-runtime.sh, or ask its administrator.",
      " Built-in types' helpers still run.");
  }
  return h("p", { class: "muted small" }, info.sandboxed
    ? "Helper code runs on the server in a sandbox (MicroPython, no files, network or other programs), with a time limit on each call."
    : "Warning: this server runs helper code without a sandbox (helpers.allow_unsandboxed). Only use code you trust.");
}

// Run examples: the module's EXAMPLES checked on the server; the result is shown in `box`.
export async function runExamples(client, source, box) {
  clear(box);
  if (!String(source || "").trim()) { toast("Write or upload the module first", "error"); return null; }
  if (new Blob([source]).size > MAX_SOURCE) { toast("The module is over 64 KB", "error"); return null; }
  try {
    const r = await client.request("helpers.test", { source });
    box.append(examplesView(r));
    return r;
  } catch (e) {
    box.append(h("div", { class: "error" }, h("p", null, errText(e))));
    return null;
  }
}

export function examplesView(r) {
  if (!r) return "";
  if (r.error) {
    return h("div", { class: "error" }, h("p", null, "The module didn't load: " + (r.error.type ? r.error.type + ": " : "") + r.error.msg),
      r.error.tb ? h("pre", { class: "mono small" }, r.error.tb) : "");
  }
  const ex = r.examples || [];
  const bad = ex.filter((x) => !x.ok);
  return h("div", { class: bad.length || !ex.length ? "wproblems" : "" },
    h("p", { class: bad.length ? "" : "ok" },
      ex.length ? (bad.length ? bad.length + " of " + ex.length + " examples failed" : "All " + ex.length + " examples pass")
        : "The module loads, but has no EXAMPLES: add some, so the server can check it before it is used",
      r.sandboxed === false ? " (run without a sandbox)" : ""),
    bad.length ? h("ul", null, bad.map((x) => h("li", { class: "mono small" }, "EXAMPLES[" + x.i + "]: " + x.detail))) : "",
    r.functions ? h("p", { class: "muted small" }, "Functions: " + r.functions.join(", ")) : "",
    r.log && r.log.length ? [h("p", { class: "muted small" }, "Printed:"), h("pre", { class: "mono small" }, r.log.join("\n"))] : "");
}

// The report types.validate gives on a type with helpers.
export function helperReport(rep) {
  if (!rep) return "";
  const ex = rep.examples || [];
  const bad = ex.filter((x) => !x.ok).length;
  return h("p", { class: "muted small" }, "Helpers " + String(rep.hash || "").slice(0, 19) + "…: ",
    (rep.functions || []).length + " functions, " + ex.length + " examples" + (bad ? ", " + bad + " failing" : " passing"),
    rep.sandboxed === false ? " (run without a sandbox)" : "");
}

// Upload button for a .py file; `done(text)` gets its contents.
export function uploadButton(done) {
  const file = h("input", { type: "file", accept: ".py,text/x-python,text/plain", style: "display:none",
    onchange: async () => {
      const f = file.files[0];
      file.value = "";
      if (!f) return;
      if (f.size > MAX_SOURCE) { toast(f.name + " is over 64 KB", "error"); return; }
      done(await f.text());
    } });
  return [file, h("button", { type: "button", onclick: () => file.click(), title: "Load a .py file from this computer" }, "Upload .py…")];
}

// The whole panel: status, editor and buttons. get()/set() read and write the module source;
// uses() gives the slots the type names now (for Insert stubs).
export function helperPanel(client, { get, set, uses, name }) {
  const box = h("div");
  const status = h("div");
  serverHelpers(client).then((i) => status.append(statusLine(i)));
  let ed;
  const load = (text) => { set(text); ed.ta.value = text; ed.ta.dispatchEvent(new Event("input")); };
  ed = codeEditor(get(), set);
  return h("div", { class: "helper-panel" }, status, ed.ta,
    h("div", { class: "btns" }, ed.pos, h("span", { class: "spacer" }),
      uploadButton((t) => {
        if (get().trim() && !window.confirm("Replace the module in the editor with the uploaded file?")) return;
        load(t);
      }),
      h("button", { type: "button", title: "Add a function for each slot the type names that the module doesn't define yet",
        onclick: () => {
          const u = uses();
          if (!u.length) { toast("The type names no helper functions yet", "error"); return; }
          const s = stubs(get(), u);
          if (s == null) toast("Every function the type names is already defined", "ok"); else load(s);
        } }, "Insert stubs"),
      h("button", { type: "button", title: "Run the module's EXAMPLES on the server (nothing is saved)",
        onclick: async (e) => { e.target.disabled = true; try { await runExamples(client, get(), box); } finally { e.target.disabled = false; } } }, "Run examples"),
      h("button", { type: "button", onclick: () => download((name() || "type") + ".helpers.py", get()) }, "Download .py")),
    box,
    h("p", { class: "muted small" }, "The module's contract (HELPER_API, SLOTS, EXAMPLES), the Python it may use and its limits are in ",
      docRef(FMT, "Helpers", "20-helpers"), "."));
}
