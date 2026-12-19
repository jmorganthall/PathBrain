/*
 * PathBrain Field Recorder — lab mode helpers (pure; tested in test/lab.test.js).
 *
 * In lab mode the extension is PathBrain's test machine: once a minute it asks PathBrain
 * whether a profile is live for testing (GET /api/lab/window). When one is, and nobody is
 * using this computer, it loads the lab sites in a window of its own, collects the record
 * each load makes, and posts the round (POST /api/lab/samples). PathBrain switches the
 * settings; this computer does the measuring.
 */
(function (root) {
  "use strict";

  const WINDOW_PATH = "/api/lab/window";
  const SAMPLES_PATH = "/api/lab/samples";
  /** Run a round only after this long with no keyboard or mouse input here. */
  const IDLE_SECONDS = 300;
  /** Give up waiting for one page to finish loading after this long. */
  const PAGE_TIMEOUT_MS = 30000;
  /** After the load event, wait this long so late paints (LCP) land before the page is left. */
  const SETTLE_MS = 3000;
  const MAX_LOADS = 60;

  function windowUrl(origin) { return origin + WINDOW_PATH; }
  function samplesUrl(origin) { return origin + SAMPLES_PATH; }

  /**
   * The pages one round loads, in order: every site once, then every site again, so a
   * site's later loads (warm cache, as in everyday browsing) are spread across the round.
   */
  function roundPlan(sites, loadsPerSite) {
    const out = [];
    const passes = Math.max(1, Math.min(Number(loadsPerSite) || 1, 10));
    for (let p = 0; p < passes; p++) {
      for (const site of sites || []) {
        if (typeof site === "string" && /^[a-z0-9.-]+$/.test(site)) out.push("https://" + site + "/");
      }
    }
    return out.slice(0, MAX_LOADS);
  }

  /**
   * Should this tick run a round? Only when the lab is on, PathBrain has a window open that
   * this computer hasn't measured yet, and the computer is idle or locked (never while
   * someone is using it).
   */
  function shouldRun({ labEnabled, idleState, window, lastWindowId }) {
    if (!labEnabled || !window || window.open !== true) return false;
    if (!Number.isInteger(window.window_id) || window.window_id === lastWindowId) return false;
    return idleState === "idle" || idleState === "locked";
  }

  /** The upload body for one round. ``device`` is trimmed and capped; empty becomes null. */
  function batchBody(windowId, device, records) {
    const name = typeof device === "string" ? device.trim().slice(0, 64) : "";
    return { window_id: windowId, device: name || null, records: (records || []).slice(0, 500) };
  }

  function authInit(token, method, body) {
    const init = {
      method,
      headers: { Authorization: "Bearer " + String(token).trim() },
      credentials: "omit",
      cache: "no-store",
    };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    return init;
  }

  const api = { WINDOW_PATH, SAMPLES_PATH, IDLE_SECONDS, PAGE_TIMEOUT_MS, SETTLE_MS, MAX_LOADS,
    windowUrl, samplesUrl, roundPlan, shouldRun, batchBody, authInit };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainLab = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
