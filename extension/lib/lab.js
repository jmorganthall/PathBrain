/*
 * PathBrain Field Recorder — lab mode helpers (pure; tested in test/lab.test.js).
 *
 * In lab mode the extension is PathBrain's test machine: every 30 seconds it asks PathBrain
 * whether it is this computer's turn to measure (GET /api/lab/window). When one is, and nobody is
 * using this computer, it loads the lab sites in a window of its own, collects the record
 * each load makes, and posts the round (POST /api/lab/samples). PathBrain switches the
 * settings; this computer does the measuring.
 */
(function (root) {
  "use strict";

  const WINDOW_PATH = "/api/lab/window";
  const SAMPLES_PATH = "/api/lab/samples";
  /** How often to ask (Chrome's floor for an alarm is 30 s). Each ask is also a check-in. */
  const ASK_EVERY_MIN = 0.5;
  /** Run a round only after this long with no keyboard or mouse input here. */
  const IDLE_SECONDS = 300;
  /** Give up waiting for one page after this long. Under 30 s: Chrome stops a service worker
   *  that has had no event for that long, which would end the round with it. */
  const PAGE_TIMEOUT_MS = 25000;
  /** After the load event, wait this long so late paints (LCP) land before the page is left. */
  const SETTLE_MS = 3000;
  const MAX_LOADS = 60;
  const RUN_NOW_PATH = "/api/lab/run-now";
  /** Run now: this long without input means its owner has stepped away. Input after that
   *  means they are back. */
  const AWAY_SECONDS = 60;
  /** In Run now, ask this often instead of waiting for the next alarm. */
  const RUN_NOW_ASK_MS = 5000;

  /** The ask, carrying what PathBrain shows about this computer. No token in the address. */
  function windowUrl(origin, info) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(info || {})) if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
    const text = q.toString();
    return origin + WINDOW_PATH + (text ? "?" + text : "");
  }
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
    return idleState === "idle" || idleState === "locked" || idleState === "run_now";
  }

  /** Is an answer to a posted round final? Only no answer, a server error or a token problem
   *  is worth another try; anything else would be refused again. */
  function roundSettled(status) {
    return status !== 0 && status < 500 && ![401, 403, 404].includes(status);
  }

  /**
   * What the computer's idle state means for Run now. The press itself is input, so it runs
   * straight away; it ends at the first input after its owner has been away.
   */
  function presence(run, idleState) {
    if (!run || !run.on) return "off";
    if (idleState !== "active") return "away";
    return run.away ? "back" : "leaving";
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

  const api = { WINDOW_PATH, SAMPLES_PATH, ASK_EVERY_MIN, IDLE_SECONDS, PAGE_TIMEOUT_MS, SETTLE_MS, MAX_LOADS, RUN_NOW_PATH, AWAY_SECONDS, RUN_NOW_ASK_MS, presence,
    windowUrl, samplesUrl, roundPlan, shouldRun, roundSettled, batchBody, authInit };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainLab = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
