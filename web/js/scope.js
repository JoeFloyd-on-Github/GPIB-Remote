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

export class ScopeDisplay {
  constructor(view) {
    this.view = view;
    this.d = view.model.display;
    this.channels = Object.keys(view.model.channels || {}).length ? Object.keys(view.model.channels) : [null];
    this.math = Array.isArray(this.d.math) ? this.d.math : [];
    this.data = new Map();          // trace id (channel or math.name) -> {volts, times, t}
    this.hover = null;              // {x, y} pointer position in canvas CSS px
    this.live = false;              // opt-in per page load so background/unviewed scopes don't starve the GPIB bus
    this.autoScale = !!view.app.prefs.scopeAuto;
    this.xyMode = !!view.app.prefs.scopeXY;
    this.xyX = view.app.prefs.scopeXYX || this.channels[0] || "CH1";
    this.xyY = view.app.prefs.scopeXYY || this.channels[1] || this.channels[0] || "CH2";
    this.showTable = false;
    this.settingsAt = 0;
    this.status = h("span", { class: "muted small" });
    this.legend = h("div", { class: "scope-legend" });
    this.liveBtn = h("button", { class: "small", onclick: () => this.setLive(!this.live),
      title: "Read enabled channels' waveforms continuously while this page is open" }, "Live");
    this.autoBtn = h("button", { class: "small", onclick: () => this.setAuto(!this.autoScale),
      title: "Fit all waveforms to the screen instead of using the scope's V/div and s/div graticule" }, "Auto scale");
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
        this.liveBtn, this.autoBtn, this.curBtn, this.channels.length >= 2 ? this.xyBtn : "", this.xyXSel, this.xyYSel,
        h("button", { class: "small", onclick: () => this.readOnce(true), title: "Read enabled waveforms and settings once" }, "Read waveforms"),
        this.tableBtn,
        h("button", { class: "small", onclick: () => this.csv(), title: "Download time-aligned waveforms as CSV" }, "CSV")),
      this.legend,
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
      if (!this.cursors) return;
      const r = this.canvas.getBoundingClientRect();
      const padL = 44, padR = 16, gw = Math.max(1, r.width - padL - padR);
      const frac = Math.max(0, Math.min(1, (e.clientX - r.left - padL) / gw));
      if (this.nextCursor === "A") { this.cursorA = frac; this.nextCursor = "B"; }
      else { this.cursorB = frac; this.nextCursor = "A"; }
      this.redraw();
    });
    this.canvas.addEventListener("mousemove", (e) => {
      const r = this.canvas.getBoundingClientRect();
      this.hover = { x: e.clientX - r.left, y: e.clientY - r.top };
      this.redraw();
    });
    this.canvas.addEventListener("mouseleave", () => {
      this.hover = null;
      this.tip.hidden = true;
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
    this.setAuto(this.autoScale);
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

  setAuto(on) {
    this.autoScale = !!on;
    this.view.app.prefs.scopeAuto = this.autoScale;
    this.autoBtn.classList.toggle("on", this.autoScale);
    this.redraw();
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

  // -- drawing ----------------------------------------------------------------------------------
  redraw() {
    this._renderLegend();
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
      const sc = Number(this.val(this.d.scale, ch));
      const cp = this.d.coupling ? this.val(this.d.coupling, ch) : null;
      const lbl = (ch || "CH1") + (on ? (isFinite(sc) ? ": " + siText(sc, "V/div") : "") + (cp ? " " + cp : "") : ": off");
      const pill = h("span", { class: "scope-pill" + (on ? "" : " off") },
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

    const padL = 44, padR = 16, padT = 16, padB = 26;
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
    const ts = Number(this.val(this.d.time_scale, null));
    const tpDiv = Number(this.val(this.d.time_position, null) ?? 50) / Number(this.d.time_position_per_division || 10);
    if (!this.autoScale && isFinite(ts) && ts > 0) {
      tMin = -tpDiv * ts;
      tMax = (divX - tpDiv) * ts;
    } else if (allTraces.length) {
      tMin = Math.min(...allTraces.map((a) => a.rec.times[0]));
      tMax = Math.max(...allTraces.map((a) => a.rec.times[a.rec.times.length - 1]));
      if (!(tMax > tMin)) { tMin = 0; tMax = 1; }
    }

    // Auto-scale vertical bounds across all active traces if Auto scale is on
    let autoVMin = -4, autoVMax = 4;
    if (this.autoScale && allTraces.length) {
      let lo = Infinity, hi = -Infinity;
      for (const a of allTraces) {
        for (const v of a.rec.volts) {
          if (v != null && isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
        }
      }
      if (isFinite(lo) && isFinite(hi)) {
        const span = Math.max(hi - lo, 1e-6);
        autoVMin = lo - 0.1 * span;
        autoVMax = hi + 0.1 * span;
      }
    }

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
      const sc = Number(this.val(this.d.scale, ch));
      const pos = Number(this.val(this.d.position, ch) ?? 0);
      const off = Number(this.val(this.d.offset, ch) ?? 0);
      drawSeries(rec, this.color(idx), (v) => {
        if (this.autoScale || !isFinite(sc) || sc <= 0) {
          return padT + gh - ((v - autoVMin) / (autoVMax - autoVMin)) * gh;
        }
        const divs = (v - off) / sc + pos;     // divisions above center
        return padT + gh * (0.5 - divs / divY);
      });
    }
    for (const { idx, rec } of timeMath) {
      let mLo = Infinity, mHi = -Infinity;
      for (const v of rec.volts) {
        if (v != null && isFinite(v)) { if (v < mLo) mLo = v; if (v > mHi) mHi = v; }
      }
      const mSpan = isFinite(mLo) && isFinite(mHi) ? Math.max(mHi - mLo, 1e-6) : 1;
      const mMin = this.autoScale ? autoVMin : mLo - 0.1 * mSpan;
      const mMax = this.autoScale ? autoVMax : mHi + 0.1 * mSpan;
      drawSeries(rec, this.mathColor(idx), (v) => padT + gh - ((v - mMin) / (mMax - mMin)) * gh);
    }
    ctx.restore();

    // Ground reference markers on left edge (1▸..4▸)
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    for (const { ch, idx } of active) {
      let gy;
      if (this.autoScale) {
        gy = padT + gh - ((0 - autoVMin) / (autoVMax - autoVMin)) * gh;
      } else {
        const pos = Number(this.val(this.d.position, ch) ?? 0);
        gy = padT + gh * (0.5 - pos / divY);
      }
      if (gy >= padT && gy <= padT + gh) {
        ctx.fillStyle = this.color(idx);
        ctx.fillText((idx + 1) + "▸", 4, gy);
      }
    }

    // Trigger time marker (▾ T) at top (t = 0)
    if (0 >= tMin && 0 <= tMax) {
      const tx = xOf(0);
      ctx.fillStyle = textCol;
      ctx.font = "11px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.fillText("▾ T", tx, padT - 1);
    }

    // Trigger level marker (◂ T) on right edge & horizontal dashed line
    const tSrc = this.d.trig_source ? this.val(this.d.trig_source, null) : null;
    const tLvl = this.d.trig_level ? Number(this.val(this.d.trig_level, null)) : NaN;
    if (isFinite(tLvl)) {
      let ty = null;
      const srcIdx = this.channels.indexOf(tSrc);
      const srcCol = srcIdx >= 0 ? this.color(srcIdx) : textCol;
      if (this.autoScale) {
        ty = padT + gh - ((tLvl - autoVMin) / (autoVMax - autoVMin)) * gh;
      } else if (srcIdx >= 0) {
        const scT = Number(this.val(this.d.scale, tSrc));
        const posT = Number(this.val(this.d.position, tSrc) ?? 0);
        const offT = Number(this.val(this.d.offset, tSrc) ?? 0);
        if (isFinite(scT) && scT > 0) ty = padT + gh * (0.5 - ((tLvl - offT) / scT + posT) / divY);
      }
      if (ty !== null && ty >= padT && ty <= padT + gh) {
        ctx.save();
        ctx.strokeStyle = srcCol;
        ctx.globalAlpha = 0.45;
        ctx.setLineDash([5, 5]);
        ctx.beginPath(); ctx.moveTo(padL, ty); ctx.lineTo(padL + gw, ty); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = srcCol;
        ctx.font = "11px system-ui, sans-serif";
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillText("◂T", w - 2, ty);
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
        const mMin = this.autoScale ? autoVMin : mLo - 0.1 * mSpan;
        const mMax = this.autoScale ? autoVMax : mHi + 0.1 * mSpan;
        return padT + gh - ((v - mMin) / (mMax - mMin)) * gh;
      }
      const sc = Number(this.val(this.d.scale, tr.ch));
      const pos = Number(this.val(this.d.position, tr.ch) ?? 0);
      const off = Number(this.val(this.d.offset, tr.ch) ?? 0);
      if (this.autoScale || !isFinite(sc) || sc <= 0) {
        return padT + gh - ((v - autoVMin) / (autoVMax - autoVMin)) * gh;
      }
      return padT + gh * (0.5 - ((v - off) / sc + pos) / divY);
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
    if (this.hover && allTraces.length && this.hover.x >= padL && this.hover.x <= padL + gw &&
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

    const padL = 44, padR = 16, padT = 16, padB = 26;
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
    const scX = Number(this.val(this.d.scale, this.xyX));
    const scY = Number(this.val(this.d.scale, this.xyY));
    const posX = Number(this.val(this.d.position, this.xyX) ?? 0);
    const posY = Number(this.val(this.d.position, this.xyY) ?? 0);
    const offX = Number(this.val(this.d.offset, this.xyX) ?? 0);
    const offY = Number(this.val(this.d.offset, this.xyY) ?? 0);

    let xMin = -divX / 2, xMax = divX / 2, yMin = -divY / 2, yMax = divY / 2;
    if (this.autoScale && rx && ry) {
      const xs = rx.volts.filter((v) => v != null && isFinite(v));
      const ys = ry.volts.filter((v) => v != null && isFinite(v));
      if (xs.length && ys.length) {
        const xl = Math.min(...xs), xh = Math.max(...xs), xsP = Math.max(xh - xl, 1e-6);
        const yl = Math.min(...ys), yh = Math.max(...ys), ysP = Math.max(yh - yl, 1e-6);
        xMin = xl - 0.1 * xsP; xMax = xh + 0.1 * xsP;
        yMin = yl - 0.1 * ysP; yMax = yh + 0.1 * ysP;
      }
    }
    const xOf = (v) => (this.autoScale || !isFinite(scX) || scX <= 0)
      ? padL + ((v - xMin) / (xMax - xMin)) * gw
      : padL + gw * (0.5 + ((v - offX) / scX + posX) / divX);
    const yOf = (v) => (this.autoScale || !isFinite(scY) || scY <= 0)
      ? padT + gh - ((v - yMin) / (yMax - yMin)) * gh
      : padT + gh * (0.5 - ((v - offY) / scY + posY) / divY);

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
    const xLbl = "X (" + this.xyX + "): " + (isFinite(scX) && scX > 0 && !this.autoScale ? siText(scX, "V/div") : "auto");
    const yLbl = "Y (" + this.xyY + "): " + (isFinite(scY) && scY > 0 && !this.autoScale ? siText(scY, "V/div") : "auto");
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
