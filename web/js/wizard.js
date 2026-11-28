// The new device type wizard: step by step from the manual to a type's YAML, which is then
// validated, tested in the simulator, saved, or opened in the editor for what the wizard doesn't
// cover. The draft is kept in localStorage, so the wizard can be left and resumed. A type may come
// with a helper module (Python run in the server's sandbox) for what the YAML can't express.

import { h, clear, toast, errText, download } from "./util.js";
import { reportView, docRef } from "./docs.js";
import { HELPERS_DRAFT, helperPanel, helperReport, slotUses } from "./helpercode.js";

const KEY = /^[A-Za-z][A-Za-z0-9_]*$/;
const TYPE_NAME = /^[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$/;
const STORE = "gpib.wizard";
export const DRAFT = "gpib.typedraft";      // YAML handed to the editor
const FMT = "device-type-format.md";
const GUIDE = "adding-a-device.md";

const STEPS = [
  ["instrument", "Instrument"], ["talk", "Talking to it"], ["channels", "Channels"],
  ["controls", "Controls"], ["readouts", "Readouts"], ["actions", "Actions"], ["helpers", "Helpers (optional)"],
  ["finish", "Check and save"]];
const HELPERS_STEP = 6;

// YAML literals for the terminations.
const TERMS = { LF: '"\\n"', CRLF: '"\\r\\n"', CR: '"\\r"', none: '""' };
const EOS = { LF: '"\\n"', CR: '"\\r"', EOI: "null" };

const STYLES = {
  scpi: { label: "SCPI", what: "answers *IDN? and has an error queue (SYST:ERR?)",
    wterm: "LF", eos: "LF", timeout: "5s", probe: "*IDN?", errq: "SYST:ERR?", errnone: "^\\+?0,", check: true },
  hp: { label: "Older (pre-SCPI)", what: "its own commands, e.g. HP meters and supplies from the 1980s",
    wterm: "CRLF", eos: "LF", timeout: "10s", probe: "ID?", errq: "ERR?", errnone: "^\\s*\\+?0\\s*$", check: false },
  talk: { label: "Talk only", what: "sends readings by itself and takes no commands",
    wterm: "LF", eos: "LF", timeout: "5s", probe: "", errq: "", errnone: "", check: false },
};

const KINDS = [["number", "Number"], ["bool", "On/off"], ["enum", "Choice (enum)"], ["text", "Text"]];
const PARSES = [["number", "number (the first number in the answer)"], ["int", "int (status registers)"],
  ["text", "text (the answer as is)"], ["bool", "bool (1/0, ON/OFF)"], ["regex", "regular expression, then a number"]];

function blank() {
  return {
    step: 0, manufacturer: "", model: "", type: "", typeEdited: false, version: "1.0.0", title: "",
    description: "", references: "",
    style: "scpi", wterm: "LF", eos: "LF", timeout: "5s", delay: "", probe: "*IDN?", sample: "", match: "",
    errq: "SYST:ERR?", errnone: "^\\+?0,", check: true, errAnswer: "", codes: "", init: "",
    board: "", pad: "",
    useChannels: false, select: "", channels: [],
    controls: [], readouts: [], actions: [],
    useHelpers: false, helpers: "",
  };
}
const newControl = (kind) => ({ name: "", label: "", kind: kind || "number", set: "", get: "", answer: "", unit: "",
  min: "", max: "", resolution: "", format: "", on: "", off: "", options: [], per_channel: false, description: "",
  encodeHelper: "", inverseHelper: "", encodePattern: "", readbackReadout: "", readbackField: "" });
const newOption = () => ({ name: "", label: "", token: "", response: "", match: "" });
const newReadout = () => ({ name: "", label: "", source: "query", query: "", answer: "", trigger: false, parse: "number",
  regex: "", unit: "", poll: "", overload: "", per_channel: false, description: "", simValue: "", simNoise: "", simFollows: "",
  parseHelper: "", fieldsHelper: "", simHelper: "" });
const newAction = () => ({ name: "", label: "", send: "", confirm: false, refresh: false, resets: false, per_channel: false, description: "" });
const newChannel = () => ({ name: "", label: "", n: "", attrs: "" });

// -- YAML -----------------------------------------------------------------------------------------

class Lit { constructor(s) { this.s = s; } }     // written as is
const SPECIAL = /^(y|n|yes|no|on|off|true|false|null|~)$/i;
const isObj = (v) => v !== null && typeof v === "object" && !(v instanceof Lit) && !Array.isArray(v);
// A Map keeps its order; a plain object would put number-like keys ('10') first.
const entries = (v) => v instanceof Map ? [...v.entries()] : Object.entries(v);

function str(s) {
  if (/^[A-Za-z][A-Za-z0-9 _\-/().+]*$/.test(s) && !SPECIAL.test(s) && s === s.trim()) return s;
  return "'" + s.replace(/'/g, "''") + "'";
}

function num(x) {
  let s = String(x);
  if (/e/i.test(s) && !s.includes(".")) s = s.replace(/e/i, ".0e");     // 1e+38 is text to YAML 1.1
  return s;
}

function scalar(v) {
  if (v instanceof Lit) return v.s;
  if (typeof v === "number") return num(v);
  if (typeof v === "boolean") return v ? "true" : "false";
  if (v === null) return "null";
  return str(String(v));
}

function keyText(k) { return KEY.test(k) && !SPECIAL.test(k) ? k : "'" + String(k).replace(/'/g, "''") + "'"; }

function flow(v) {
  if (Array.isArray(v)) return "[" + v.map(flow).join(", ") + "]";
  if (isObj(v)) {
    return "{" + entries(v).filter(([, x]) => x !== undefined).map(([k, x]) => keyText(k) + ": " + flow(x)).join(", ") + "}";
  }
  return scalar(v);
}

function simple(v) {
  const leaf = (x) => x === undefined || (!isObj(x) && !Array.isArray(x) && !(typeof x === "string" && x.includes("\n")));
  return Array.isArray(v) ? v.every(leaf) : entries(v).every(([, x]) => leaf(x));
}

// Block style for the structure, flow style for small leaf mappings below the items
// (enum options, channel attributes, simulator readouts) and for short lists.
export function toYaml(obj) {
  const out = [];
  const walk = (o, ind, depth) => {
    for (const [k, v] of entries(o)) {
      if (v === undefined) continue;
      const head = ind + keyText(k) + ":";
      if (typeof v === "string" && v.includes("\n")) {
        out.push(head + " |-");
        for (const l of v.split("\n")) out.push(l.trim() ? ind + "  " + l : "");
      } else if (Array.isArray(v)) {
        const f = head + " " + flow(v);
        if (!v.length || (simple(v) && f.length <= 100)) out.push(f);
        else { out.push(head); for (const x of v) out.push(ind + "  - " + flow(x)); }
      } else if (isObj(v)) {
        const f = head + " " + flow(v);
        if (!entries(v).length || (depth >= 2 && simple(v) && f.length <= 100)) out.push(f);
        else { out.push(head); walk(v, ind + "  ", depth + 1); }
      } else {
        out.push(head + " " + scalar(v));
      }
    }
  };
  walk(obj, "", 0);
  return out.join("\n") + "\n";
}

// -- building the type ----------------------------------------------------------------------------

const lines = (s) => String(s || "").split("\n").map((x) => x.trim()).filter(Boolean);
const text = (s) => { s = String(s == null ? "" : s).trim(); return s || undefined; };
function numOr(s) {
  s = String(s == null ? "" : s).trim();
  if (!s) return undefined;
  const n = Number(s);
  return isFinite(n) ? n : s;
}
const firstNumber = (s) => { const m = String(s).match(/[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/); return m ? String(Number(m[0])) : ""; };
const reEscape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function autoType(d) {
  const part = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
  return part(d.manufacturer) && part(d.model) ? part(d.manufacturer) + "." + part(d.model) : "";
}

// A pattern for the identity answer: the first two fields of an *IDN? answer, else the answer.
export function matchFrom(answer) {
  const a = String(answer || "").trim();
  if (!a) return "";
  const f = a.split(",");
  return f.length >= 3 ? "^" + reEscape(f[0].trim()) + "," + reEscape(f[1].trim()) + "," : reEscape(a);
}

// The type for the draft, and what is missing or wrong: [[step, message], ...].
export function buildType(d) {
  const p = [];
  const names = new Map();
  const named = (step, what, name) => {
    if (!name) { p.push([step, what + ": give it a name"]); return false; }
    if (!KEY.test(name)) { p.push([step, what + " '" + name + "': names are letters, digits and _, starting with a letter"]); return false; }
    if (names.has(name)) { p.push([step, "'" + name + "' is used twice (" + names.get(name) + " and " + what.toLowerCase() + ")"]); return false; }
    names.set(name, what.toLowerCase());
    return true;
  };
  const regex = (step, what, s) => { try { new RegExp(s); } catch (e) { p.push([step, what + ": not a valid regular expression"]); } };
  const perChannel = (step, what, x) => {
    if (x.per_channel && !d.useChannels) p.push([step, what + " is per channel, but the type has no channels (step 3)"]);
    return x.per_channel || undefined;
  };

  const t = {
    schema: 1, type: d.type, version: d.version,
    title: text(d.title) || text([d.manufacturer, d.model].filter(Boolean).join(" ")),
    manufacturer: text(d.manufacturer), model: text(d.model), verified: false,
    description: text(d.description),
    references: lines(d.references).length ? lines(d.references) : undefined,
    notes: d.version + ": first version, from the manual (made with the type wizard).",
    helpers: d.useHelpers ? { api: 1 } : undefined,
  };
  const H = d.useHelpers;
  const fnName = (step, what, fn) => {
    if (!KEY.test(fn)) p.push([step, what + ": '" + fn + "' isn't a Python function name"]);
    return fn;
  };
  const fieldReadouts = new Set(H ? d.readouts.filter((r) => text(r.fieldsHelper)).map((r) => r.name) : []);
  if (!TYPE_NAME.test(d.type || "")) p.push([0, "Type name: vendor.model in lower case, e.g. acme.dmm100"]);
  if (!/^\d+\.\d+\.\d+$/.test(d.version || "")) p.push([0, "Version: three numbers, e.g. 1.0.0"]);

  t.connection = { eos: new Lit(EOS[d.eos] || EOS.LF), write_termination: new Lit(TERMS[d.wterm] || TERMS.LF),
    timeout: text(d.timeout), delay: text(d.delay) };
  if (text(d.probe)) {
    t.identify = { probe: d.probe.trim(), match: text(d.match) };
    if (!text(d.match)) p.push([1, "Identify: give the pattern its answer must match"]);
    else regex(1, "Identify pattern", d.match);
    if (!text(d.sample)) p.push([1, "Identify: give the instrument's answer, so the simulator can answer the same"]);
  }
  if (text(d.errq)) {
    const codes = [];
    for (const l of lines(d.codes)) {
      const m = l.match(/^([-+]?\d+)\s*[:=]\s*(.+)$/);
      if (m) codes.push(Number(m[1]) + ": " + str(m[2].trim()));
      else p.push([1, "Error codes: write each line as NUMBER = meaning (not '" + l + "')"]);
    }
    t.errors = { query: d.errq.trim(), none: text(d.errnone), check_after_set: d.check || undefined,
      codes: codes.length ? new Lit("{" + codes.join(", ") + "}") : undefined };
    if (!text(d.errnone)) p.push([1, "Errors: give the pattern of the \"no error\" answer"]);
    else regex(1, "No-error pattern", d.errnone);
  }
  if (lines(d.init).length) t.init = lines(d.init);

  if (d.useChannels) {
    const list = {};
    if (!d.channels.length) p.push([2, "Channels: add at least one, or turn channels off"]);
    for (const c of d.channels) {
      if (!c.name || !KEY.test(c.name)) { p.push([2, "Channel '" + (c.name || "") + "': names are letters, digits and _, starting with a letter (CH1, not 1)"]); continue; }
      const o = { label: text(c.label), n: numOr(c.n) };
      for (const a of String(c.attrs || "").split(/[\s,]+/).filter(Boolean)) {
        const m = a.match(/^([A-Za-z_]\w*)=(.+)$/);
        if (m) o[m[1]] = numOr(m[2]);
        else p.push([2, "Channel " + c.name + ": write attributes as name=value (not '" + a + "')"]);
      }
      list[c.name] = o;
    }
    t.channels = { select: text(d.select), list };
  }

  const controls = {};
  d.controls.forEach((c, i) => {
    const what = "Control " + (c.name || "#" + (i + 1));
    if (!named(3, "Control", c.name)) return;
    const o = { kind: c.kind, per_channel: perChannel(3, what, c), label: text(c.label),
      unit: c.kind === "number" ? text(c.unit) : undefined, description: text(c.description) };
    if (c.kind === "number") {
      Object.assign(o, { resolution: numOr(c.resolution), min: numOr(c.min), max: numOr(c.max), format: text(c.format) });
      if (typeof o.min === "number" && typeof o.max === "number" && o.min > o.max) p.push([3, what + ": min is above max"]);
    }
    o.set = text(c.set);
    o.get = text(c.get);
    if (!o.set) p.push([3, what + ": needs a set command (a value that can only be read is a readout)"]);
    else if (!o.set.includes("{value}")) p.push([3, what + ": the set command has no {value}"]);
    if (c.kind === "text" && o.get) o.parse = "text";
    const encoded = H && (text(c.encodeHelper) || text(c.inverseHelper));
    if (encoded) {
      o.encode = { helper: text(c.encodeHelper), inverse: text(c.inverseHelper), pattern: text(c.encodePattern) };
      if (!o.encode.helper || !o.encode.inverse) p.push([3, what + ": an encode helper needs both functions, value to text and text to value"]);
      else { fnName(3, what, o.encode.helper); fnName(3, what, o.encode.inverse); }
      if (o.encode.pattern) regex(3, what + " token pattern", o.encode.pattern);
      delete o.format;
    }
    if (H && text(c.readbackReadout)) {
      o.readback = { readout: c.readbackReadout.trim(), field: text(c.readbackField) };
      if (!o.readback.field) p.push([3, what + ": name the field of " + o.readback.readout + " it is read back from"]);
      if (!fieldReadouts.has(o.readback.readout)) p.push([3, what + ": readout " + o.readback.readout + " has no fields helper (step 5)"]);
    }
    if (c.kind === "bool" && !encoded && (text(c.on) || text(c.off))) o.values = { on: text(c.on) || "1", off: text(c.off) || "0" };
    if (c.kind === "enum") {
      o.options = new Map();
      if (!c.options.length) p.push([3, what + ": add the choices"]);
      for (const op of c.options) {
        const n = String(op.name || "").trim();
        if (!n) { p.push([3, what + ": a choice has no name"]); continue; }
        if (o.options.has(n)) p.push([3, what + ": choice " + n + " is listed twice"]);
        o.options.set(n, { label: text(op.label), token: text(op.token), response: numOr(op.response), match: text(op.match) });
        if (text(op.match)) regex(3, what + " choice " + n + " pattern", op.match);
      }
    }
    controls[c.name] = o;
  });
  if (Object.keys(controls).length) t.controls = controls;

  const readouts = {}, simReadouts = {};
  d.readouts.forEach((r, i) => {
    const what = "Readout " + (r.name || "#" + (i + 1));
    if (!named(4, "Readout", r.name)) return;
    const o = { label: text(r.label), unit: text(r.unit), description: text(r.description), per_channel: perChannel(4, what, r) };
    if (r.source === "read") o.read = true;
    else { o.query = text(r.query); if (!o.query) p.push([4, what + ": give the query that reads it"]); }
    if (r.trigger) o.trigger = "get";
    if (r.parse === "helper") {
      if (!H) p.push([4, what + ": parsed by a helper, but the type has no helper module (step 7)"]);
      if (!text(r.parseHelper)) p.push([4, what + ": name the helper function that parses it"]);
      else o.parse = { helper: fnName(4, what, r.parseHelper.trim()) };
    } else if (r.parse === "regex") {
      o.parse = { regex: r.regex || "", as: "number" };
      if (!text(r.regex)) p.push([4, what + ": give the regular expression"]); else regex(4, what + " pattern", r.regex);
    } else if (r.parse !== "number") o.parse = r.parse;
    o.poll = text(r.poll);
    o.overload = numOr(r.overload);
    if (H && text(r.fieldsHelper)) o.fields = { helper: fnName(4, what, r.fieldsHelper.trim()) };
    readouts[r.name] = o;
    if (H && text(r.simHelper)) simReadouts[r.name] = { helper: fnName(4, what, r.simHelper.trim()) };
    else if (text(r.simFollows)) simReadouts[r.name] = { follows: r.simFollows.trim() };
    else if (text(r.simValue)) {
      simReadouts[r.name] = { value: r.parse === "text" ? String(r.simValue) : numOr(r.simValue),
        noise: r.parse === "text" ? undefined : numOr(r.simNoise) };
    }
  });
  if (Object.keys(readouts).length) t.readouts = readouts;

  const actions = {};
  d.actions.forEach((a, i) => {
    const what = "Action " + (a.name || "#" + (i + 1));
    if (!named(5, "Action", a.name)) return;
    const send = lines(a.send);
    if (!send.length) p.push([5, what + ": give the commands it sends"]);
    actions[a.name] = { label: text(a.label), description: text(a.description), per_channel: perChannel(5, what, a),
      send, confirm: a.confirm || undefined, refresh: a.refresh || undefined, resets: a.resets || undefined };
  });
  if (Object.keys(actions).length) t.actions = actions;
  if (!names.size) p.push([3, "Add at least one control, readout or action"]);

  const sim = { identity: t.identify ? text(d.sample) : undefined,
    readouts: Object.keys(simReadouts).length ? simReadouts : undefined };
  if (sim.identity || sim.readouts) t.sim = sim;
  if (H) {
    const src = String(d.helpers || "");
    const uses = slotUses(t);
    if (!src.trim()) p.push([HELPERS_STEP, "Helpers: write or upload the helper module, or turn helpers off"]);
    if (!uses.length) p.push([HELPERS_STEP, "Helpers: no control or readout uses a helper function (steps 4 and 5)"]);
    for (const fn of new Set(uses.map((u) => u.fn))) {
      if (src.trim() && KEY.test(fn) && !new RegExp("^def\\s+" + fn + "\\s*\\(", "m").test(src)) {
        p.push([HELPERS_STEP, "Helpers: the module has no function " + fn + " (Insert stubs adds one)"]);
      }
    }
  }
  return { type: t, problems: p, helpers: H ? String(d.helpers || "") : undefined };
}

// -- the view -------------------------------------------------------------------------------------

function field(label, input, help) {
  // A checkbox brings its own label: nested labels would toggle it twice.
  return h(input && input.tagName === "LABEL" ? "div" : "label", { class: "field" }, h("span", { class: "flabel" }, label), input,
    help ? h("span", { class: "fhelp" }, help) : "");
}

function loadDraft() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE));
    if (saved && typeof saved === "object") return Object.assign(blank(), saved);
  } catch { /* none */ }
  return blank();
}

export class TypeWizard {
  constructor(app) {
    this.app = app;
    this.d = loadDraft();
    if (!this.d.pad && app.prefs.raw) Object.assign(this.d, { board: String(app.prefs.raw.board), pad: String(app.prefs.raw.pad) });
    this.el = h("section", { class: "view wizard" });
    this.reportBox = h("div");
    this.render();
  }

  destroy() { this.save(); }

  save() { try { localStorage.setItem(STORE, JSON.stringify(this.d)); } catch { /* private mode */ } }

  go(n) {
    this.d.step = n;
    this.save();
    clear(this.reportBox);
    this.render();
    window.scrollTo(0, 0);
  }

  reset() {
    if (!window.confirm("Throw away this draft and start again?")) return;
    this.d = blank();
    this.go(0);
  }

  render() {
    const d = this.d;
    const [id] = STEPS[d.step];
    clear(this.el).append(h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h2", null, "New device type"), h("span", { class: "spacer" }),
        h("span", { class: "muted small" }, "The draft is kept in this browser"),
        h("button", { onclick: () => this.reset() }, "Start over"),
        h("a", { class: "button", href: "#/types" }, "Close")),
      h("ol", { class: "wsteps" }, STEPS.map(([, title], i) => h("li", { class: i === d.step ? "cur" : "" },
        h("button", { class: "link", onclick: () => this.go(i) }, (i + 1) + ". " + title)))),
      h("div", { class: "wbody" }, this["step_" + id]()),
      h("div", { class: "btns wnav" },
        d.step > 0 ? h("button", { onclick: () => this.go(d.step - 1) }, "← Back") : "",
        h("span", { class: "spacer" }),
        d.step < STEPS.length - 1 ? h("button", { class: "primary", onclick: () => this.go(d.step + 1) }, "Next: " + STEPS[d.step + 1][1] + " →") : "")),
    this.reportBox);
  }

  // bound inputs: each edit is saved; `after` runs after the change, `rerender` redraws the step
  inp(o, k, attrs = {}, after) {
    return h("input", Object.assign({ type: "text", value: o[k] == null ? "" : o[k], spellcheck: "false" }, attrs, {
      oninput: (e) => { o[k] = e.target.value; if (after) after(); this.save(); } }));
  }

  area(o, k, rows, attrs = {}) {
    return h("textarea", Object.assign({ rows, spellcheck: "false" }, attrs, {
      oninput: (e) => { o[k] = e.target.value; this.save(); } }), o[k] || "");
  }

  chk(o, k, label, rerender) {
    return h("label", { class: "wchk" }, h("input", { type: "checkbox", checked: !!o[k],
      onchange: (e) => { o[k] = e.target.checked; this.save(); if (rerender) this.render(); } }), " " + label);
  }

  sel(o, k, choices, rerender) {
    return h("select", { onchange: (e) => { o[k] = e.target.value; this.save(); if (rerender) this.render(); } },
      choices.map(([v, label]) => h("option", { value: v, selected: o[k] === v }, label)));
  }

  // "Ask": send a query to the instrument at the address on step 2 and show the answer.
  ask(command, o, k, after) {
    // control characters shown as escapes (\r, \n), quotes as they are
    const shown = (a) => a ? "→ " + JSON.stringify(a).slice(1, -1).replace(/\\"/g, "\"") : "";
    const out = h("span", { class: "wanswer mono small" }, shown(o[k]));
    const button = h("button", { class: "small", type: "button",
      title: "Send this query to the instrument at the address on step 2, and show the answer",
      onclick: async (e) => {
        e.preventDefault();
        const cmd = String(command() || "").trim();
        if (!cmd) { toast("Type the query first", "error"); return; }
        if (String(this.d.pad).trim() === "") { toast("Give the instrument's address on step 2 first", "error"); return; }
        button.disabled = true;
        try {
          const r = await this.app.client.request("raw.query",
            { board: Number(this.d.board) || 0, pad: Number(this.d.pad), data: cmd.replace(/\{channel[^}]*\}/g, ""), timeout: 5 });
          o[k] = String(r.data).replace(/[\r\n]+$/, "");
          out.textContent = shown(o[k]);
          this.save();
          if (after) after(o[k]);
        } catch (err) {
          out.textContent = "✕ " + errText(err);
        } finally {
          button.disabled = false;
        }
      } }, "Ask");
    return h("span", { class: "wask" }, button, out);
  }

  help(...parts) { return h("p", { class: "whelp" }, ...parts); }

  itemCard(list, i, title, body) {
    const move = (j) => { const [x] = list.splice(i, 1); list.splice(j, 0, x); this.save(); this.render(); };
    return h("div", { class: "witem" },
      h("div", { class: "card-head" }, h("h3", null, title), h("span", { class: "spacer" }),
        i > 0 ? h("button", { class: "small", title: "Move up", onclick: () => move(i - 1) }, "↑") : "",
        i < list.length - 1 ? h("button", { class: "small", title: "Move down", onclick: () => move(i + 1) }, "↓") : "",
        h("button", { class: "small", onclick: () => { list.splice(i, 1); this.save(); this.render(); } }, "Remove")),
      body);
  }

  // -- 1. instrument --
  step_instrument() {
    const d = this.d;
    const auto = () => {
      if (!d.typeEdited) { d.type = autoType(d); if (this.typeIn) this.typeIn.value = d.type; }
      if (this.titleIn) this.titleIn.placeholder = [d.manufacturer, d.model].filter(Boolean).join(" ") || "ACME DMM-100 Multimeter";
    };
    this.typeIn = this.inp(d, "type", { class: "mono", placeholder: "acme.dmm100" }, () => { d.typeEdited = true; });
    this.titleIn = this.inp(d, "title");
    const el = [
      this.help("Have the instrument's programming manual open: you'll copy commands and answers from it. ",
        "Fill in its worksheet first if you can (", docRef(GUIDE, "Adding a device, step 1", "1-collect-the-manual-and-fill-in-the-worksheet"),
        "). Nothing here touches an instrument, apart from the Ask buttons, which send the query you typed."),
      h("div", { class: "fgrid" },
        field("Manufacturer", this.inp(d, "manufacturer", { placeholder: "ACME" }, auto)),
        field("Model", this.inp(d, "model", { placeholder: "DMM-100" }, auto)),
        field("Type name", this.typeIn, "vendor.model in lower case: how instances and scripts refer to it"),
        field("Version", this.inp(d, "version", { class: "mono" }), "1.0.0 for a new type; a published version never changes"),
        field("Title", this.titleIn, "shown in lists")),
      field("Description", this.area(d, "description", 3, { placeholder: "What it is, and anything a user should know: settings that can't be read back, what taking a reading does to it." })),
      field("References", this.area(d, "references", 2, { placeholder: "ACME DMM-100 Programming Manual, part 1234-5678, chapter 4" }), "one per line: the manuals you used"),
      this.help("See ", docRef(FMT, "Identity and versioning", "4-identity-and-versioning"), "."),
    ];
    auto();
    return el;
  }

  // -- 2. talking to it --
  step_talk() {
    const d = this.d;
    const apply = (k) => {
      const s = STYLES[k];
      Object.assign(d, { style: k, wterm: s.wterm, eos: s.eos, timeout: s.timeout, probe: s.probe, errq: s.errq, errnone: s.errnone, check: s.check });
      if (k === "talk" && !d.readouts.length) d.readouts.push(Object.assign(newReadout(), { name: "reading", label: "Reading", source: "read" }));
      this.save();
      this.render();
    };
    const matchIn = this.inp(d, "match", { class: "mono", placeholder: "^ACME,DMM-100," });
    const sampleIn = this.inp(d, "sample", { class: "mono", placeholder: "ACME,DMM-100,0,1.0" });
    const fillMatch = () => { if (d.sample) { d.match = matchFrom(d.sample); matchIn.value = d.match; this.save(); } };
    return [
      this.help("What kind of instrument is it? This fills in typical settings; check each one against the manual."),
      h("div", { class: "wstyles" }, Object.entries(STYLES).map(([k, s]) =>
        h("button", { class: d.style === k ? "on" : "", onclick: () => apply(k) }, h("strong", null, s.label), h("span", { class: "muted small" }, s.what)))),
      h("h3", null, "The instrument (optional)"),
      this.help("Its GPIB address, if it is connected: the Ask buttons send a query there and show the answer. ",
        "They only send what you typed, so ask only queries (ending in ?) that don't change anything. ",
        "Raw GPIB → Find listeners shows what is on the bus."),
      h("div", { class: "fgrid" },
        field("Board", this.inp(d, "board", { class: "num", placeholder: "0" })),
        field("Address", this.inp(d, "pad", { class: "num", placeholder: "22" }))),
      h("h3", null, "Connection"),
      h("div", { class: "fgrid" },
        field("Commands end with", this.sel(d, "wterm", [["LF", "LF (\\n)"], ["CRLF", "CR LF (\\r\\n)"], ["CR", "CR (\\r)"], ["none", "nothing"]])),
        field("Answers end with", this.sel(d, "eos", [["LF", "LF (also CR LF)"], ["CR", "CR"], ["EOI", "EOI only (no terminator)"]]),
          "a read stops at this byte or at EOI"),
        field("Timeout", this.inp(d, "timeout", { class: "mono", placeholder: "5s" }), "longer than the slowest reading: 3s, 500ms, 1min"),
        field("Delay between commands", this.inp(d, "delay", { class: "mono", placeholder: "0" }), "only for instruments that lose commands")),
      this.help(docRef(FMT, "connection", "connection"), " in the format reference."),
      h("h3", null, "Identify"),
      this.help("A safe query that gives the model, and a pattern its answer must match. Leave the query empty if it has none (talk-only). ",
        "Older instruments may misread *IDN?: use the query from their manual (", docRef(FMT, "identify", "identify"), ")."),
      h("div", { class: "fgrid" },
        field("Query", h("span", { class: "wrow" }, this.inp(d, "probe", { class: "mono", placeholder: "*IDN?" }),
          this.ask(() => d.probe, d, "sample", () => { sampleIn.value = d.sample; if (!d.match) fillMatch(); }))),
        field("Its answer", sampleIn, "from the manual or the instrument; the simulator answers this"),
        field("Pattern the answer must match", h("span", { class: "wrow" }, matchIn,
          h("button", { class: "small", type: "button", onclick: fillMatch, title: "Make the pattern from the answer" }, "From the answer")),
          "a regular expression; keep the model, leave out serial numbers and firmware")),
      h("h3", null, "Errors"),
      this.help("The query that reads the instrument's errors, and a pattern for its \"no error\" answer. Leave it empty if there is none (",
        docRef(FMT, "errors", "errors"), ")."),
      h("div", { class: "fgrid" },
        field("Error query", h("span", { class: "wrow" }, this.inp(d, "errq", { class: "mono", placeholder: "SYST:ERR?" }), this.ask(() => d.errq, d, "errAnswer"))),
        field("\"No error\" pattern", this.inp(d, "errnone", { class: "mono", placeholder: "^\\+?0," }), "SCPI: ^\\+?0,   a plain 0: ^\\s*\\+?0\\s*$"),
        field("Check after every set", this.chk(d, "check", "read the error queue around each set; an error fails the set"),
          "for instruments with a real error queue")),
      field("Error codes (optional)", this.area(d, "codes", 3, { class: "mono", placeholder: "42 = voltage out of range" }), "one per line, NUMBER = meaning, from the manual's error table"),
      h("h3", null, "Sent when the server connects"),
      field("Initialisation commands (optional)", this.area(d, "init", 2, { class: "mono", placeholder: "END ALWAYS" }),
        "one per line, e.g. a command that makes the instrument assert EOI. Keep it to what the server needs; it doesn't run on every reading"),
    ];
  }

  // -- 3. channels --
  step_channels() {
    const d = this.d;
    const rows = d.channels.map((c, i) => h("tr", null,
      h("td", null, this.inp(c, "name", { class: "mono", placeholder: "CH1" })),
      h("td", null, this.inp(c, "label", { placeholder: "Channel 1" })),
      h("td", null, this.inp(c, "n", { class: "num", placeholder: "1" })),
      h("td", null, this.inp(c, "attrs", { class: "mono", placeholder: "vmax=6.18 imax=5.15" })),
      h("td", null, h("button", { class: "small", onclick: () => { d.channels.splice(i, 1); this.save(); this.render(); } }, "Remove"))));
    return [
      this.help("Only for instruments with several identical outputs or measurement channels, such as a triple power supply or a two-channel analyzer. ",
        "Items marked \"per channel\" on the next steps then exist once per channel (", docRef(FMT, "Channels", "7-channels"), ")."),
      this.chk(d, "useChannels", "This instrument has channels", true),
      d.useChannels ? [
        h("div", { class: "fgrid" },
          field("Select command (optional)", this.inp(d, "select", { class: "mono", placeholder: "INST:SEL {channel}" }),
            "makes {channel} current, for commands that don't name it. Not needed when every command names the channel ({channel.n})")),
        h("table", { class: "grid wtable" },
          h("thead", null, h("tr", null, ["Name", "Label", "Number (n)", "Other attributes", ""].map((x) => h("th", null, x)))),
          h("tbody", null, rows)),
        this.help("Use the name in commands as {channel} and the number as {channel.n}. Other attributes, such as limits, ",
          "can be used as bounds: max = {channel.vmax}."),
        h("div", { class: "btns" }, h("button", { onclick: () => { d.channels.push(newChannel()); this.save(); this.render(); } }, "Add a channel")),
      ] : "",
    ];
  }

  // -- 4. controls --
  step_controls() {
    const d = this.d;
    const add = (kind) => { d.controls.push(newControl(kind)); this.save(); this.render(); };
    return [
      this.help("A control is a setting you can change: it has a command that sets it, and ideally a query that reads it back. ",
        "Something that can only be read is a readout (next step). See ", docRef(FMT, "Controls", "8-controls"),
        " and the ", docRef(GUIDE, "cookbook", "translating-the-manual-a-cookbook"), " of manual phrases."),
      d.controls.map((c, i) => this.controlCard(c, i)),
      h("div", { class: "btns" }, h("span", { class: "muted small" }, "Add:"),
        KINDS.map(([k, label]) => h("button", { onclick: () => add(k) }, label))),
    ];
  }

  controlCard(c, i) {
    const d = this.d;
    const kind = KINDS.find(([k]) => k === c.kind) || KINDS[0];
    const f = [
      field("Name", this.inp(c, "name", { class: "mono", placeholder: c.kind === "bool" ? "output" : c.kind === "enum" ? "function" : "voltage" }),
        "letters, digits and _; used by clients and scripts"),
      field("Label", this.inp(c, "label", { placeholder: "as on the front panel" })),
      field("Kind", this.sel(c, "kind", KINDS, true)),
      field("Set command", this.inp(c, "set", { class: "mono", placeholder: c.kind === "enum" ? "FUNC {value}" : c.kind === "bool" ? "OUTP {value}" : "VOLT {value}" }),
        c.kind === "enum" ? "{value} becomes the chosen option's token" : c.kind === "bool" ? "{value} becomes the on or off text below" : "{value} becomes the value"),
      field("Query (optional)", h("span", { class: "wrow" }, this.inp(c, "get", { class: "mono", placeholder: c.kind === "bool" ? "OUTP?" : c.kind === "enum" ? "FUNC?" : "VOLT?" }),
        this.ask(() => c.get, c, "answer")), "reads it back; leave empty if the setting can't be queried (it then shows as assumed)"),
    ];
    if (c.kind === "number") {
      f.push(field("Unit", this.inp(c, "unit", { placeholder: "V" })),
        field("Minimum", this.inp(c, "min", { class: "mono", placeholder: d.useChannels ? "0 or {channel.vmin}" : "0" })),
        field("Maximum", this.inp(c, "max", { class: "mono", placeholder: d.useChannels ? "6.18 or {channel.vmax}" : "6.18" }), "values outside are refused before anything is sent"),
        field("Step (resolution)", this.inp(c, "resolution", { class: "mono", placeholder: "0.001" }), "arrow-key step and decimals shown"),
        field("Number format (optional)", this.inp(c, "format", { class: "mono", placeholder: "%.3f" }), "printf format, if the instrument wants fixed decimals"));
    }
    if (c.kind === "bool") {
      f.push(field("Text sent for on", this.inp(c, "on", { class: "mono", placeholder: "1" })),
        field("Text sent for off", this.inp(c, "off", { class: "mono", placeholder: "0" }), "answers 1/0 and ON/OFF are understood either way"));
    }
    if (d.useChannels) f.push(field("Channels", this.chk(c, "per_channel", "one per channel")));
    if (d.useHelpers) {
      const fr = d.readouts.filter((r) => r.name && r.fieldsHelper).map((r) => [r.name, r.name]);
      f.push(field("Encode helper (optional)", this.inp(c, "encodeHelper", { class: "mono", placeholder: "to_token" }),
          "a function that makes the text sent for {value}, when a format can't"),
        field("…and its inverse", this.inp(c, "inverseHelper", { class: "mono", placeholder: "from_token" }),
          "the text back to the value: for the simulator and checks"),
        field("Token pattern (optional)", this.inp(c, "encodePattern", { class: "mono", placeholder: "^#H[0-9A-F]{4}$" }),
          "a regular expression every encoded text must match"),
        field("Read back from (optional)", this.sel(c, "readbackReadout", [["", "its query"], ...fr], true),
          fr.length ? "a readout whose fields helper decodes the settings" : "add a fields helper to a readout first (step 5)"));
      if (c.readbackReadout) f.push(field("…its field", this.inp(c, "readbackField", { class: "mono", placeholder: c.name || "function" }), "a key of the dict the helper returns"));
    }
    const body = [h("div", { class: "fgrid" }, f),
      field("Description (optional)", this.inp(c, "description", { placeholder: "the tooltip: anything surprising about it" }))];
    if (c.kind === "enum") body.push(this.optionsTable(c));
    if (c.kind === "text") body.push(this.help("Text controls send what the user types. Prefer a choice (enum) when the manual lists the values."));
    return this.itemCard(d.controls, i, (c.name || "new control") + " · " + kind[1], body);
  }

  optionsTable(c) {
    const rows = c.options.map((op, i) => h("tr", null,
      h("td", null, this.inp(op, "name", { class: "mono", placeholder: "DCV" })),
      h("td", null, this.inp(op, "label", { placeholder: "DC volts" })),
      h("td", null, this.inp(op, "token", { class: "mono", placeholder: "the name" })),
      h("td", null, this.inp(op, "response", { class: "mono", placeholder: "the token" })),
      h("td", null, this.inp(op, "match", { class: "mono", placeholder: "(optional)" })),
      h("td", null, h("button", { class: "small", onclick: () => { c.options.splice(i, 1); this.save(); this.render(); } }, "Remove"))));
    return h("div", { class: "wopts" },
      h("h4", null, "Choices"),
      h("table", { class: "grid wtable" },
        h("thead", null, h("tr", null, ["Name", "Label", "Sent as (token)", "Query answer", "Answer pattern", ""].map((x) => h("th", null, x)))),
        h("tbody", null, rows)),
      this.help("The name is what users and scripts choose, e.g. DCV, OHM or 10.The token is what is sent for {value}; ",
        "the query answer is what the instrument says when it is set. Leave them empty when they equal the name. A number answer matches a ",
        "number (a query answering 1.0E+01 matches 10). Use a pattern for answers that vary (", docRef(FMT, "Enum options", "enum-options"), ")."),
      h("div", { class: "btns" }, h("button", { class: "small", onclick: () => { c.options.push(newOption()); this.save(); this.render(); } }, "Add a choice")));
  }

  // -- 5. readouts --
  step_readouts() {
    const d = this.d;
    return [
      this.help("A readout is a value the instrument reports: a measurement, a status register. Users can't set it. ",
        "The simulator values are what the simulated instrument answers (", docRef(FMT, "Readouts", "10-readouts"), ", ",
        docRef(FMT, "Parsing responses", "9-parsing-responses"), ", ", docRef(FMT, "Simulation", "17-simulation"), ")."),
      d.readouts.map((r, i) => this.readoutCard(r, i)),
      h("div", { class: "btns" }, h("button", { onclick: () => { d.readouts.push(newReadout()); this.save(); this.render(); } }, "Add a readout")),
    ];
  }

  readoutCard(r, i) {
    const d = this.d;
    const simIn = this.inp(r, "simValue", { class: "mono", placeholder: r.parse === "text" ? "the answer text" : "1.234567" });
    const fillSim = (a) => {
      if (r.simValue) return;
      r.simValue = r.parse === "text" ? a.trim() : firstNumber(a);
      simIn.value = r.simValue;
    };
    const f = [
      field("Name", this.inp(r, "name", { class: "mono", placeholder: "reading" })),
      field("Label", this.inp(r, "label", { placeholder: "Reading" })),
      field("Read by", this.sel(r, "source", [["query", "sending a query"], ["read", "just reading (talk only)"]], true)),
    ];
    if (r.source === "query") {
      f.push(field("Query", h("span", { class: "wrow" }, this.inp(r, "query", { class: "mono", placeholder: "READ?" }), this.ask(() => r.query, r, "answer", fillSim)),
        "some queries take a reading or change the mode: check the manual before asking"));
    }
    f.push(field("Answer is read as", this.sel(r, "parse", d.useHelpers || r.parse === "helper"
      ? [...PARSES, ["helper", "a helper function"]] : PARSES, true)));
    if (r.parse === "helper") f.push(field("Parse helper", this.inp(r, "parseHelper", { class: "mono", placeholder: "parse_reading" }), "the answer text to the value"));
    if (r.parse === "regex") f.push(field("Regular expression", this.inp(r, "regex", { class: "mono", placeholder: "VOUT\\s+(\\S+)" }), "group 1 is the number"));
    f.push(field("Unit", this.inp(r, "unit", { placeholder: "V" })),
      field("Poll every (optional)", this.inp(r, "poll", { class: "mono", placeholder: "2s" }), "while someone watches; empty = on demand"),
      field("Overload value (optional)", this.inp(r, "overload", { class: "mono", placeholder: "9.9e37" }), "the reading the instrument gives on overload"),
      field("Trigger", this.chk(r, "trigger", "send a GPIB trigger (GET) first")));
    if (d.useChannels) f.push(field("Channels", this.chk(r, "per_channel", "one per channel")));
    f.push(field("Simulator answers", simIn, r.parse === "text" ? "text, e.g. a status byte" : "a number"));
    if (r.parse !== "text") f.push(field("Simulator noise", this.inp(r, "simNoise", { class: "mono", placeholder: "0.000005" }), "random +/- amount"));
    f.push(field("…or the value of control", this.inp(r, "simFollows", { class: "mono", placeholder: "voltage" }), "e.g. a measured voltage that follows the setting"));
    if (d.useHelpers) {
      f.push(field("Fields helper (optional)", this.inp(r, "fieldsHelper", { class: "mono", placeholder: "decode_status" }),
          "decodes the reading into named settings, which controls read back (step 4)"),
        field("…or the simulator's helper", this.inp(r, "simHelper", { class: "mono", placeholder: "encode_status" }),
          "builds the simulated answer from the simulated settings"));
    }
    return this.itemCard(d.readouts, i, r.name || "new readout", [h("div", { class: "fgrid" }, f),
      field("Description (optional)", this.inp(r, "description", { placeholder: "e.g. what taking a reading does to the instrument" }))]);
  }

  // -- 6. actions --
  step_actions() {
    const d = this.d;
    const reset = () => {
      d.actions.push(Object.assign(newAction(), { name: "reset", label: "Reset", send: "*RST", confirm: true, refresh: true, resets: true }));
      this.save();
      this.render();
    };
    return [
      this.help("An action is a command with no value: reset, self-test, calibration, clear (", docRef(FMT, "Actions", "13-actions"), ")."),
      d.actions.map((a, i) => this.itemCard(d.actions, i, a.name || "new action", [
        h("div", { class: "fgrid" },
          field("Name", this.inp(a, "name", { class: "mono", placeholder: "reset" })),
          field("Label", this.inp(a, "label", { placeholder: "Reset" })),
          d.useChannels ? field("Channels", this.chk(a, "per_channel", "takes a channel")) : ""),
        field("Commands", this.area(a, "send", 2, { class: "mono", placeholder: "*RST" }), "one per line, sent in order"),
        h("div", { class: "btns" },
          this.chk(a, "confirm", "ask first (changes outputs, loses settings or takes long)"),
          this.chk(a, "refresh", "read the settings again afterwards"),
          this.chk(a, "resets", "returns to power-on settings")),
        field("Description (optional)", this.inp(a, "description", { placeholder: "shown in the confirmation" }))])),
      h("div", { class: "btns" },
        h("button", { onclick: () => { d.actions.push(newAction()); this.save(); this.render(); } }, "Add an action"),
        d.actions.some((a) => a.name === "reset") ? "" : h("button", { onclick: reset }, "Add a *RST reset")),
    ];
  }

  // -- 7. helpers --
  step_helpers() {
    const d = this.d;
    const el = [
      this.help("Most instruments need none of this. A helper module is a few Python functions for what the YAML can't say: ",
        "a value sent in an odd encoding, an answer no pattern can read, or status bytes whose layout needs rules checked ",
        "before they are trusted. The server runs them in a sandbox; each one is named on the control or readout it serves (",
        docRef(FMT, "Helpers", "20-helpers"), ", ", docRef(GUIDE, "When the YAML can't express it", "when-the-yaml-cant-express-it"), ")."),
      this.chk(d, "useHelpers", "This type has a helper module", true),
    ];
    if (!d.useHelpers) {
      if (d.helpers.trim()) el.push(this.help("The module you wrote is kept in the draft, but not used while this is off."));
      return el;
    }
    const uses = slotUses(buildType(d).type);
    el.push(
      h("h3", null, "Where the type uses it"),
      uses.length ? h("table", { class: "grid wtable" },
        h("thead", null, h("tr", null, ["Function", "Slot", "Used by", "Returns"].map((x) => h("th", null, x)))),
        h("tbody", null, uses.map((u) => h("tr", null, h("td", { class: "mono" }, u.fn), h("td", null, u.kind), h("td", { class: "mono" }, u.where),
          h("td", { class: "muted small" }, {
            encode: "the text sent for {value}", inverse: "the value for a text", parse: "the value",
            fields: "a dict" + (u.fields && u.fields.length ? ": " + u.fields.join(", ") : ""), sim: "the simulated answer" }[u.kind])))))
        : this.help("Nothing yet: name helper functions on the controls (encode, read back from) and readouts (parse, fields, simulator) on steps 4 and 5."),
      h("h3", null, "The module"),
      helperPanel(this.app.client, {
        get: () => d.helpers, set: (v) => { d.helpers = v; this.save(); },
        uses: () => slotUses(buildType(d).type), name: () => (d.type || "type") + "-" + d.version }));
    return el;
  }

  // -- 8. check and save --
  step_finish() {
    const { type, problems, helpers } = buildType(this.d);
    const yaml = toYaml(type);
    const msgs = h("div", { class: "msgs" });
    const message = h("input", { type: "text", class: "wide", placeholder: "what this is (saved in the history)", value: "First version, from the manual" });
    const c = this.app.client;
    const validate = async () => {
      try {
        const v = await c.request("types.validate", { yaml, helpers });
        clear(msgs).append(v.valid
          ? h("div", null, h("p", { class: "ok" }, "Valid: " + v.ref + (v.exists ? " — this version already exists; change the version on step 1" : "")), helperReport(v.helpers))
          : h("div", { class: "error" }, h("p", null, "Not valid (each line is path: problem):"), h("ul", null, v.errors.map((e) => h("li", { class: "mono" }, e)))));
        return v;
      } catch (e) { toast(errText(e), "error"); return null; }
    };
    const test = async (e) => {
      const v = await validate();
      if (!v || !v.valid) return;
      e.target.disabled = true;
      try {
        const r = await c.request("types.test", { yaml, helpers });
        clear(this.reportBox).append(reportView(r, "Simulator test of the draft"),
          h("p", { class: "muted small" }, "The simulator is built from the draft, so a pass shows the type is consistent, not that the commands are right: ",
            "compare the commands sent with the manual (", docRef("simulation-and-testing.md", "Simulation and testing"), ")."));
        this.reportBox.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (err) { toast(errText(err), "error"); } finally { e.target.disabled = false; }
    };
    const save = async () => {
      const v = await validate();
      if (!v || !v.valid) return;
      if (v.exists) return;
      try {
        const p = await c.request("types.put", { yaml, helpers, message: message.value.trim() || undefined });
        toast(p.added ? "Saved " + p.ref : p.ref + " is unchanged", "ok");
        this.app.forgetModels();
        location.hash = "#/types/" + encodeURIComponent(p.ref);
      } catch (e) { clear(msgs).append(h("div", { class: "error" }, h("p", null, errText(e)))); }
    };
    const edit = () => {
      try {
        sessionStorage.setItem(DRAFT, yaml);
        if (helpers != null) sessionStorage.setItem(HELPERS_DRAFT, helpers); else sessionStorage.removeItem(HELPERS_DRAFT);
      } catch { /* */ }
      location.hash = "#/types/new?draft=wizard";
    };
    return [
      problems.length
        ? h("div", { class: "wproblems" }, h("h3", null, "To finish"), h("ul", null, problems.map(([step, m]) =>
          h("li", null, m, " ", h("button", { class: "link small", onclick: () => this.go(step) }, "(" + STEPS[step][1] + ")")))))
        : h("p", { class: "ok" }, "Nothing missing that the wizard can see. Validate and test it in the simulator, then save it."),
      h("h3", null, "The type"),
      h("pre", { class: "yaml" }, yaml),
      helpers != null ? [h("h3", null, "Its helper module"), h("pre", { class: "yaml" }, helpers || "(empty)")] : "",
      msgs,
      h("div", { class: "btns" }, message,
        h("button", { onclick: validate }, "Validate"),
        h("button", { onclick: test, title: "Validate, then run the draft against a simulated instrument (nothing is saved)" }, "Test in simulator"),
        h("button", { onclick: edit, title: "Continue in the YAML editor, for what the wizard doesn't cover" }, "Open in editor"),
        h("button", { onclick: () => download((type.type || "type") + "-" + type.version + ".yaml", yaml) }, "Download"),
        helpers != null ? h("button", { onclick: () => download((type.type || "type") + "-" + type.version + ".helpers.py", helpers) }, "Download .py") : "",
        h("button", { class: "primary", onclick: save }, "Save")),
      h("h3", null, "Next"),
      h("ul", { class: "whelp" },
        h("li", null, "After saving: on the type's page, ", h("strong", null, "Simulate instrument"), " makes a simulated one to try; then add the real one and press ",
          h("strong", null, "Check"), " (", docRef(GUIDE, "steps 7 and 8", "7-try-it-as-a-simulated-instrument"), ")."),
        h("li", null, "Not in the wizard, for the editor: a menu grouping items into cards (", docRef(FMT, "menu", "menu"), "), roles for test scripts (",
          docRef(FMT, "Roles", "16-roles-for-test-scripts"), "), settings decoded from status bytes by bit cases (", docRef(FMT, "infer and readback", "11-settings-decoded-from-status-readouts"),
          "), helper parameters and needs, traces and binary blocks, accuracy, rereads, wait and assumes."),
        h("li", null, "Later changes are made in the editor (", h("strong", null, "Edit as new version…"), " on the type's page). The wizard only makes new types.")),
    ];
  }
}
