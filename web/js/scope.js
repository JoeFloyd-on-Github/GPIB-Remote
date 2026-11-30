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
    this.live = !!view.app.prefs.scopeLive;
    this.autoScale = !!view.app.prefs.scopeAuto;
    this.showTable = false;
    this.settingsAt = 0;
    this.status = h("span", { class: "muted small" });
    this.legend = h("div", { class: "scope-legend" });
    this.liveBtn = h("button", { class: "small", onclick: () => this.setLive(!this.live),
      title: "Read enabled channels' waveforms continuously while this page is open" }, "Live");
    this.autoBtn = h("button", { class: "small", onclick: () => this.setAuto(!this.autoScale),
      title: "Fit all waveforms to the screen instead of using the scope's V/div and s/div graticule" }, "Auto scale");
    this.tableBtn = h("button", { class: "small", onclick: () => this.toggleTable() }, "Table");
    this.canvas = h("canvas", { class: "scope-canvas" });
    this.tip = h("div", { class: "vna-tip", hidden: true });
    this.wrap = h("div", { class: "vna-wrap" }, this.canvas, this.tip);
    this.tableBox = h("div", { class: "chart-table vna-table", hidden: true });
    this.el = h("div", { class: "card vna" },
      h("div", { class: "card-head" }, h("h2", null, "Oscilloscope"), this.status, h("span", { class: "spacer" }),
        this.liveBtn, this.autoBtn,
        h("button", { class: "small", onclick: () => this.readOnce(true), title: "Read enabled waveforms and settings once" }, "Read waveforms"),
        this.tableBtn,
        h("button", { class: "small", onclick: () => this.csv(), title: "Download time-aligned waveforms as CSV" }, "CSV")),
      this.legend,
      this.wrap,
      this.tableBox);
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
    this.setLive(this.live);
  }

  destroy() {
    this.dead = true;
    this.live = false;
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
    const relevant = [this.d.scale, this.d.position, this.d.offset, this.d.enabled,
      this.d.time_scale, this.d.time_position, this.d.trig_level, this.d.trig_source,
      this.d.ymult, this.d.yoff, this.d.yzero, this.d.xincr, this.d.xzero, this.d.pt_off,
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
    this.data.set(id, { volts, times, t: e.t, hasPreambleX: isFinite(xincr) && xincr > 0 });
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

  async _loop() {
    if (this.running) return;
    this.running = true;
    while (this.live && !this.dead) {
      if (this.view.summary.online !== false) {
        const due = Date.now() - this.settingsAt >= SETTINGS_EVERY;
        await this.readOnce(due);
      }
      if (!this.live || this.dead) break;
      await new Promise((r) => setTimeout(r, 250));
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
          for (const n of [this.d.enabled, this.d.scale, this.d.position, this.d.offset, this.d.coupling]) add(n, ch);
        }
        await Promise.all([...sk].map((k) => get(k).catch(() => {})));
        this.settingsAt = Date.now();
      }
      const active = this.channels.filter((ch) => this.enabled(ch));
      const activeMath = this.math.filter((m) => this.mathEnabled(m));
      const preambleKeys = [this.d.ymult, this.d.yoff, this.d.yzero, this.d.xincr, this.d.xzero, this.d.pt_off].filter(Boolean);
      const readKeys = new Set();
      for (const ch of active) {
        for (const pn of preambleKeys) {
          const m = this.view.model, d = (m.readouts || {})[pn];
          if (d && d.query) readKeys.add(this.key(pn, ch));
        }
      }
      for (const m of activeMath) {
        for (const pn of [m.ymult, m.yoff, m.yzero, m.xincr, m.xzero, m.pt_off].filter(Boolean)) {
          const d = (this.view.model.readouts || {})[pn];
          if (d && d.query) readKeys.add(pn);
        }
      }
      for (const k of readKeys) {
        await get(k).catch(() => {});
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
    // Center crosshairs
    ctx.strokeStyle = axis;
    const cx = Math.round(padL + gw / 2) + 0.5, cy = Math.round(padT + gh / 2) + 0.5;
    ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + gh); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(padL, cy); ctx.lineTo(padL + gw, cy); ctx.stroke();

    // Determine time window across all active traces
    const active = this.channels.map((ch, idx) => ({ ch, idx, rec: this.data.get(ch) }))
      .filter((x) => this.enabled(x.ch) && x.rec && x.rec.volts.length);
    const activeMath = this.math.map((m, idx) => ({ m, idx, rec: this.data.get(m.name) }))
      .filter((x) => this.mathEnabled(x.m) && x.rec && x.rec.volts.length);
    const allTraces = [...active.map((a) => ({ label: a.ch || "CH1", rec: a.rec })),
      ...activeMath.map((a) => ({ label: a.m.name, rec: a.rec }))];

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
    for (const { idx, rec } of activeMath) {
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

    // Ground reference markers on left edge (when in scope scale)
    if (!this.autoScale) {
      ctx.font = "11px system-ui, sans-serif";
      ctx.textBaseline = "middle";
      for (const { ch, idx } of active) {
        const pos = Number(this.val(this.d.position, ch) ?? 0);
        const gy = padT + gh * (0.5 - pos / divY);
        if (gy >= padT && gy <= padT + gh) {
          ctx.fillStyle = this.color(idx);
          ctx.fillText((idx + 1) + "▸", 4, gy);
        }
      }
    }

    // Trigger time marker (t = 0) at top
    if (0 >= tMin && 0 <= tMax) {
      const tx = xOf(0);
      ctx.fillStyle = textCol;
      ctx.font = "11px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("▾", tx, padT - 4);
    }

    // Bottom time axis labels
    ctx.fillStyle = textCol;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    ctx.fillText(siText(tMin, "s"), padL, padT + gh + 6);
    ctx.textAlign = "center";
    ctx.fillText(siText((tMin + tMax) / 2, "s"), padL + gw / 2, padT + gh + 6);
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
      ...this.math.filter((m) => this.mathEnabled(m) && this.data.has(m.name)).map((m) => ({ id: m.name, col: m.name })),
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
