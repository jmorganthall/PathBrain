/*
 * PathBrain Field Recorder — visual fill: how the part of the page you can see fills in.
 *
 * From first paint, what is on screen is sampled at a grid of points up to ten times a second,
 * until ten seconds after the start. Each point gets a look: a short hash of the text, image or color block showing
 * there and where it sits. When the page is left, every sample is compared with the last one,
 * so each sample becomes one number: the share of the finished view already in its final place.
 * This is Speed Index's idea (progress toward the final frame) without taking screenshots.
 *
 * Privacy: the looks never leave the page. Only times and shares go into the record.
 *
 * Limits: a CSS background image counts as painted once its element is there, and text still
 * waiting for a web font counts as painted. A point over a rotating banner never settles, so it
 * can only count as filled in the samples that happen to match the last one.
 */
(function (root) {
  "use strict";

  const FILL_VERSION = 2;
  const COLS = 8;
  const ROWS = 5;
  const EVERY_MS = 100;
  /** Sampling may take at most one part in this many of the page's time: a slow sample is
   *  followed by a longer wait. */
  const MAX_SHARE = 20;
  /** The most of a sample done in one go. The rest waits for the next frame, so that looking never
   *  becomes a long task of its own or holds up the page's drawing. */
  const SLICE_MS = 8;
  /** Looking waits for a moment when the page has nothing to do, but no longer than this. */
  const BUSY_MS = 400;
  /** Elements looked at under one point before calling it empty. */
  const MAX_DEPTH = 12;

  /** FNV-1a, 32 bit; never 0, because 0 means "nothing painted here". */
  function hash(text) {
    let h = 0x811c9dc5;
    for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 0x01000193);
    return (h >>> 0) || 1;
  }

  const round = (v, digits) => Math.round(v * 10 ** digits) / 10 ** digits;

  /**
   * The record's fill from the samples. ``snapshots`` is ``[{t, looks: [int, ...]}, ...]`` in
   * time order. Points empty in the last sample are left out (there is nothing to wait for).
   * Consecutive samples with the same share are dropped, except the last, which marks how long
   * the page was watched. Null when nothing was sampled or the final view is empty.
   */
  function summarize(snapshots, endedBy, costMs) {
    if (!snapshots || !snapshots.length) return null;
    const final = snapshots[snapshots.length - 1].looks;
    const points = [];
    for (let i = 0; i < final.length; i++) if (final[i] !== 0) points.push(i);
    if (!points.length) return null;
    const samples = [];
    let previous = null;
    snapshots.forEach((s, n) => {
      let same = 0;
      for (const i of points) if (s.looks[i] === final[i]) same += 1;
      const share = round(same / points.length, 4);
      if (share !== previous || n === snapshots.length - 1) samples.push([round(s.t, 1), share]);
      previous = share;
    });
    return { v: FILL_VERSION, cols: COLS, rows: ROWS, points: points.length, every_ms: EVERY_MS,
      taken: snapshots.length, samples, end_ms: round(snapshots[snapshots.length - 1].t, 1),
      ended_by: endedBy, cost_ms: round(costMs || 0, 1) };
  }

  // ── In the page (content script only) ─────────────────────────────────────────────────

  function ownText(el) {
    let out = "";
    for (const n of el.childNodes) {
      if (n.nodeType === 3 && n.data.trim()) out += n.data.trim();
      if (out.length > 80) break;
    }
    return out.slice(0, 80);
  }

  /** What one element paints, as a string, or null when it paints nothing of its own. */
  function paintOf(el, win) {
    const tag = el.localName;
    if (tag === "html" || tag === "body") return null;
    const style = win.getComputedStyle(el);
    if (style.visibility !== "visible" || Number(style.opacity) === 0) return null;
    if (tag === "img") {
      return el.complete && el.naturalWidth > 0 ? "i" + (el.currentSrc || el.src) : null;
    }
    if (tag === "video") return el.readyState >= 2 ? "v" : el.poster ? "p" + el.poster : null;
    if (tag === "canvas" || tag === "svg" || tag === "iframe") return tag;
    const text = ownText(el);
    if (text) return "t" + text;
    if (tag === "input" || tag === "textarea" || tag === "select") return "f" + (el.placeholder || "");
    if (style.backgroundImage !== "none") return "b" + style.backgroundImage.slice(0, 200);
    if (!/^(transparent|rgba\(.*, 0\))$/.test(style.backgroundColor)) return "c" + style.backgroundColor;
    return null;
  }

  function stackAt(rootNode, x, y) {
    let stack = rootNode.elementsFromPoint(x, y);
    // Step into open shadow roots (Reddit, YouTube): the host alone says nothing.
    for (let guard = 0; guard < 6; guard++) {
      const top = stack[0];
      const inner = top && top.shadowRoot && top.shadowRoot.elementsFromPoint(x, y);
      if (!inner || !inner.length || inner[0] === top) break;
      stack = inner.concat(stack.filter((el) => !inner.includes(el)));
    }
    return stack;
  }

  /** The wait after a sample that cost ``ms``. */
  function nextWait(ms) {
    return Math.max(EVERY_MS, ms * (MAX_SHARE - 1));
  }

  /** One sample, a slice at a time: ``step(ms)`` looks at points for that long and says
   *  whether that was all. ``looks`` holds a look per grid point, 0 where nothing is painted. */
  function startLook(doc, win) {
    const looks = new Array(COLS * ROWS).fill(0);
    const seen = new Map(); // one element often covers many points
    const w = win.innerWidth;
    const h = win.innerHeight;
    let at = 0;
    function lookOf(el) {
      let look = seen.get(el);
      if (look !== undefined) return look;
      const paint = paintOf(el, win);
      if (paint === null) look = 0;
      else {
        const box = el.getBoundingClientRect();
        // Position to 8 px, so content that is pushed around hasn't landed yet.
        look = hash(paint + "|" + Math.round(box.left / 8) + "|" + Math.round(box.top / 8));
      }
      seen.set(el, look);
      return look;
    }
    function lookAt(i) {
      const x = ((i % COLS) + 0.5) * (w / COLS);
      const y = (Math.floor(i / COLS) + 0.5) * (h / ROWS);
      // The top element usually answers, and asking for it alone costs half as much.
      const top = doc.elementFromPoint(x, y);
      if (!top || top === doc.body || top === doc.documentElement) return 0;
      let look = top.shadowRoot ? 0 : lookOf(top);
      if (look === 0) {
        const stack = stackAt(doc, x, y);
        for (let d = 0; d < stack.length && d < MAX_DEPTH && look === 0; d++) look = lookOf(stack[d]);
      }
      return look;
    }
    return { looks, step(ms) {
      if (!doc.body) return true;
      const began = win.performance.now();
      while (at < looks.length) {
        looks[at] = lookAt(at);
        at += 1;
        if (win.performance.now() - began >= ms) break;
      }
      return at === looks.length;
    } };
  }

  /**
   * Sample from first paint until ``windowMs``, the first input or scroll (the view is no longer the
   * load's), or ``stop()``. Nothing is looked at before first paint, so looking can't delay it.
   * Samples are taken after a frame is drawn, so a hidden tab, which draws none, adds none, and in the
   * page's spare time, so they don't hold up its own work.
   * ``stop(reason)`` returns the fill.
   */
  function watch(win, windowMs) {
    const doc = win.document;
    const perf = win.performance;
    const snapshots = [];
    let cost = 0;
    let endedBy = null;
    let changedAt = 0;
    let look = null; // the sample being taken: {t, cost, looks, step}
    const inputs = ["keydown", "pointerdown", "wheel", "touchstart", "scroll"];
    const onInput = () => end("input");

    function end(reason) {
      if (endedBy !== null) return;
      endedBy = reason;
      for (const t of inputs) win.removeEventListener(t, onInput, { capture: true });
    }
    function sample(idle) {
      if (endedBy !== null) return;
      const t = perf.now();
      if (t > windowMs) { end("window"); return; }
      let done = true;
      try {
        if (!look) look = Object.assign(startLook(doc, win), { t, cost: 0 });
        done = look.step(idle.didTimeout ? SLICE_MS : Math.min(SLICE_MS, idle.timeRemaining()));
      } catch (_e) { look = null; } // a page mid-teardown: skip this sample
      const took = perf.now() - t;
      cost += took;
      if (!look) { win.setTimeout(next, EVERY_MS); return; }
      look.cost += took;
      if (!done) { next(); return; }
      const last = snapshots[snapshots.length - 1];
      if (!last || look.looks.some((v, i) => v !== last.looks[i])) changedAt = t;
      snapshots.push({ t: look.t, looks: look.looks });
      const wait = nextWait(look.cost);
      look = null;
      win.setTimeout(next, wait);
    }
    function next() {
      if (endedBy !== null) return;
      win.requestAnimationFrame(() => win.requestIdleCallback(sample, { timeout: BUSY_MS }));
    }
    for (const t of inputs) win.addEventListener(t, onInput, { capture: true, passive: true });
    const paints = new win.PerformanceObserver((list) => {
      if (!list.getEntries().some((e) => e.name === "first-contentful-paint")) return;
      paints.disconnect();
      next();
    });
    paints.observe({ type: "paint", buffered: true });
    return { changedAt: () => changedAt, stop(reason) { end(reason); return summarize(snapshots, endedBy, cost); } };
  }

  const api = { FILL_VERSION, COLS, ROWS, EVERY_MS, SLICE_MS, BUSY_MS, hash, nextWait, summarize, watch };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainFill = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
