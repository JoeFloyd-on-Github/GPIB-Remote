// The oscilloscope's screen: draws all enabled channels time-aligned on one graticule,
// each with its own vertical scale (V/div), position (divisions), and offset (V), or scaled
// from raw ADC counts via waveform preamble fields (ymult, yoff, yzero, xincr, xzero, pt_off).
// The type's `display` section (kind: oscilloscope) names the readouts and settings used.

import { h, clear, numText, download, errText } from "./util.js";

const CH_COLORS_LIGHT = ["#b45309", "#0369a1", "#a21caf", "#15803d"];
const CH_COLORS_DARK  = ["#facc15", "#38bdf8", "#e879f9", "#4ade80"];
const MATH_COLORS_LIGHT = ["#dc2626", "#ea580c", "#7c3aed"];
const MATH_COLORS_DARK  = ["#f87171", "#fb923c", "#a78bfa"];
const SETTINGS_EVERY = 5000;        // ms between re-reads of scope settings while live

export function siText(v, unit) {
  if (v == null || !isFinite(v)) return "?";
  const a = Math.abs(v);
  if (a === 0) return "0" + (unit ? " " + unit : "");
  const [d, p] = a >= 1e9 ? [1e9, "G"] : a >= 1e6 ? [1e6, "M"] : a >= 1e3 ? [1e3, "k"]
    : a >= 1 ? [1, ""] : a >= 1e-3 ? [1e-3, "m"] : a >= 1e-6 ? [1e-6, "µ"]
    : a >= 1e-9 ? [1e-9, "n"] : [1e-12, "p"];
  return numText(Number((v / d).toPrecision(4))) + " " + p + (unit || "");
}

function parseSiNum(text) {
  const s = String(text || "").trim().replace(/\/div$/i, "").replace(/(?:div|V|s|Hz)$/i, "").trim();
  const m = s.match(/^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([pnuµmkMG]?)$/);
  if (!m) return NaN;
  const mult = { "": 1, p: 1e-12, n: 1e-9, u: 1e-6, "µ": 1e-6, m: 1e-3, k: 1e3, M: 1e6, G: 1e9 }[m[2]] || 1;
  return Number(m[1]) * mult;
}

function step125(val, dir, lo, hi) {
  const cur = isFinite(val) && val > 0 ? val : 1;
  const exp = Math.floor(Math.log10(cur));
  const base = Math.pow(10, exp);
  const norm = cur / base;
  const seq = [1, 2, 5];
  let idx = 0;
  for (let i = 0; i < seq.length; i++) {
    if (Math.abs(norm - seq[i]) < Math.abs(norm - seq[idx])) idx = i;
  }
  let next;
  if (dir > 0) {
    if (norm < seq[idx] * 0.98) next = seq[idx] * base;
    else next = idx < 2 ? seq[idx + 1] * base : 10 * base;
  } else {
    if (norm > seq[idx] * 1.02) next = seq[idx] * base;
    else next = idx > 0 ? seq[idx - 1] * base : 0.5 * base;
  }
  next = Number(next.toPrecision(3));
  if (lo != null && next < lo) next = lo;
  if (hi != null && next > hi) next = hi;
  return next;
}

export class ScopeDisplay {
  constructor(view) {
    this.view = view;
    this.d = view.model.display;
    this.channels = Object.keys(view.model.channels || {}).length ? Object.keys(view.model.channels) : [null];
    this.math = Array.isArray(this.d.math) ? this.d.math : [];
    this.data = new Map();          // trace id (channel or math.name) -> {volts, times, t}
    this.hover = null;              // {x, y} pointer position in canvas CSS px
    this.live = false;              // opt-in per page load so background/unviewed scopes don't starve the GPIB bus
    this.xyMode = !!view.app.prefs.scopeXY;
    this.xyX = view.app.prefs.scopeXYX || this.channels[0] || "CH1";
    this.xyY = view.app.prefs.scopeXYY || this.channels[1] || this.channels[0] || "CH2";
    this.showTable = false;
    this.settingsAt = 0;
    this.selCh = this.channels[0] || null;
    this._dragTrig = null;          // {ch, level, moved} while dragging trigger handle
    this._trigGeom = null;          // {padL, padT, gw, gh, w, divY, ch, ty, clampedTy}
    this._suppressClick = false;
    this._wfTimer = null;
    this.status = h("span", { class: "muted small" });
    this.legend = h("div", { class: "scope-legend" });
    this.ctrlBar = this._buildControlBar();
    this.liveBtn = h("button", { class: "small", onclick: () => this.setLive(!this.live),
      title: "Read enabled channels' waveforms continuously while this page is open" }, "Live");
    this.xyBtn = h("button", { class: "small", onclick: () => this.setXY(!this.xyMode),
      title: "Plot X-Y (one channel in V/div vs another in V/div)" }, "X-Y");
    this.xyXSel = h("select", { class: "small", hidden: !this.xyMode, onchange: () => {
      this.xyX = this.xyXSel.value; this.view.app.prefs.scopeXYX = this.xyX; this.redraw();
    } }, this.channels.map((c) => h("option", { value: c, selected: c === this.xyX }, "X: " + c)));
    this.xyYSel = h("select", { class: "small", hidden: !this.xyMode, onchange: () => {
      this.xyY = this.xyYSel.value; this.view.app.prefs.scopeXYY = this.xyY; this.redraw();
    } }, this.channels.map((c) => h("option", { value: c, selected: c === this.xyY }, "Y: " + c)));
    this.cursors = !!view.app.prefs.scopeCursors;
    this.cursorA = 0.25;
    this.cursorB = 0.75;
    this.nextCursor = "A";
    this.curBtn = h("button", { class: "small", onclick: () => this.setCursors(!this.cursors),
      title: "Show A/B measurement cursors (click on the graticule to place A and B)" }, "Cursors");
    this.cursorBar = h("div", { class: "muted small", style: "margin-top:6px", hidden: !this.cursors });
    this.tableBtn = h("button", { class: "small", onclick: () => this.toggleTable() }, "Table");
    this.xyCanvas = h("canvas", { class: "scope-canvas" });
    this.xyWrap = h("div", { class: "vna-wrap", style: "margin-bottom:8px", hidden: !this.xyMode }, this.xyCanvas);
    this.canvas = h("canvas", { class: "scope-canvas" });
    this.tip = h("div", { class: "vna-tip", hidden: true });
    this.wrap = h("div", { class: "vna-wrap" }, this.canvas, this.tip);
    this.fftCanvas = h("canvas", { class: "scope-canvas" });
    this.fftTip = h("div", { class: "vna-tip", hidden: true });
    this.fftWrap = h("div", { class: "vna-wrap", style: "margin-top:8px", hidden: true }, this.fftCanvas, this.fftTip);
    this.tableBox = h("div", { class: "chart-table vna-table", hidden: true });
    this.el = h("div", { class: "card vna" },
      h("div", { class: "card-head" }, h("h2", null, "Oscilloscope"), this.status, h("span", { class: "spacer" }),
        this.liveBtn, this.curBtn, this.channels.length >= 2 ? this.xyBtn : "", this.xyXSel, this.xyYSel,
        h("button", { class: "small", onclick: () => this.readOnce(true), title: "Read enabled waveforms and settings once" }, "Read waveforms"),
        this.tableBtn,
        h("button", { class: "small", onclick: () => this.csv(), title: "Download time-aligned waveforms as CSV" }, "CSV")),
      this.legend,
      this.ctrlBar,
      this.xyWrap,
      this.wrap,
      this.cursorBar,
      this.fftWrap,
      this.tableBox);
    this.fftHover = null;
    this.fftCanvas.addEventListener("mousemove", (e) => {
      const r = this.fftCanvas.getBoundingClientRect();
      this.fftHover = { x: e.clientX - r.left, y: e.clientY - r.top };
      this.redraw();
    });
    this.fftCanvas.addEventListener("mouseleave", () => {
      this.fftHover = null;
      this.fftTip.hidden = true;
      this.redraw();
    });
    this.canvas.addEventListener("click", (e) => {
      if (this._suppressClick) { this._suppressClick = false; return; }
      if (!this.cursors) return;
      const r = this.canvas.getBoundingClientRect();
      const g = this._trigGeom || { padL: 44, gw: Math.max(1, r.width - 90) };
      const frac = Math.max(0, Math.min(1, (e.clientX - r.left - g.padL) / g.gw));
      if (this.nextCursor === "A") { this.cursorA = frac; this.nextCursor = "B"; }
      else { this.cursorB = frac; this.nextCursor = "A"; }
      this.redraw();
    });
    this.canvas.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || !this.d.trig_level) return;
      const r = this.canvas.getBoundingClientRect();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      if (!this._hitTrigger(mx, my)) return;
      if (this.view.lockedByOther && this.view.lockedByOther()) return;
      e.preventDefault();
      const level = this._yToTrigVolts(my);
      if (!isFinite(level)) return;
      this._dragTrig = { ch: this._trigGeom.ch, level, moved: false };
      this._suppressClick = true;
      this.canvas.style.cursor = "ns-resize";
      this.redraw();
    });
    this._onWinMove = (e) => {
      if (!this._dragTrig) return;
      const r = this.canvas.getBoundingClientRect();
      const my = e.clientY - r.top;
      const level = this._yToTrigVolts(my);
      if (isFinite(level)) {
        this._dragTrig.level = level;
        this._dragTrig.moved = true;
        this.redraw();
      }
    };
    this._onWinUp = () => {
      if (!this._dragTrig) return;
      const lvl = this._dragTrig.level;
      this._dragTrig = null;
      this.canvas.style.cursor = "";
      this.redraw();
      if (isFinite(lvl)) this._setCtrl(this.d.trig_level, null, lvl, false);
    };
    window.addEventListener("mousemove", this._onWinMove);
    window.addEventListener("mouseup", this._onWinUp);
    this.canvas.addEventListener("mousemove", (e) => {
      const r = this.canvas.getBoundingClientRect();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      this.hover = { x: mx, y: my };
      if (!this._dragTrig) {
        if (this._hitTrigger(mx, my)) this.canvas.style.cursor = "ns-resize";
        else if (this.cursors) this.canvas.style.cursor = "crosshair";
        else this.canvas.style.cursor = "";
      }
      this.redraw();
    });
    this.canvas.addEventListener("mouseleave", () => {
      this.hover = null;
      this.tip.hidden = true;
      if (!this._dragTrig) this.canvas.style.cursor = "";
      this.redraw();
    });
    this.ro = new ResizeObserver(() => {
      if (this._raf) return;
      this._raf = requestAnimationFrame(() => {
        this._raf = 0;
        const w = Math.max(320, this.wrap.clientWidth || 640);
        if (w !== this._lastW) this.redraw();
      });
    });
    this.ro.observe(this.wrap);
    this.mq = window.matchMedia("(prefers-color-scheme: dark)");
    this.onTheme = () => this.redraw();
    this.mq.addEventListener("change", this.onTheme);
    this.build();
    this.setCursors(this.cursors);
    this.setXY(this.xyMode);
    this.setLive(this.live);
    this.onVis = () => { if (!document.hidden && this.live && !this.running) this._loop(); };
    document.addEventListener("visibilitychange", this.onVis);
    if (!document.hidden && this.view.summary.online !== false) {
      this.readOnce(true).catch(() => {});
    }
  }

  destroy() {
    this.dead = true;
    this.live = false;
    if (this._wfTimer) clearTimeout(this._wfTimer);
    window.removeEventListener("mousemove", this._onWinMove);
    window.removeEventListener("mouseup", this._onWinUp);
    document.removeEventListener("visibilitychange", this.onVis);
    this.ro.disconnect();
    this.mq.removeEventListener("change", this.onTheme);
  }

  // -- state helpers ----------------------------------------------------------------------------
  key(name, ch) {
    const m = this.view.model, d = (m.controls || {})[name] || (m.readouts || {})[name];
    return ch && (!d || d.per_channel) ? ch + "." + name : name;
  }
  val(name, ch) {
    if (typeof name === "number") return name;
    if (!name) return null;
    const e = this.view.state[this.key(name, ch)];
    return e ? e.value : null;
  }
  enabled(ch) {
    if (!this.d.enabled) return true;
    const v = this.val(this.d.enabled, ch);
    return v !== false;
  }
  mathEnabled(m) {
    return m.enabled ? this.val(m.enabled, null) === true : true;
  }
  color(idx) {
    const pal = this.mq.matches ? CH_COLORS_DARK : CH_COLORS_LIGHT;
    return pal[idx % pal.length];
  }
  mathColor(idx) {
    const pal = this.mq.matches ? MATH_COLORS_DARK : MATH_COLORS_LIGHT;
    return pal[idx % pal.length];
  }

  build() {
    for (const ch of this.channels) this._ingest(ch);
    for (const m of this.math) this._ingestMath(m);
    this.redraw();
  }

  onEvent(key, entry) {
    if (!entry) return;
    const wfName = this.d.waveform;
    const matched = this.channels.filter((ch) => this.key(wfName, ch) === key);
    if (matched.length) {
      for (const ch of matched) this._ingest(ch);
      this.redraw();
      return;
    }
    const matchedMath = this.math.filter((m) => m.waveform === key);
    if (matchedMath.length) {
      for (const m of matchedMath) this._ingestMath(m);
      this.redraw();
      return;
    }
    // Settings or preamble updated: re-ingest & redraw
    const ro = this.view.model.readouts || {};
    const wpSources = [this.d.ymult, ...this.math.map((m) => m.ymult)]
      .map((n) => n && ro[n] && ro[n].decode ? ro[n].decode.readout : null).filter(Boolean);
    const relevant = [this.d.scale, this.d.position, this.d.offset, this.d.enabled,
      this.d.time_scale, this.d.time_position, this.d.trig_level, this.d.trig_source,
      this.d.ymult, this.d.yoff, this.d.yzero, this.d.xincr, this.d.xzero, this.d.pt_off,
      ...wpSources,
      ...this.math.flatMap((m) => [m.enabled, m.ymult, m.yoff, m.yzero, m.xincr, m.xzero, m.pt_off])].filter(Boolean);
    if (relevant.some((n) => key === n || key.endsWith("." + n))) {
      for (const ch of this.channels) this._ingest(ch);
      for (const m of this.math) this._ingestMath(m);
      this.redraw();
    }
  }

  _ingest(ch) {
    this._ingestSpec(ch, this.d, ch);
  }
  _ingestMath(m) {
    this._ingestSpec(m.name, m, null);
  }
  _ingestSpec(id, spec, ch) {
    const e = this.view.state[this.key(spec.waveform, ch)];
    if (!e || !Array.isArray(e.value) || !e.value.length) return;
    const raw = e.value;
    const ymult = spec.ymult ? Number(this.val(spec.ymult, ch)) : NaN;
    const yoff = spec.yoff ? Number(this.val(spec.yoff, ch) ?? 0) : 0;
    const yzero = spec.yzero ? Number(this.val(spec.yzero, ch) ?? 0) : 0;
    const scaleY = isFinite(ymult) && ymult > 0;
    const volts = raw.map((v) => v == null ? null : (scaleY ? (v - yoff) * ymult + yzero : Number(v)));

    const xincr = spec.xincr ? Number(this.val(spec.xincr, ch)) : NaN;
    const xzero = spec.xzero ? Number(this.val(spec.xzero, ch) ?? 0) : 0;
    const ptOff = spec.pt_off ? Number(this.val(spec.pt_off, ch) ?? 0) : 0;
    const divX = Number(this.d.divisions_x || 10);
    const ts = Number(this.val(this.d.time_scale, null));
    const tpDiv = Number(this.val(this.d.time_position, null) ?? 50) / Number(this.d.time_position_per_division || 10);
    const n = volts.length;
    const times = new Array(n);
    if (isFinite(xincr) && xincr > 0) {
      for (let i = 0; i < n; i++) times[i] = (i - ptOff) * xincr + xzero;
    } else if (isFinite(ts) && ts > 0) {
      for (let i = 0; i < n; i++) times[i] = ((i / Math.max(1, n - 1)) * divX - tpDiv) * ts;
    } else {
      for (let i = 0; i < n; i++) times[i] = i;
    }
    let isFreq = spec !== this.d && isFinite(xincr) && xincr >= 1;
    let yUnit = isFreq ? "dB" : "V";
    const ymDef = spec.ymult ? (this.view.model.readouts || {})[spec.ymult] : null;
    const wpName = ymDef && ymDef.decode ? ymDef.decode.readout : null;
    const wpStr = wpName ? String((this.view.state[this.key(wpName, ch)] || {}).value || "") : "";
    if (wpStr.includes(';"Hz";')) { isFreq = true; }
    const mUnit = wpStr.match(/;"(Hz|s)";[^;]*;[^;]*;[^;]*;"([^"]+)"/);
    if (mUnit) {
      isFreq = mUnit[1] === "Hz";
      yUnit = mUnit[2] === "Volts" ? "V" : mUnit[2];
    }
    this.data.set(id, { volts, times, t: e.t, hasPreambleX: isFinite(xincr) && xincr > 0, isFreq, yUnit });
  }

  // -- acquisition loop -------------------------------------------------------------------------
  setLive(on) {
    this.live = !!on;
    this.view.app.prefs.scopeLive = this.live;
    this.liveBtn.classList.toggle("on", this.live);
    if (this.live && !this.running) this._loop();
  }

  setXY(on) {
    this.xyMode = !!on && this.channels.length >= 2;
    this.view.app.prefs.scopeXY = this.xyMode;
    this.xyBtn.classList.toggle("on", this.xyMode);
    this.xyXSel.hidden = !this.xyMode;
    this.xyYSel.hidden = !this.xyMode;
    this.xyWrap.hidden = !this.xyMode;
    this.redraw();
  }

  setCursors(on) {
    this.cursors = !!on;
    this.view.app.prefs.scopeCursors = this.cursors;
    this.curBtn.classList.toggle("on", this.cursors);
    this.cursorBar.hidden = !this.cursors;
    this.redraw();
  }

  async refreshSettings() {
    if (this._refreshing) return;
    this._refreshing = true;
    try {
      const client = this.view.client;
      const sk = new Set();
      const add = (n, ch) => {
        if (!n || typeof n === "number") return;
        const m = this.view.model, d = (m.controls || {})[n] || (m.readouts || {})[n];
        if (!d || (!d.get && !d.query)) return;
        sk.add(this.key(n, ch));
      };
      for (const n of [this.d.time_scale, this.d.time_position, this.d.record_length, this.d.trig_level, this.d.trig_source]) add(n, null);
      for (const m of this.math) add(m.enabled, null);
      for (const ch of this.channels) {
        add(this.d.enabled, ch);
        if (this.enabled(ch)) {
          for (const n of [this.d.scale, this.d.position, this.d.offset, this.d.coupling]) add(n, ch);
        }
      }
      await Promise.all([...sk].map((k) => client.request("dev.get", { instance: this.view.id, key: k }).then((e) => {
        this.view.state[k] = e;
        this.onEvent(k, e);
      }).catch(() => {})));
      this.settingsAt = Date.now();
    } finally {
      this._refreshing = false;
    }
  }

  async _loop() {
    if (this.running) return;
    this.running = true;
    while (this.live && !this.dead) {
      if (!document.hidden && this.view.summary.online !== false) {
        const due = Date.now() - this.settingsAt >= SETTINGS_EVERY;
        await this.readOnce(due);
      }
      if (!this.live || this.dead || document.hidden) break;
      await new Promise((r) => setTimeout(r, 500));
    }
    this.running = false;
  }

  async readOnce(withSettings) {
    if (this.reading) return;
    this.reading = true;
    const client = this.view.client;
    const get = async (k) => {
      const e = await client.request("dev.get", { instance: this.view.id, key: k });
      this.view.state[k] = e;
      this.onEvent(k, e);
      return e;
    };
    try {
      if (withSettings || !this.settingsAt) {
        await this.refreshSettings();
      }
      const active = this.channels.filter((ch) => this.enabled(ch));
      const activeMath = this.math.filter((m) => this.mathEnabled(m));
      const preambleKeys = [this.d.ymult, this.d.yoff, this.d.yzero, this.d.xincr, this.d.xzero, this.d.pt_off].filter(Boolean);
      const readKeys = new Set();
      const addPreamble = (pn, ch) => {
        const d = (this.view.model.readouts || {})[pn];
        if (!d) return;
        if (d.query) readKeys.add(this.key(pn, ch));
        else if (d.decode && d.decode.readout) readKeys.add(this.key(d.decode.readout, ch));
      };
      for (const ch of active) {
        for (const pn of preambleKeys) addPreamble(pn, ch);
      }
      for (const m of activeMath) {
        for (const pn of [m.ymult, m.yoff, m.yzero, m.xincr, m.xzero, m.pt_off].filter(Boolean)) addPreamble(pn, null);
      }
      for (const k of readKeys) {
        await get(k).catch(() => {});
      }
      // Ensure decoded preamble fields (ymult/xincr/...) are populated in view.state even if cached on server
      const syncField = async (pn, ch) => {
        if (!pn) return;
        const k = this.key(pn, ch);
        if (this.view.state[k] && this.view.state[k].value != null) return;
        const e = await client.request("dev.get", { instance: this.view.id, key: k, fresh: false }).catch(() => null);
        if (e) this.view.state[k] = e;
      };
      for (const ch of active) {
        for (const pn of preambleKeys) await syncField(pn, ch);
      }
      for (const m of activeMath) {
        for (const pn of [m.ymult, m.yoff, m.yzero, m.xincr, m.xzero, m.pt_off]) await syncField(pn, null);
      }
      for (const ch of active) {
        await get(this.key(this.d.waveform, ch));
      }
      for (const m of activeMath) {
        await get(m.waveform);
      }
      this.status.textContent = (active.length || activeMath.length) ? "" : "No channels enabled";
    } catch (err) {
      this.status.textContent = errText(err);
    } finally {
      this.reading = false;
    }
  }

  // -- header controls & graphical trigger ------------------------------------------------------
  _ctrlBounds(name, ch) {
    const m = this.view.model, d = (m.controls || {})[name] || {};
    const lim = (this.view.limits || {})[this.key(name, ch)] || {};
    const resolve = (v) => {
      if (typeof v === "string" && ch) {
        const mt = v.match(/^\{channel\.([A-Za-z_]\w*)\}$/);
        if (mt) return (m.channels[ch] || {})[mt[1]];
      }
      return v;
    };
    const lo = lim.min != null ? lim.min : resolve(d.min);
    const hi = lim.max != null ? lim.max : resolve(d.max);
    return [lo != null ? Number(lo) : null, hi != null ? Number(hi) : null];
  }

  async _setCtrl(name, ch, value, refreshWf) {
    if (!name) return;
    const key = this.key(name, ch);
    const ok = await this.view.set(key, value);
    if (ok && refreshWf && !this.live && !this.dead) {
      if (this._wfTimer) clearTimeout(this._wfTimer);
      this._wfTimer = setTimeout(() => { this._wfTimer = null; this.readOnce(false).catch(() => {}); }, 250);
    }
  }

  _buildControlBar() {
    const m = this.view.model, ctrls = m.controls || {};
    this._ui = {};
    const bar = h("div", { class: "scope-controls" });

    // Channel group
    const chGrp = h("div", { class: "scope-ctrl-group" });
    if (this.channels.length > 1) {
      const chSel = h("select", { class: "small", "aria-label": "Selected channel", onchange: () => {
        this.selCh = chSel.value;
        this._syncControls();
        this._renderLegend();
      } }, this.channels.map((c) => h("option", { value: c, selected: c === this.selCh }, c)));
      this._ui.chSel = chSel;
      chGrp.appendChild(chSel);
    }
    if (this.d.enabled && ctrls[this.d.enabled]) {
      const onBtn = h("button", { class: "small", "data-write": true, title: "Toggle channel on/off", onclick: () => {
        this._setCtrl(this.d.enabled, this.selCh, this.enabled(this.selCh) ? "off" : "on", true);
      } }, "ON");
      this._ui.chOn = onBtn;
      chGrp.appendChild(onBtn);
    }
    const makeNumCtrl = (label, name, unit, isPerCh, stepFn, refreshWf) => {
      if (!name || !ctrls[name]) return null;
      const inp = h("input", { type: "text", class: "scope-num", "data-write": true, "aria-label": label });
      const commit = () => {
        const v = parseSiNum(inp.value);
        if (!isFinite(v)) { this._syncControls(); return; }
        const ch = isPerCh ? this.selCh : null;
        const [lo, hi] = this._ctrlBounds(name, ch);
        let c = v;
        if (lo != null && c < lo) c = lo;
        if (hi != null && c > hi) c = hi;
        inp.blur();
        this._setCtrl(name, ch, c, refreshWf);
      };
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") commit();
        else if (e.key === "Escape") { inp.blur(); this._syncControls(); }
      });
      inp.addEventListener("change", commit);
      const step = (dir) => {
        const ch = isPerCh ? this.selCh : null;
        const [lo, hi] = this._ctrlBounds(name, ch);
        const raw = this.val(name, ch);
        const next = stepFn(raw != null ? Number(raw) : 0, dir, lo, hi, ch);
        if (isFinite(next)) this._setCtrl(name, ch, next, refreshWf);
      };
      const wrap = h("span", { class: "scope-ctrl" },
        h("span", { class: "scope-ctrl-lbl" }, label),
        h("button", { class: "small scope-step", "data-write": true, title: "Decrease " + label, onclick: () => step(-1) }, "−"),
        inp,
        h("button", { class: "small scope-step", "data-write": true, title: "Increase " + label, onclick: () => step(1) }, "+"));
      return { wrap, inp, unit };
    };

    const scCtrl = makeNumCtrl("V/div", this.d.scale, "V", true, (cur, dir, lo, hi) => step125(cur, dir, lo, hi), true);
    if (scCtrl) { this._ui.scale = scCtrl; chGrp.appendChild(scCtrl.wrap); }

    const posCtrl = makeNumCtrl("Pos", this.d.position, "div", true, (cur, dir, lo, hi) => {
      let n = Number((cur + dir * 0.5).toFixed(3));
      if (lo != null && n < lo) n = lo;
      if (hi != null && n > hi) n = hi;
      return n;
    }, true);
    if (posCtrl) { this._ui.position = posCtrl; chGrp.appendChild(posCtrl.wrap); }

    const offCtrl = makeNumCtrl("Off", this.d.offset, "V", true, (cur, dir, lo, hi, ch) => {
      const sc = Number(this.val(this.d.scale, ch)) || 1;
      let n = Number((cur + dir * sc * 0.5).toPrecision(4));
      if (lo != null && n < lo) n = lo;
      if (hi != null && n > hi) n = hi;
      return n;
    }, true);
    if (offCtrl) { this._ui.offset = offCtrl; chGrp.appendChild(offCtrl.wrap); }

    if (chGrp.childNodes.length) bar.appendChild(chGrp);

    // Horizontal group
    const hCtrl = makeNumCtrl("s/div", this.d.time_scale, "s", false, (cur, dir, lo, hi) => step125(cur, dir, lo, hi), true);
    if (hCtrl) {
      this._ui.time_scale = hCtrl;
      bar.appendChild(h("div", { class: "scope-ctrl-group" }, hCtrl.wrap));
    }

    // Trigger group
    const tGrp = h("div", { class: "scope-ctrl-group" });
    if (this.d.trig_source && ctrls[this.d.trig_source]) {
      const td = ctrls[this.d.trig_source];
      const tSel = h("select", { class: "small", "data-write": true, "aria-label": "Trigger source", onchange: () => {
        this._setCtrl(this.d.trig_source, null, tSel.value, false);
      } }, (td.order || Object.keys(td.options || {})).map((k) => h("option", { value: k }, k)));
      this._ui.trig_source = tSel;
      tGrp.appendChild(h("span", { class: "scope-ctrl" }, h("span", { class: "scope-ctrl-lbl" }, "Trig"), tSel));
    }
    const tlCtrl = makeNumCtrl("Lvl", this.d.trig_level, "V", false, (cur, dir, lo, hi) => {
      const tSrc = this.d.trig_source ? this.val(this.d.trig_source, null) : this.selCh;
      const sc = Number(this.val(this.d.scale, this.channels.includes(tSrc) ? tSrc : this.selCh)) || 1;
      let n = Number((cur + dir * sc * 0.25).toPrecision(4));
      if (lo != null && n < lo) n = lo;
      if (hi != null && n > hi) n = hi;
      return n;
    }, false);
    if (tlCtrl) { this._ui.trig_level = tlCtrl; tGrp.appendChild(tlCtrl.wrap); }
    if (tGrp.childNodes.length) bar.appendChild(tGrp);

    return bar;
  }

  _syncControls() {
    if (!this._ui) return;
    const ch = this.selCh;
    if (this._ui.chSel && document.activeElement !== this._ui.chSel && ch) this._ui.chSel.value = ch;
    if (this._ui.chOn) {
      const on = this.enabled(ch);
      this._ui.chOn.textContent = on ? "ON" : "OFF";
      this._ui.chOn.classList.toggle("on", on);
    }
    const setInp = (ctrl, val, fmt) => {
      if (!ctrl || document.activeElement === ctrl.inp) return;
      ctrl.inp.value = val == null || !isFinite(Number(val)) ? "" : fmt(Number(val));
    };
    setInp(this._ui.scale, this.val(this.d.scale, ch), (v) => siText(v, "V"));
    setInp(this._ui.position, this.d.position ? this.val(this.d.position, ch) : null, (v) => numText(Number(v.toPrecision(3))) + " div");
    setInp(this._ui.offset, this.d.offset ? this.val(this.d.offset, ch) : null, (v) => siText(v, "V"));
    setInp(this._ui.time_scale, this.val(this.d.time_scale, null), (v) => siText(v, "s"));
    if (this._ui.trig_source && document.activeElement !== this._ui.trig_source) {
      const ts = this.val(this.d.trig_source, null);
      if (ts != null) this._ui.trig_source.value = String(ts);
    }
    const tLvl = this._dragTrig ? this._dragTrig.level : (this.d.trig_level ? this.val(this.d.trig_level, null) : null);
    setInp(this._ui.trig_level, tLvl, (v) => siText(v, "V"));
  }

  _hitTrigger(mx, my) {
    const g = this._trigGeom;
    if (!g || !this.d.trig_level) return false;
    // Right-margin handle badge (always grabbable, even when clamped off-screen)
    if (mx >= g.padL + g.gw - 6 && mx <= g.w && Math.abs(my - g.clampedTy) <= 14) return true;
    // Horizontal trigger dashed line across graticule (when on-screen and cursors not active)
    if (!this.cursors && g.ty >= g.padT && g.ty <= g.padT + g.gh &&
        mx >= g.padL && mx <= g.padL + g.gw && Math.abs(my - g.ty) <= 6) return true;
    return false;
  }

  _yToTrigVolts(my) {
    const g = this._trigGeom;
    if (!g || !g.ch) return NaN;
    const rawSc = this.val(this.d.scale, g.ch);
    const sc = rawSc != null && Number(rawSc) > 0 ? Number(rawSc) : 1;
    const pos = Number(this.val(this.d.position, g.ch) ?? 0);
    const off = Number(this.val(this.d.offset, g.ch) ?? 0);
    const clampedY = Math.max(g.padT, Math.min(g.padT + g.gh, my));
    const divs = (0.5 - (clampedY - g.padT) / g.gh) * g.divY;
    let v = (divs - pos) * sc + off;
    const [lo, hi] = this._ctrlBounds(this.d.trig_level, null);
    if (lo != null && v < lo) v = lo;
    if (hi != null && v > hi) v = hi;
    const q = Math.max(sc / 100, 1e-6);
    v = Math.round(v / q) * q;
    return Number(v.toPrecision(4));
  }

  // -- drawing ----------------------------------------------------------------------------------
  redraw() {
    this._renderLegend();
    this._syncControls();
    this._drawCanvas();
    if (this.showTable) this._renderTable();
  }

  _renderLegend() {
    clear(this.legend);
    const ts = Number(this.val(this.d.time_scale, null));
    if (isFinite(ts) && ts > 0) {
      this.legend.appendChild(h("span", { class: "scope-pill" }, "H: " + siText(ts, "s/div")));
    }
    const rl = this.val(this.d.record_length, null);
    if (rl != null) {
      this.legend.appendChild(h("span", { class: "scope-pill" }, rl + " pts"));
    }
    this.channels.forEach((ch, idx) => {
      const on = this.enabled(ch);
      const rawSc = this.val(this.d.scale, ch);
      const sc = rawSc != null ? Number(rawSc) : NaN;
      const rawPos = this.d.position ? this.val(this.d.position, ch) : null;
      const pos = rawPos != null ? Number(rawPos) : 0;
      const rawOff = this.d.offset ? this.val(this.d.offset, ch) : null;
      const off = rawOff != null ? Number(rawOff) : 0;
      const cp = this.d.coupling ? this.val(this.d.coupling, ch) : null;
      let lbl = ch || "CH1";
      if (!on) {
        lbl += ": off";
      } else {
        const parts = [];
        if (isFinite(sc) && sc > 0) parts.push(siText(sc, "V/div"));
        if (cp) parts.push(cp);
        if (isFinite(pos) && Math.abs(pos) >= 1e-3) parts.push("pos " + numText(Number(pos.toPrecision(3))) + " div");
        if (isFinite(off) && Math.abs(off) >= 1e-9) parts.push("off " + siText(off, "V"));
        if (parts.length) lbl += ": " + parts.join(" ");
      }
      const pill = h("span", {
        class: "scope-pill clickable" + (on ? "" : " off") + (ch === this.selCh ? " sel" : ""),
        title: "Select " + (ch || "CH1") + " in the controls bar",
        onclick: () => { this.selCh = ch; this._syncControls(); this._renderLegend(); },
      },
        h("span", { class: "scope-swatch", style: "background:" + (on ? this.color(idx) : "var(--muted)") }),
        lbl);
      this.legend.appendChild(pill);
    });
    this.math.forEach((m, idx) => {
      const on = this.mathEnabled(m);
      const pill = h("span", { class: "scope-pill" + (on ? "" : " off") },
        h("span", { class: "scope-swatch", style: "background:" + (on ? this.mathColor(idx) : "var(--muted)") }),
        m.name + (on ? "" : ": off"));
      this.legend.appendChild(pill);
    });
  }

  _drawCanvas() {
    const w = Math.max(320, this.wrap.clientWidth || 640);
    this._lastW = w;
    const ht = Math.max(260, Math.round(w * 0.45));
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(ht * dpr);
    this.canvas.style.width = w + "px";
    this.canvas.style.height = ht + "px";
    const ctx = this.canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const dark = this.mq.matches;
    const bg = dark ? "#0f172a" : "#f8fafc";
    const grid = dark ? "rgba(148,163,184,0.2)" : "rgba(100,116,139,0.22)";
    const axis = dark ? "rgba(148,163,184,0.45)" : "rgba(71,85,105,0.45)";
    const textCol = dark ? "#cbd5e1" : "#334155";
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, ht);

    const padL = 44, padR = 46, padT = 16, padB = 26;
    const gw = w - padL - padR, gh = ht - padT - padB;
    const divX = Number(this.d.divisions_x || 10);
    const divY = Number(this.d.divisions_y || 8);

    // Graticule
    ctx.strokeStyle = grid;
    ctx.lineWidth = 1;
    for (let i = 0; i <= divX; i++) {
      const x = Math.round(padL + (gw * i) / divX) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + gh); ctx.stroke();
    }
    for (let j = 0; j <= divY; j++) {
      const y = Math.round(padT + (gh * j) / divY) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + gw, y); ctx.stroke();
    }
    // Center crosshairs with 5 sub-division ticks per division
    ctx.strokeStyle = axis;
    const cx = Math.round(padL + gw / 2) + 0.5, cy = Math.round(padT + gh / 2) + 0.5;
    ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + gh); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(padL, cy); ctx.lineTo(padL + gw, cy); ctx.stroke();
    for (let i = 0; i <= divX * 5; i++) {
      const tx = Math.round(padL + (gw * i) / (divX * 5)) + 0.5;
      ctx.beginPath(); ctx.moveTo(tx, cy - 3); ctx.lineTo(tx, cy + 3); ctx.stroke();
    }
    for (let j = 0; j <= divY * 5; j++) {
      const ty = Math.round(padT + (gh * j) / (divY * 5)) + 0.5;
      ctx.beginPath(); ctx.moveTo(cx - 3, ty); ctx.lineTo(cx + 3, ty); ctx.stroke();
    }

    if (this.xyMode) {
      this._drawXY(w, dark, bg, grid, axis, textCol);
    }

    // Determine time window across all active time-domain traces (exclude FFT frequency-domain math traces)
    const active = this.channels.map((ch, idx) => ({ ch, idx, rec: this.data.get(ch) }))
      .filter((x) => this.enabled(x.ch) && x.rec && x.rec.volts.length);
    const activeMath = this.math.map((m, idx) => ({ m, idx, rec: this.data.get(m.name) }))
      .filter((x) => this.mathEnabled(x.m) && x.rec && x.rec.volts.length);
    const timeMath = activeMath.filter((x) => !x.rec.isFreq);
    const freqMath = activeMath.filter((x) => x.rec.isFreq);
    const allTraces = [...active.map((a) => ({ label: a.ch || "CH1", rec: a.rec })),
      ...timeMath.map((a) => ({ label: a.m.name, rec: a.rec }))];
    if (freqMath.length) {
      this.fftWrap.hidden = false;
      this._drawFFT(freqMath, w, dark, bg, grid, axis, textCol);
    } else {
      this.fftWrap.hidden = true;
    }

    let tMin = 0, tMax = 1;
    const rawTs = this.val(this.d.time_scale, null);
    const ts = rawTs != null ? Number(rawTs) : NaN;
    const tpDiv = Number(this.val(this.d.time_position, null) ?? 50) / Number(this.d.time_position_per_division || 10);
    if (isFinite(ts) && ts > 0) {
      tMin = -tpDiv * ts;
      tMax = (divX - tpDiv) * ts;
    } else if (allTraces.length) {
      tMin = Math.min(...allTraces.map((a) => a.rec.times[0]));
      tMax = Math.max(...allTraces.map((a) => a.rec.times[a.rec.times.length - 1]));
      if (!(tMax > tMin)) { tMin = 0; tMax = 1; }
    }

    const chY = (ch, v) => {
      const rawSc = this.val(this.d.scale, ch);
      const sc = rawSc != null && Number(rawSc) > 0 ? Number(rawSc) : 1;
      const pos = Number(this.val(this.d.position, ch) ?? 0);
      const off = Number(this.val(this.d.offset, ch) ?? 0);
      const divs = (v - off) / sc + pos;     // divisions above center, matching physical screen
      return padT + gh * (0.5 - divs / divY);
    };

    const xOf = (t) => padL + ((t - tMin) / (tMax - tMin)) * gw;
    const drawSeries = (rec, color, yOf) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let pen = false;
      for (let i = 0; i < rec.volts.length; i++) {
        const v = rec.volts[i];
        if (v == null || !isFinite(v)) { pen = false; continue; }
        const px = xOf(rec.times[i]), py = yOf(v);
        if (!pen) { ctx.moveTo(px, py); pen = true; } else ctx.lineTo(px, py);
      }
      ctx.stroke();
    };

    // Draw each enabled channel and math trace
    ctx.save();
    ctx.beginPath();
    ctx.rect(padL, padT, gw, gh);
    ctx.clip();
    for (const { ch, idx, rec } of active) {
      drawSeries(rec, this.color(idx), (v) => chY(ch, v));
    }
    for (const { idx, rec } of timeMath) {
      let mLo = Infinity, mHi = -Infinity;
      for (const v of rec.volts) {
        if (v != null && isFinite(v)) { if (v < mLo) mLo = v; if (v > mHi) mHi = v; }
      }
      const mSpan = isFinite(mLo) && isFinite(mHi) ? Math.max(mHi - mLo, 1e-6) : 1;
      const mMin = mLo - 0.1 * mSpan;
      const mMax = mHi + 0.1 * mSpan;
      drawSeries(rec, this.mathColor(idx), (v) => padT + gh - ((v - mMin) / (mMax - mMin)) * gh);
    }
    ctx.restore();

    // Ground/reference markers on left edge (1▸..4▸ at channel position; 1▴/1▾ if off-screen)
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    for (const { ch, idx } of active) {
      const pos = Number(this.val(this.d.position, ch) ?? 0);
      const gy = padT + gh * (0.5 - pos / divY);
      ctx.fillStyle = this.color(idx);
      if (gy < padT) {
        ctx.fillText((idx + 1) + "▴", 4, padT + 6);
      } else if (gy > padT + gh) {
        ctx.fillText((idx + 1) + "▾", 4, padT + gh - 6);
      } else {
        ctx.fillText((idx + 1) + "▸", 4, gy);
      }
    }

    // Trigger time marker (▾ T) at top (t = 0)
    ctx.fillStyle = textCol;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "bottom";
    if (0 >= tMin && 0 <= tMax) {
      ctx.textAlign = "center";
      ctx.fillText("▾ T", xOf(0), padT - 1);
    } else if (0 < tMin) {
      ctx.textAlign = "left";
      ctx.fillText("◂ T", padL, padT - 1);
    } else {
      ctx.textAlign = "right";
      ctx.fillText("T ▸", padL + gw, padT - 1);
    }

    // Trigger level marker (draggable handle on right edge & horizontal dashed line)
    const tSrc = this.d.trig_source ? this.val(this.d.trig_source, null) : null;
    const rawTLvl = this.d.trig_level ? this.val(this.d.trig_level, null) : null;
    const tLvl = this._dragTrig ? this._dragTrig.level : (rawTLvl != null ? Number(rawTLvl) : NaN);
    this._trigGeom = null;
    if (isFinite(tLvl)) {
      const srcIdx = this.channels.indexOf(tSrc);
      const srcCol = srcIdx >= 0 ? this.color(srcIdx) : textCol;
      if (srcIdx >= 0) {
        const ty = chY(tSrc, tLvl);
        const clampedTy = Math.max(padT + 9, Math.min(padT + gh - 9, ty));
        this._trigGeom = { padL, padT, gw, gh, w, divY, ch: tSrc, ty, clampedTy };
        const dragging = !!this._dragTrig;
        const onScreen = ty >= padT && ty <= padT + gh;
        if (onScreen) {
          ctx.save();
          ctx.strokeStyle = srcCol;
          ctx.lineWidth = dragging ? 1.8 : 1.1;
          ctx.globalAlpha = dragging ? 0.9 : 0.5;
          ctx.setLineDash([5, 4]);
          ctx.beginPath(); ctx.moveTo(padL, ty); ctx.lineTo(padL + gw, ty); ctx.stroke();
          ctx.restore();
        }
        // Draggable trigger tag on right edge
        const bx = padL + gw + 4, bw = padR - 8, bh = 18, by = clampedTy - bh / 2;
        ctx.save();
        ctx.fillStyle = srcCol;
        ctx.globalAlpha = dragging ? 1 : 0.88;
        ctx.beginPath();
        ctx.moveTo(bx, clampedTy);
        ctx.lineTo(bx + 6, by);
        ctx.lineTo(bx + bw, by);
        ctx.lineTo(bx + bw, by + bh);
        ctx.lineTo(bx + 6, by + bh);
        ctx.closePath();
        ctx.fill();
        ctx.fillStyle = dark ? "#0f172a" : "#ffffff";
        ctx.font = "bold 10px system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        const tag = ty < padT ? "▴T" : ty > padT + gh ? "▾T" : "T";
        ctx.fillText(tag, bx + 6 + (bw - 6) / 2, clampedTy);
        if (dragging) {
          const lbl = "T: " + siText(tLvl, "V");
          ctx.font = "bold 11px system-ui, sans-serif";
          const tw = ctx.measureText(lbl).width + 12;
          const lx = padL + gw - tw - 6, ly = clampedTy - 10;
          ctx.fillStyle = dark ? "rgba(15,23,42,0.92)" : "rgba(255,255,255,0.94)";
          ctx.strokeStyle = srcCol;
          ctx.lineWidth = 1.2;
          ctx.fillRect(lx, ly, tw, 20);
          ctx.strokeRect(lx, ly, tw, 20);
          ctx.fillStyle = srcCol;
          ctx.fillText(lbl, lx + tw / 2, clampedTy);
        }
        ctx.restore();
      }
    }

    // Interactive A/B measurement cursors & waveform dot markers
    const nearestSample = (rec, tVal) => {
      let best = 0, bestD = Infinity;
      for (let i = 0; i < rec.times.length; i++) {
        const d = Math.abs(rec.times[i] - tVal);
        if (d < bestD) { bestD = d; best = i; }
      }
      return rec.volts[best];
    };
    const yForTrace = (tr, v) => {
      if (tr.isMath) {
        let mLo = Infinity, mHi = -Infinity;
        for (const x of tr.rec.volts) if (x != null && isFinite(x)) { if (x < mLo) mLo = x; if (x > mHi) mHi = x; }
        const mSpan = isFinite(mLo) && isFinite(mHi) ? Math.max(mHi - mLo, 1e-6) : 1;
        const mMin = mLo - 0.1 * mSpan;
        const mMax = mHi + 0.1 * mSpan;
        return padT + gh - ((v - mMin) / (mMax - mMin)) * gh;
      }
      return chY(tr.ch, v);
    };
    const traceRefs = [
      ...active.map((a) => ({ label: a.ch || "CH1", ch: a.ch, rec: a.rec, color: this.color(a.idx), isMath: false })),
      ...timeMath.map((a) => ({ label: a.m.name, ch: null, rec: a.rec, color: this.mathColor(a.idx), isMath: true })),
    ];
    if (this.cursors) {
      this.cursorBar.hidden = false;
      const tA = tMin + this.cursorA * (tMax - tMin);
      const tB = tMin + this.cursorB * (tMax - tMin);
      const xA = padL + this.cursorA * gw, xB = padL + this.cursorB * gw;
      for (const [lbl, cxPos, tPos] of [["A", xA, tA], ["B", xB, tB]]) {
        ctx.save();
        ctx.strokeStyle = lbl === "A" ? "#38bdf8" : "#f59e0b";
        ctx.lineWidth = 1.2;
        ctx.setLineDash([4, 3]);
        ctx.beginPath(); ctx.moveTo(cxPos, padT); ctx.lineTo(cxPos, padT + gh); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = lbl === "A" ? "#38bdf8" : "#f59e0b";
        ctx.font = "bold 11px system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "bottom";
        ctx.fillText(lbl, cxPos, padT - 1);
        for (const tr of traceRefs) {
          const v = nearestSample(tr.rec, tPos);
          if (v != null && isFinite(v)) {
            const py = yForTrace(tr, v);
            if (py >= padT && py <= padT + gh) {
              ctx.fillStyle = tr.color;
              ctx.beginPath(); ctx.arc(cxPos, py, 3.5, 0, Math.PI * 2); ctx.fill();
            }
          }
        }
      }
      const dt = Math.abs(tB - tA);
      const parts = ["A: " + siText(tA, "s"), "B: " + siText(tB, "s"),
        "Δt: " + siText(dt, "s") + (dt > 0 ? " (" + siText(1 / dt, "Hz") + ")" : "")];
      for (const tr of traceRefs) {
        const vA = nearestSample(tr.rec, tA), vB = nearestSample(tr.rec, tB);
        if (vA != null && vB != null) {
          parts.push(tr.label + ": A=" + siText(vA, "V") + " B=" + siText(vB, "V") + " ΔV=" + siText(vB - vA, "V"));
        }
      }
      this.cursorBar.textContent = parts.join("  ·  ");
    } else {
      this.cursorBar.hidden = true;
    }

    // Bottom time axis labels + scope time/div & trigger readout
    ctx.fillStyle = textCol;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    ctx.fillText(siText(tMin, "s"), padL, padT + gh + 6);
    ctx.textAlign = "center";
    const hLbl = isFinite(ts) && ts > 0 ? "M: " + siText(ts, "s/div") : siText((tMin + tMax) / 2, "s");
    const trigLbl = tSrc ? " · T: " + tSrc + (isFinite(tLvl) ? " " + siText(tLvl, "V") : "") : "";
    ctx.fillText(hLbl + trigLbl, padL + gw / 2, padT + gh + 6);
    ctx.textAlign = "right";
    ctx.fillText(siText(tMax, "s"), padL + gw, padT + gh + 6);

    // Hover crosshair & tooltip
    if (!this._dragTrig && this.hover && allTraces.length && this.hover.x >= padL && this.hover.x <= padL + gw &&
        this.hover.y >= padT && this.hover.y <= padT + gh) {
      const tHover = tMin + ((this.hover.x - padL) / gw) * (tMax - tMin);
      ctx.strokeStyle = axis;
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(this.hover.x, padT); ctx.lineTo(this.hover.x, padT + gh); ctx.stroke();
      ctx.setLineDash([]);
      const lines = ["t = " + siText(tHover, "s")];
      for (const { label, rec } of allTraces) {
        // Nearest sample
        let best = 0, bestD = Infinity;
        for (let i = 0; i < rec.times.length; i++) {
          const d = Math.abs(rec.times[i] - tHover);
          if (d < bestD) { bestD = d; best = i; }
        }
        const v = rec.volts[best];
        lines.push(label + ": " + (v == null ? "—" : siText(v, "V")));
      }
      this.tip.textContent = lines.join(" · ");
      this.tip.hidden = false;
    } else {
      this.tip.hidden = true;
    }
  }

  _drawXY(w, dark, bg, grid, axis, textCol) {
    const ht = Math.max(240, Math.round(w * 0.42));
    const dpr = window.devicePixelRatio || 1;
    this.xyCanvas.width = Math.round(w * dpr);
    this.xyCanvas.height = Math.round(ht * dpr);
    this.xyCanvas.style.width = w + "px";
    this.xyCanvas.style.height = ht + "px";
    const ctx = this.xyCanvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, ht);

    const padL = 44, padR = 46, padT = 16, padB = 26;
    const gw = w - padL - padR, gh = ht - padT - padB;
    const divX = Number(this.d.divisions_x || 10), divY = Number(this.d.divisions_y || 8);
    ctx.strokeStyle = grid;
    ctx.lineWidth = 1;
    for (let i = 0; i <= divX; i++) {
      const x = Math.round(padL + (gw * i) / divX) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + gh); ctx.stroke();
    }
    for (let j = 0; j <= divY; j++) {
      const y = Math.round(padT + (gh * j) / divY) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + gw, y); ctx.stroke();
    }
    ctx.strokeStyle = axis;
    const cx = Math.round(padL + gw / 2) + 0.5, cy = Math.round(padT + gh / 2) + 0.5;
    ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + gh); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(padL, cy); ctx.lineTo(padL + gw, cy); ctx.stroke();

    const rx = this.data.get(this.xyX), ry = this.data.get(this.xyY);
    const rawScX = this.val(this.d.scale, this.xyX);
    const rawScY = this.val(this.d.scale, this.xyY);
    const scX = rawScX != null && Number(rawScX) > 0 ? Number(rawScX) : 1;
    const scY = rawScY != null && Number(rawScY) > 0 ? Number(rawScY) : 1;
    const posX = Number(this.val(this.d.position, this.xyX) ?? 0);
    const posY = Number(this.val(this.d.position, this.xyY) ?? 0);
    const offX = Number(this.val(this.d.offset, this.xyX) ?? 0);
    const offY = Number(this.val(this.d.offset, this.xyY) ?? 0);

    const xOf = (v) => padL + gw * (0.5 + ((v - offX) / scX + posX) / divX);
    const yOf = (v) => padT + gh * (0.5 - ((v - offY) / scY + posY) / divY);

    if (rx && ry) {
      const n = Math.min(rx.volts.length, ry.volts.length);
      ctx.save();
      ctx.beginPath(); ctx.rect(padL, padT, gw, gh); ctx.clip();
      ctx.strokeStyle = this.color(this.channels.indexOf(this.xyY));
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let pen = false;
      for (let i = 0; i < n; i++) {
        const vx = rx.volts[i], vy = ry.volts[i];
        if (vx == null || vy == null || !isFinite(vx) || !isFinite(vy)) { pen = false; continue; }
        const px = xOf(vx), py = yOf(vy);
        if (!pen) { ctx.moveTo(px, py); pen = true; } else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.restore();
    }

    ctx.fillStyle = textCol;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "top";
    ctx.textAlign = "center";
    const xLbl = "X (" + this.xyX + "): " + siText(scX, "V/div");
    const yLbl = "Y (" + this.xyY + "): " + siText(scY, "V/div");
    ctx.fillText(xLbl + " · " + yLbl, padL + gw / 2, padT + gh + 6);
  }

  _drawFFT(freqMath, w, dark, bg, grid, axis, textCol) {
    const ht = Math.max(200, Math.round(w * 0.34));
    const dpr = window.devicePixelRatio || 1;
    this.fftCanvas.width = Math.round(w * dpr);
    this.fftCanvas.height = Math.round(ht * dpr);
    this.fftCanvas.style.width = w + "px";
    this.fftCanvas.style.height = ht + "px";
    const ctx = this.fftCanvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, ht);

    const padL = 54, padR = 16, padT = 18, padB = 26;
    const gw = w - padL - padR, gh = ht - padT - padB;
    const divX = 10, divY = 8;
    ctx.strokeStyle = grid;
    ctx.lineWidth = 1;
    for (let i = 0; i <= divX; i++) {
      const x = Math.round(padL + (gw * i) / divX) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + gh); ctx.stroke();
    }
    for (let j = 0; j <= divY; j++) {
      const y = Math.round(padT + (gh * j) / divY) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + gw, y); ctx.stroke();
    }

    const fMin = Math.min(...freqMath.map((a) => a.rec.times[0]));
    const fMax = Math.max(...freqMath.map((a) => a.rec.times[a.rec.times.length - 1]));
    const fSpan = Math.max(fMax - fMin, 1);
    let yLo = Infinity, yHi = -Infinity;
    for (const a of freqMath) {
      for (const v of a.rec.volts) if (v != null && isFinite(v)) { if (v < yLo) yLo = v; if (v > yHi) yHi = v; }
    }
    const ySpan = isFinite(yLo) && isFinite(yHi) ? Math.max(yHi - yLo, 1e-6) : 1;
    const yMin = yLo - 0.1 * ySpan, yMax = yHi + 0.1 * ySpan;
    const xOf = (f) => padL + ((f - fMin) / fSpan) * gw;
    const yOf = (v) => padT + gh - ((v - yMin) / (yMax - yMin)) * gh;

    ctx.save();
    ctx.beginPath(); ctx.rect(padL, padT, gw, gh); ctx.clip();
    for (const { idx, rec } of freqMath) {
      ctx.strokeStyle = this.mathColor(idx);
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let pen = false;
      for (let i = 0; i < rec.volts.length; i++) {
        const v = rec.volts[i];
        if (v == null || !isFinite(v)) { pen = false; continue; }
        const px = xOf(rec.times[i]), py = yOf(v);
        if (!pen) { ctx.moveTo(px, py); pen = true; } else ctx.lineTo(px, py);
      }
      ctx.stroke();
    }
    ctx.restore();

    const u = freqMath[0].rec.yUnit || "dB";
    ctx.fillStyle = textCol;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    ctx.fillText(numText(Number(yMax.toPrecision(4))) + " " + u, padL - 4, padT + 4);
    ctx.fillText(numText(Number(yMin.toPrecision(4))) + " " + u, padL - 4, padT + gh - 4);
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    ctx.fillText(siText(fMin, "Hz"), padL, padT + gh + 6);
    ctx.textAlign = "center";
    ctx.fillText("FFT (" + freqMath.map((a) => a.m.name).join(", ") + " · " + siText(fSpan / divX, "Hz/div") + ")", padL + gw / 2, padT + gh + 6);
    ctx.textAlign = "right";
    ctx.fillText(siText(fMax, "Hz"), padL + gw, padT + gh + 6);

    if (this.fftHover && this.fftHover.x >= padL && this.fftHover.x <= padL + gw &&
        this.fftHover.y >= padT && this.fftHover.y <= padT + gh) {
      const fH = fMin + ((this.fftHover.x - padL) / gw) * fSpan;
      ctx.strokeStyle = axis;
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(this.fftHover.x, padT); ctx.lineTo(this.fftHover.x, padT + gh); ctx.stroke();
      ctx.setLineDash([]);
      const lines = ["f = " + siText(fH, "Hz")];
      for (const { m, rec } of freqMath) {
        let best = 0, bestD = Infinity;
        for (let i = 0; i < rec.times.length; i++) {
          const d = Math.abs(rec.times[i] - fH);
          if (d < bestD) { bestD = d; best = i; }
        }
        const v = rec.volts[best];
        lines.push(m.name + ": " + (v == null ? "—" : numText(Number(v.toPrecision(5))) + " " + (rec.yUnit || u)));
      }
      this.fftTip.textContent = lines.join(" · ");
      this.fftTip.hidden = false;
    } else {
      this.fftTip.hidden = true;
    }
  }

  // -- table & CSV ------------------------------------------------------------------------------
  toggleTable() {
    this.showTable = !this.showTable;
    this.tableBtn.classList.toggle("on", this.showTable);
    this.tableBox.hidden = !this.showTable;
    if (this.showTable) this._renderTable();
  }

  _alignedRows() {
    const ids = [
      ...this.channels.filter((ch) => this.enabled(ch) && this.data.has(ch)).map((ch) => ({ id: ch, col: (ch || "CH1") + "_V" })),
      ...this.math.filter((m) => this.mathEnabled(m) && this.data.has(m.name) && !this.data.get(m.name).isFreq).map((m) => ({ id: m.name, col: m.name })),
    ];
    if (!ids.length) return { cols: [], rows: [] };
    const ref = this.data.get(ids[0].id);
    const n = ref.times.length;
    const cols = ["time_s", ...ids.map((x) => x.col)];
    const rows = [];
    for (let i = 0; i < n; i++) {
      rows.push([ref.times[i], ...ids.map((x) => {
        const r = this.data.get(x.id);
        return i < r.volts.length ? r.volts[i] : null;
      })]);
    }
    return { cols, rows };
  }

  _renderTable() {
    const { cols, rows } = this._alignedRows();
    if (!cols.length) { clear(this.tableBox).append("No waveform data yet."); return; }
    const step = Math.max(1, Math.floor(rows.length / 100));
    const tbl = h("table", { class: "tbl" },
      h("thead", null, h("tr", null, cols.map((c) => h("th", null, c)))),
      h("tbody", null, rows.filter((_, i) => i % step === 0).map((r) =>
        h("tr", null, r.map((v) => h("td", null, v == null ? "—" : numText(Number(v.toPrecision(6)))))))));
    clear(this.tableBox).append(tbl);
  }

  csv() {
    const { cols, rows } = this._alignedRows();
    if (!cols.length) return;
    const lines = [cols.join(",")];
    for (const r of rows) {
      lines.push(r.map((v) => v == null ? "" : String(v)).join(","));
    }
    download(this.view.id + "-waveforms.csv", lines.join("\n") + "\n", "text/csv");
  }
}
