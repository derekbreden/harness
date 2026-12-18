/* voice-led-film kit: a deterministic stage for pictures drawn in code and timed to words.
 *
 * Every frame is a pure function of time. Scenes build their elements once, then a draw(t)
 * sets every opacity, transform and path from t alone: no CSS transitions, no timers, so the
 * preview, a still and a rendered frame at the same time are the same picture.
 *
 * Loaded by stage.html after design.json, words.json and cues.json; the film's own scene
 * files then call VLF.scene(...).
 */
(function () {
  "use strict";
  const VLF = (window.VLF = {});
  const SVGNS = "http://www.w3.org/2000/svg";

  VLF.t = 0;
  VLF.words = [];
  VLF.cues = [];
  VLF.chapters = [];
  VLF.design = {};
  VLF.scenes = [];
  VLF.overlays = [];

  // ---------------------------------------------------------------- numbers and easing
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  VLF.clamp = clamp;
  VLF.lerp = (a, b, p) => a + (b - a) * p;
  VLF.ease = {
    linear: (p) => p,
    outQuad: (p) => 1 - (1 - p) * (1 - p),
    outCubic: (p) => 1 - Math.pow(1 - p, 3),
    outQuint: (p) => 1 - Math.pow(1 - p, 5),
    outExpo: (p) => (p >= 1 ? 1 : 1 - Math.pow(2, -10 * p)),
    inCubic: (p) => p * p * p,
    inOutSine: (p) => -(Math.cos(Math.PI * p) - 1) / 2,
    inOutCubic: (p) => (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2),
    outBack: (p) => {
      const s = 1.70158;
      return 1 + (s + 1) * Math.pow(p - 1, 3) + s * Math.pow(p - 1, 2);
    },
    outBackSoft: (p) => {
      const s = 0.9;
      return 1 + (s + 1) * Math.pow(p - 1, 3) + s * Math.pow(p - 1, 2);
    },
    outElastic: (p) =>
      p <= 0 ? 0 : p >= 1 ? 1 : Math.pow(2, -10 * p) * Math.sin(((p * 10 - 0.75) * 2 * Math.PI) / 3) + 1,
    anticipate: (p) => {
      const s = 1.4;
      return p * p * ((s + 1) * p - s);
    },
  };
  const easeOf = (e) => (typeof e === "function" ? e : VLF.ease[e || "outCubic"] || VLF.ease.outCubic);

  /** Eased 0..1 progress of t through [start, start + dur]. */
  VLF.prog = (t, start, dur, ease) => easeOf(ease)(clamp((t - start) / Math.max(dur, 1e-6)));

  /** A damped spring from 0 toward 1, `since` seconds after release; overshoots when lightly damped. */
  VLF.spring = (since, { stiffness = 170, damping = 14, mass = 1 } = {}) => {
    if (since <= 0) return 0;
    const w0 = Math.sqrt(stiffness / mass);
    const zeta = damping / (2 * Math.sqrt(stiffness * mass));
    if (zeta < 1) {
      const wd = w0 * Math.sqrt(1 - zeta * zeta);
      return 1 - Math.exp(-zeta * w0 * since) * (Math.cos(wd * since) + ((zeta * w0) / wd) * Math.sin(wd * since));
    }
    return 1 - Math.exp(-w0 * since) * (1 + w0 * since);
  };

  /** Seeded generator, so particles and jitter repeat exactly frame to frame and run to run. */
  VLF.rand = (seed) => {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  };

  // ---------------------------------------------------------------- words and cues
  VLF.norm = (s) => String(s).toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[^a-z0-9'.\-]/g, "").replace(/[.\-]+$/g, "").replace(/^[.\-]+/, "");

  /** Index of the first word at or after time `after` where `phrase` matches word for word. */
  VLF.find = (phrase, after = 0) => {
    const toks = String(phrase).split(/\s+/).map(VLF.norm).filter(Boolean);
    for (let i = 0; i < VLF.words.length; i++) {
      if (VLF.words[i].start < after - 1e-6) continue;
      let ok = true;
      for (let j = 0; j < toks.length; j++) {
        const w = VLF.words[i + j];
        if (!w || VLF.norm(w.word) !== toks[j]) {
          ok = false;
          break;
        }
      }
      if (ok) return i;
    }
    return -1;
  };
  const found = (phrase, after) => {
    const i = VLF.find(phrase, after);
    if (i < 0) throw new Error(`voice-led-film: no words "${phrase}" at or after ${after}s`);
    return i;
  };
  /** Onset of the phrase (first word start). */
  VLF.at = (phrase, after = 0) => VLF.words[found(phrase, after)].start;
  /** End of the phrase (last word end). */
  VLF.end = (phrase, after = 0) => {
    const i = found(phrase, after);
    const n = String(phrase).split(/\s+/).filter(Boolean).length;
    return VLF.words[Math.min(VLF.words.length - 1, i + n - 1)].end;
  };
  VLF.cue = (id) => {
    const c = VLF.cues.find((x) => x.id === id);
    if (!c) throw new Error(`voice-led-film: no cue "${id}"`);
    return c;
  };
  /** Start time of a cue id, a phrase, or a number of seconds. */
  VLF.when = (ref) => (typeof ref === "number" ? ref : VLF.cues.some((c) => c.id === ref) ? VLF.cue(ref).start : VLF.at(ref));

  /** Resolve cue `at` fields into start/end times; a phrase is searched strictly after the cue before it. */
  VLF.resolveCues = (sheet, words, duration) => {
    const cues = [];
    let cursor = -1;
    for (const raw of sheet.cues || []) {
      const c = { ...raw };
      if (typeof c.at === "number") c.start = c.at;
      else if (typeof c.at === "string" && /^#\d+$/.test(c.at)) c.start = words[Number(c.at.slice(1))].start;
      else c.start = VLF.at(c.at, cursor + 1e-3);
      cursor = c.start;
      cues.push(c);
    }
    cues.forEach((c, i) => (c.end = i + 1 < cues.length ? cues[i + 1].start : duration));
    return cues;
  };

  // ---------------------------------------------------------------- elements
  VLF.el = (tag, attrs = {}, parent = null, text = null) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "style" && typeof v === "object") Object.assign(e.style, v);
      else if (k === "class") e.className = v;
      else e.setAttribute(k, v);
    }
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  };
  VLF.s = (tag, attrs = {}, parent = null, text = null) => {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  };
  /** A full-frame SVG in stage pixels (1920 x 1080 by default). */
  VLF.svgLayer = (parent) => {
    const [w, h] = VLF.design.size || [1920, 1080];
    return VLF.s("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, class: "vlf-layer" }, parent);
  };

  /**
   * Show an element over time: enter at `at` and optionally leave at `out`.
   *   from: {opacity, x, y, scale, rotate}  where it starts (defaults: opacity 0)
   *   to:   {opacity, x, y, scale, rotate}  where it goes when it leaves (defaults: opacity 0)
   *   dur / outDur in seconds, ease / outEase by name; origin [x, y] for scale and rotate.
   * Returns the entrance progress so callers can chain detail onto it.
   */
  VLF.show = (el, t, spec) => {
    const at = spec.at ?? 0;
    const dur = spec.dur ?? 0.45;
    const from = { opacity: 0, x: 0, y: 0, scale: 1, rotate: 0, ...(spec.from || {}) };
    const to = { opacity: 0, x: 0, y: 0, scale: 1, rotate: 0, ...(spec.to || {}) };
    const p = VLF.prog(t, at, dur, spec.ease || "outCubic");
    const raw = clamp((t - at) / Math.max(dur, 1e-6));
    let q = 0;
    if (spec.out != null) q = VLF.prog(t, spec.out, spec.outDur ?? 0.3, spec.outEase || "inOutSine");
    const lerp = VLF.lerp;
    const opacity = lerp(lerp(from.opacity, 1, clamp(raw * 1.6)), to.opacity, q);
    const x = lerp(lerp(from.x, 0, p), to.x, q);
    const y = lerp(lerp(from.y, 0, p), to.y, q);
    const sc = lerp(lerp(from.scale, 1, p), to.scale, q);
    const rot = lerp(lerp(from.rotate, 0, p), to.rotate, q);
    VLF.place(el, { x, y, scale: sc, rotate: rot, opacity, origin: spec.origin });
    return p;
  };

  /** Set transform and opacity directly; origin is [x, y] in the element's own coordinates. */
  VLF.place = (el, { x = 0, y = 0, scale = 1, rotate = 0, opacity = 1, origin = null } = {}) => {
    const visible = opacity > 0.002;
    el.style.opacity = visible ? String(+opacity.toFixed(4)) : "0";
    el.style.visibility = visible ? "visible" : "hidden";
    const [ox, oy] = origin || [0, 0];
    if (el instanceof SVGElement) {
      el.setAttribute(
        "transform",
        `translate(${x.toFixed(2)} ${y.toFixed(2)}) translate(${ox} ${oy}) rotate(${rotate.toFixed(3)}) scale(${scale.toFixed(4)}) translate(${-ox} ${-oy})`
      );
    } else {
      el.style.transformOrigin = `${ox}px ${oy}px`;
      el.style.transform = `translate(${x.toFixed(2)}px, ${y.toFixed(2)}px) rotate(${rotate.toFixed(3)}deg) scale(${scale.toFixed(4)})`;
    }
  };

  /** Draw a stroked SVG path on from 0 to its full length (and optionally off again). */
  VLF.drawOn = (path, t, at, dur = 0.6, ease = "inOutCubic", out = null, outDur = 0.4) => {
    if (!path.__len) path.__len = path.getTotalLength();
    const len = path.__len;
    const p = VLF.prog(t, at, dur, ease);
    const q = out == null ? 0 : VLF.prog(t, out, outDur, "inOutSine");
    path.style.strokeDasharray = `${len} ${len}`;
    path.style.strokeDashoffset = String(len * (1 - p) - len * q);
    path.style.visibility = p > 0 && q < 1 ? "visible" : "hidden";
    return p;
  };

  /** Reveal text a character at a time at `cps` characters per second. */
  VLF.type = (el, text, t, at, cps = 28) => {
    const n = clamp(Math.floor((t - at) * cps), 0, text.length);
    if (el.__typed !== n) {
      el.textContent = text.slice(0, n);
      el.__typed = n;
    }
    return n / Math.max(text.length, 1);
  };

  /** Count a number up from `from` to `to` over `dur`. */
  VLF.count = (el, t, at, dur, from, to, fmt = (v) => Math.round(v).toLocaleString("en-US")) => {
    const v = VLF.lerp(from, to, VLF.prog(t, at, dur, "outExpo"));
    const s = fmt(v);
    if (el.textContent !== s) el.textContent = s;
  };

  /** Blink schedule for a cast member: eyes close for ~0.12 s every few seconds, seeded. */
  VLF.blink = (t, seed = 1) => {
    const r = VLF.rand(seed * 7919);
    let at = r() * 2.5;
    while (at < t + 0.2) {
      if (t >= at && t < at + 0.12) return 1 - Math.abs((t - at) / 0.06 - 1);
      at += 2.2 + r() * 2.8;
    }
    return 0;
  };

  // ---------------------------------------------------------------- scenes
  /**
   * Register a scene. from/to take cue ids, phrases or seconds.
   *   enter: "cut" | "fade" | "rise" | "push"   (default "cut"), enterDur seconds
   *   build(root) returns draw(t) and runs once; draw(t) runs every frame while the scene is on.
   */
  VLF.scene = (id, opts, build) => {
    const from = VLF.when(opts.from ?? 0);
    const to = opts.to == null ? Infinity : VLF.when(opts.to);
    VLF.scenes.push({ id, from, to, enter: opts.enter || "cut", enterDur: opts.enterDur ?? 0.35, build, root: null, draw: null });
  };
  /** Register an always-on layer drawn above every scene (but below captions). */
  VLF.overlay = (id, build) => VLF.overlays.push({ id, build, root: null, draw: null });

  // ---------------------------------------------------------------- chrome: captions and tracker
  /** Group words into caption chunks: break at sentence ends, pauses, or length. */
  VLF.captionChunks = (words, opts = {}) => {
    const maxChars = opts.max_chars ?? 32;
    const maxDur = opts.max_seconds ?? 2.8;
    const gapBreak = opts.pause ?? 0.32;
    const chunks = [];
    let cur = [];
    const flush = () => {
      if (cur.length) chunks.push(cur);
      cur = [];
    };
    words.forEach((w, i) => {
      const text = cur.map((x) => x.word).join(" ");
      const prev = words[i - 1];
      if (
        cur.length &&
        (text.length + 1 + w.word.length > maxChars || w.end - cur[0].start > maxDur || (prev && w.start - prev.end > gapBreak))
      )
        flush();
      cur.push({ ...w, index: i });
      if (/[.!?:;]$/.test(w.word)) flush();
    });
    flush();
    return chunks.map((ws, i) => {
      const next = chunks[i + 1];
      const tail = ws[ws.length - 1].end + (opts.hold ?? 0.45);
      return { words: ws, start: ws[0].start - 0.06, end: next ? Math.min(tail, next[0].start - 0.06) : tail };
    });
  };

  function buildChrome(stage) {
    const d = VLF.design;
    const chrome = VLF.el("div", { class: "vlf-chrome" }, stage);
    const parts = { chrome };
    if ((d.captions || {}).on !== false && VLF.words.length) {
      parts.chunks = VLF.captionChunks(VLF.words, d.captions || {});
      parts.capBox = VLF.el("div", { class: "vlf-caption" }, chrome);
      parts.capLine = VLF.el("div", { class: "vlf-caption-line" }, parts.capBox);
      parts.capChunk = -1;
    }
    if ((d.tracker || {}).on !== false && VLF.chapters.length) {
      parts.tracker = VLF.el("div", { class: "vlf-tracker" }, chrome);
      parts.marks = VLF.chapters
        .filter((c) => !c.hidden)
        .map((c, i) => {
          const m = VLF.el("div", { class: "vlf-mark" }, parts.tracker);
          VLF.el("span", { class: "vlf-mark-n" }, m, String(i + 1));
          VLF.el("span", { class: "vlf-mark-label" }, m, c.label);
          return { id: c.id, el: m };
        });
    }
    return parts;
  }

  function drawChrome(parts, t) {
    if (parts.capBox) {
      const k = parts.chunks.findIndex((c) => t >= c.start && t < c.end);
      if (k !== parts.capChunk) {
        parts.capLine.textContent = "";
        parts.spans = [];
        if (k >= 0)
          for (const w of parts.chunks[k].words) {
            parts.spans.push({ w, el: VLF.el("span", { class: "vlf-word" }, parts.capLine, w.word) });
            parts.capLine.appendChild(document.createTextNode(" "));
          }
        parts.capChunk = k;
      }
      parts.capBox.style.visibility = k >= 0 ? "visible" : "hidden";
      for (const { w, el } of parts.spans || []) {
        const next = VLF.words[w.index + 1];
        const speaking = t >= w.start && t < Math.max(w.end, next ? Math.min(next.start, w.end + 0.25) : w.end + 0.25);
        el.className = "vlf-word" + (speaking ? " is-now" : t >= w.start ? " is-said" : "");
      }
    }
    if (parts.tracker) {
      const cue = [...VLF.cues].reverse().find((c) => t >= c.start);
      const lit = new Set(cue && cue.lights ? cue.lights : cue && cue.chapter ? [cue.chapter] : []);
      const order = VLF.chapters.map((c) => c.id);
      const curIdx = cue ? order.indexOf(cue.chapter) : -1;
      for (const m of parts.marks) {
        const idx = order.indexOf(m.id);
        m.el.className = "vlf-mark" + (lit.has(m.id) ? " is-now" : idx >= 0 && idx < curIdx ? " is-done" : "");
      }
      const first = VLF.cues.find((c) => VLF.chapters.some((ch) => ch.id === c.chapter && !ch.hidden));
      const showAt = (VLF.design.tracker || {}).from != null ? VLF.when(VLF.design.tracker.from) : first ? first.start : 0;
      VLF.show(parts.tracker, t, { at: showAt, dur: 0.5, from: { opacity: 0, y: -24 }, ease: "outBack" });
    }
  }

  // ---------------------------------------------------------------- boot and render
  let chromeParts = null;
  let stageEl = null;

  VLF.boot = async ({ design, words, cues }) => {
    VLF.design = design || {};
    VLF.words = (words || []).map((w) => ({ word: String(w.word).trim(), start: +w.start, end: +w.end }));
    VLF.chapters = (cues && cues.chapters) || [];
    VLF.duration = (cues && cues.end) || (VLF.words.length ? VLF.words[VLF.words.length - 1].end + 2 : 10);
    VLF.cues = VLF.resolveCues(cues || { cues: [] }, VLF.words, VLF.duration);
    const [w, h] = VLF.design.size || [1920, 1080];
    const root = document.documentElement;
    const c = VLF.design.color || {};
    for (const [k, v] of Object.entries(c)) root.style.setProperty(`--${k}`, v);
    const type = VLF.design.type || {};
    if (type.display) root.style.setProperty("--display", type.display);
    if (type.mono) root.style.setProperty("--mono", type.mono);
    for (const f of VLF.design.fonts || []) {
      const face = new FontFace(f.family, `url(${f.src})`, { weight: f.weight || "100 900", style: f.style || "normal" });
      document.fonts.add(await face.load());
    }
    stageEl = document.getElementById("stage");
    stageEl.style.width = w + "px";
    stageEl.style.height = h + "px";
  };

  VLF.start = async () => {
    const scenesEl = VLF.el("div", { class: "vlf-scenes" }, stageEl);
    for (const s of VLF.scenes) {
      s.root = VLF.el("div", { class: "vlf-scene", "data-scene": s.id }, scenesEl);
      s.draw = s.build(s.root) || (() => {});
    }
    const overEl = VLF.el("div", { class: "vlf-overlays" }, stageEl);
    for (const o of VLF.overlays) {
      o.root = VLF.el("div", { class: "vlf-overlay", "data-overlay": o.id }, overEl);
      o.draw = o.build(o.root) || (() => {});
    }
    chromeParts = buildChrome(stageEl);
    const imgs = [...document.querySelectorAll("img")];
    await Promise.all(imgs.map((i) => (i.decode ? i.decode().catch(() => {}) : null)));
    await document.fonts.ready;
    VLF.renderAt(0);
    window.vlfReady = true;
  };

  VLF.renderAt = (t) => {
    VLF.t = t;
    for (const s of VLF.scenes) {
      const on = t >= s.from && t < s.to;
      if (!on) {
        s.root.style.display = "none";
        continue;
      }
      s.root.style.display = "block";
      const since = t - s.from;
      const p = s.enter === "cut" ? 1 : VLF.ease.outCubic(clamp(since / s.enterDur));
      s.root.style.opacity = String(s.enter === "cut" ? 1 : p);
      s.root.style.transform =
        s.enter === "rise" ? `translateY(${(1 - p) * 40}px)` : s.enter === "push" ? `translateX(${(1 - p) * 120}px)` : "";
      s.draw(t, since);
    }
    for (const o of VLF.overlays) o.draw(t);
    if (chromeParts) drawChrome(chromeParts, t);
    return VLF.metrics();
  };

  /** What a still check needs: the smallest visible text, and anything outside the safe area. */
  VLF.metrics = () => {
    const [w, h] = VLF.design.size || [1920, 1080];
    const safe = VLF.design.safe ?? 0.05;
    const box = stageEl.getBoundingClientRect();
    const scale = box.width / w;
    const out = { t: VLF.t, min_text_px: null, small_text: [], outside_safe: [] };
    const minPx = (VLF.design.type || {}).min_px ?? 30;
    const walker = document.createTreeWalker(stageEl, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const text = node.textContent.trim();
      if (!text) continue;
      const el = node.parentElement;
      if (!el) continue;
      let hidden = false;
      let opacity = 1;
      for (let a = el; a && a !== stageEl; a = a.parentElement) {
        const cs = getComputedStyle(a);
        opacity *= parseFloat(cs.opacity);
        // Text in motion between two places (flying into the tracker, say) opts out with this attribute.
        if (cs.display === "none" || cs.visibility === "hidden" || opacity < 0.05 || a.hasAttribute("data-vlf-transient")) {
          hidden = true;
          break;
        }
      }
      if (hidden) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const rects = [...range.getClientRects()].filter((r) => r.width > 0 && r.height > 0);
      if (!rects.length) continue;
      const fs = parseFloat(getComputedStyle(el).fontSize) || 0;
      // Effective size on the stage: the font size times every scale applied on the way up.
      let k = 1;
      if (el instanceof SVGGraphicsElement && el.getScreenCTM()) {
        const m = el.getScreenCTM();
        k = Math.hypot(m.c, m.d) / scale; // vertical scale: glyph height, so a sideways flip is not "small"
      } else if (el.offsetHeight > 0) {
        k = el.getBoundingClientRect().height / el.offsetHeight / scale;
      }
      const eff = Math.round(fs * k * 10) / 10;
      if (out.min_text_px == null || eff < out.min_text_px) out.min_text_px = eff;
      if (eff < minPx) out.small_text.push({ text: text.slice(0, 40), px: eff });
      for (const r of rects) {
        const x0 = (r.left - box.left) / scale,
          y0 = (r.top - box.top) / scale,
          x1 = (r.right - box.left) / scale,
          y1 = (r.bottom - box.top) / scale;
        if (x0 < w * safe - 1 || y0 < h * safe - 1 || x1 > w * (1 - safe) + 1 || y1 > h * (1 - safe) + 1) {
          out.outside_safe.push({ text: text.slice(0, 40), box: [Math.round(x0), Math.round(y0), Math.round(x1), Math.round(y1)] });
          break;
        }
      }
    }
    return out;
  };

  // ---------------------------------------------------------------- live preview
  /** Play against an <audio> element: the picture follows the sound's own clock. */
  VLF.play = (audio) => {
    const fit = () => {
      const [w, h] = VLF.design.size || [1920, 1080];
      const s = Math.min(window.innerWidth / w, (window.innerHeight - 44) / h);
      stageEl.style.transform = `scale(${s})`;
    };
    window.addEventListener("resize", fit);
    fit();
    const tick = () => {
      VLF.renderAt(audio.currentTime);
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };
})();
