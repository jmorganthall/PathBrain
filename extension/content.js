/*
 * PathBrain Field Recorder — content script. Injected only on allow-listed sites (the
 * service worker registers it for exactly those hosts, after the user grants each one).
 * Observes the page's own performance entries, never its content, and sends ONE record
 * per page load to the service worker when the page is hidden or unloaded.
 *
 * Full page loads only. Single-page apps (YouTube, Reddit, Facebook, Instagram) change
 * route without a new document, and FCP/LCP/TTFB do not fire again for those, so an in-app
 * navigation produces no record of its own; long tasks are counted only in the load window.
 */
(function () {
  "use strict";
  const R = globalThis.PathBrainRecord;
  const F = globalThis.PathBrainFill;
  if (!R || !F || window.top !== window || globalThis.__pathbrainRecorder) return;
  globalThis.__pathbrainRecorder = true;

  const obs = { fcp: null, lcp: null, shifts: [], longTasks: [], resources: [], hiddenBeforePaint: document.visibilityState === "hidden" };
  let sent = false;
  // Lab rounds only (lib/lab.js turns these into flags): was the page hidden before it was
  // left, and how far apart the screen was drawing.
  let hidden = obs.hiddenBeforePaint;
  // Null: the page was left before the lab asked, so it was only passed through (a redirect).
  let frameMs = null;
  const FRAME_WAIT_MS = 1500;
  let touched = false; // someone typed, clicked or scrolled here
  // Read up front: a page that is going away is gone before an async read answers, and its
  // record with it. Until the list arrives nothing is sent.
  let sites = [];
  chrome.storage.local.get({ sites: [] }, (got) => { sites = got.sites || []; });
  const fill = F.watch(window, R.LOAD_WINDOW_MS);

  // When the page last did something: painted, moved, worked or received a file.
  let changedAt = 0;

  function observe(type, onEntries) {
    try {
      const po = new PerformanceObserver((list) => {
        const entries = list.getEntries();
        for (const e of entries) changedAt = Math.max(changedAt, e.renderTime || e.loadTime || 0, e.responseEnd || e.startTime + (e.duration || 0));
        onEntries(entries);
      });
      po.observe({ type, buffered: true });
      return po;
    } catch (_e) {
      return null; // entry type unsupported: that field stays null
    }
  }

  observe("paint", (entries) => {
    for (const e of entries) if (e.name === "first-contentful-paint") obs.fcp = e.startTime;
  });
  // LCP stops at the first input or the page going hidden (the web-vitals convention).
  let lcpFinal = false;
  observe("largest-contentful-paint", (entries) => {
    if (lcpFinal) return;
    const last = entries[entries.length - 1];
    if (last) obs.lcp = last.renderTime || last.loadTime || last.startTime;
  });
  ["keydown", "pointerdown"].forEach((t) => addEventListener(t, () => { lcpFinal = true; }, { once: true, capture: true, passive: true }));
  ["keydown", "pointerdown", "wheel"].forEach((t) => addEventListener(t, () => { touched = true; }, { once: true, capture: true, passive: true }));
  observe("layout-shift", (entries) => {
    for (const e of entries) obs.shifts.push({ value: e.value, startTime: e.startTime, hadRecentInput: e.hadRecentInput });
  });
  observe("longtask", (entries) => {
    for (const e of entries) obs.longTasks.push({ duration: e.duration, startTime: e.startTime });
  });

  // Observed rather than read at the end: the page's own buffer stops at 250 entries.
  observe("resource", (entries) => {
    for (const e of entries) obs.resources.push({ responseEnd: e.responseEnd, transferSize: e.transferSize });
  });

  /** Hidden at any time since navigation, including before this script ran. */
  function wasHidden() {
    return performance.getEntriesByType("visibility-state").some((e) => e.name === "hidden");
  }

  /** What kind of page this turned out to be: yes/no answers and a status, never its content. */
  function pageKind() {
    const nav = performance.getEntriesByType("navigation")[0];
    return { status: (nav && nav.responseStatus) || null, blocked: R.looksBlocked(document.title)
      || !!document.querySelector("#challenge-form, #challenge-running, form[action*='captcha' i]"),
      sign_in: R.looksLikeSignIn(location.hostname + location.pathname) };
  }

  // Asked by the lab once the page has settled, so counting frames can't affect its timings.
  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (!msg || msg.type !== "pb-frames") return undefined;
    const at = [];
    const done = () => { if (reply) { frameMs = R.frameInterval(at) ?? FRAME_WAIT_MS; reply(Object.assign(pageKind(), { frame_ms: frameMs })); reply = null; } };
    const step = (t) => { at.push(t); if (at.length > 10) done(); else requestAnimationFrame(step); };
    requestAnimationFrame(step);
    setTimeout(done, FRAME_WAIT_MS);
    return true; // answered later
  });

  // Asked by the lab after the load event: answer once nothing has changed for ``quiet_ms``, or
  // ``most_ms`` after that event.
  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (!msg || msg.type !== "pb-quiet") return undefined;
    const nav = performance.getEntriesByType("navigation")[0];
    const loaded = (nav && nav.loadEventEnd) || performance.now();
    const look = () => {
      const now = performance.now();
      const wait = Math.min(R.quietAt(loaded, [changedAt, fill.changedAt()], msg.quiet_ms), loaded + msg.most_ms) - now;
      if (wait <= 0) reply({ after_ms: Math.round(now - loaded) });
      else setTimeout(look, Math.min(wait, 100));
    };
    look();
    return true; // answered later
  });

  function send() {
    if (sent) return;
    sent = true;
    lcpFinal = true;
    const nav = performance.getEntriesByType("navigation")[0];
    const payload = {
      url: location.href, // reduced to its hostname by buildRecord, below, before it leaves this page
      navigation: nav ? { type: nav.type, responseStart: nav.responseStart, responseEnd: nav.responseEnd,
        loadEventEnd: nav.loadEventEnd } : null,
      fcp: obs.fcp, lcp: obs.lcp, shifts: obs.shifts, longTasks: obs.longTasks,
      resources: obs.resources, fill: fill.stop("left"), startedAt: performance.timeOrigin,
      hiddenBeforePaint: obs.hiddenBeforePaint, recordedAt: Date.now(),
    };
    const record = R.buildRecord(payload, sites);
    if (!record) return;
    try {
      chrome.runtime.sendMessage({ type: "pb-record", record, hidden: hidden || wasHidden(), touched, frame_ms: frameMs });
    } catch (_e) { /* extension reloaded: drop this one */ }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      if (!sent) hidden = true; // leaving the page sends first (pagehide), so this is a real hide
      if (obs.fcp === null) obs.hiddenBeforePaint = true;
      send();
    }
  }, { capture: true });
  addEventListener("pagehide", send, { capture: true });
})();
