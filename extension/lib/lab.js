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
  /** In Lab mode and in Run now, ask this often. The alarm covers a stopped worker. */
  const RUN_NOW_ASK_MS = 5000;
  /** During a forced round, how often to tell PathBrain how far it is and hear a Stop. */
  const FORCED_ASK_MS = 2000;
  /** Where each page load goes as it finishes, to show; the round still goes whole at its end. */
  const LOAD_PATH = "/api/lab/load";
  const FORCE_STOP_PATH = "/api/lab/force/stop";
  /** A page drawn less often than this (normal is about 17 ms at 60 Hz) isn't timed. */
  const MAX_FRAME_MS = 50;
  /** The lock test: how long to wait for the lock, and when its second pass starts, by which
   *  time Windows has usually turned the display off. */
  const LOCK_WAIT_MS = 120000;
  const LOCK_SECOND_PASS_MS = 150000;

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
   * someone is using it, unless they confirmed Force test now).
   */
  function shouldRun({ labEnabled, idleState, window, lastWindowId }) {
    if (!labEnabled || !window || window.open !== true) return false;
    if (!Number.isInteger(window.window_id) || window.window_id === lastWindowId) return false;
    if (window.forced === true) return true; // Force test now: a person confirmed it in PathBrain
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

  /**
   * Can this page load be trusted? Not if the page was hidden at any point, or someone typed,
   * clicked or scrolled in it, and not if the screen was barely drawing: with the display off,
   * Windows can make the browser draw only every 100 ms, which would round every paint time up
   * to the next step.
   */
  function usable({ record, hidden, touched, frame_ms }) {
    return !hidden && !touched && !record.hidden_before_paint && typeof frame_ms === "number" && frame_ms <= MAX_FRAME_MS;
  }

  /** One line on a test pass: ``got`` holds each page's message, usable or not. */
  function passSummary(asked, got) {
    const good = got.filter(usable);
    const hidden = got.filter((g) => g.hidden || g.record.hidden_before_paint).length;
    const slow = got.length - good.length - hidden;
    const frames = got.map((g) => g.frame_ms).filter((v) => typeof v === "number").sort((a, b) => a - b);
    const out = [`${good.length} of ${asked} pages timed.`];
    if (hidden) out.push(`${hidden} dropped: the page was hidden.`);
    if (slow) out.push(`${slow} dropped: the screen was drawing too slowly.`);
    if (frames.length) out.push(`A frame every ${Math.round(frames[Math.floor(frames.length / 2)])} ms.`);
    const ms = (v) => (v === null ? "none" : `${Math.round(v)} ms`);
    if (good.length) out.push(good.map(({ record: r }) => `${r.host} FCP ${ms(r.fcp_ms)}, LCP ${ms(r.lcp_ms)}`).join("; ") + ".");
    return out.join(" ");
  }

  /**
   * What stops this computer from being a test PC, in words, or null when it is set up. Removing
   * the extension to update it deletes all of this, and nothing else would say so.
   */
  function setupProblem({ upload, lab, allowed }) {
    if (!upload || !upload.server || !upload.token) {
      return "Not connected to PathBrain: no address and token are saved. Add them in Settings.";
    }
    if (!allowed) return "Not connected: this browser isn't allowed to reach PathBrain's address. Save it again in Settings.";
    if (!lab || !lab.enabled) return "Lab mode is off, so this PC isn't testing or checking in. Turn it on in Settings.";
    if (!String(lab.device || "").trim()) return "This PC has no name, so PathBrain can't tell it apart. Add one in Settings.";
    return null;
  }

  /** A one-second timer this late means the computer slept in between. */
  const SLEEP_GAP_MS = 10000;
  const LOCK_TEST_PATH = "/api/lab/lock-test";

  /** Why one load of the lock test has no usable timing, in words, or null when it has. */
  function whyMissing({ got, slept }) {
    if (slept) return "the computer slept during it";
    if (!got) return "the page never arrived";
    if (got.hidden || got.record.hidden_before_paint) return "the browser treated the page as hidden";
    if (typeof got.frame_ms !== "number") return "the page wasn't being drawn";
    if (got.frame_ms > MAX_FRAME_MS) return `drawn only every ${Math.round(got.frame_ms)} ms`;
    if (got.record.fcp_ms === null || got.record.lcp_ms === null) return "no paint recorded";
    return null;
  }

  /** One line of the lock test: how many of one way's loads were timed, and why the others weren't. */
  function waySummary(name, loads) {
    const missing = loads.map((l) => [l.site, whyMissing(l)]).filter(([, why]) => why);
    const good = loads.filter((l) => !whyMissing(l));
    const out = [`${name}: ${good.length} of ${loads.length} pages timed.`];
    if (missing.length) out.push("Missing: " + missing.map(([site, why]) => `${site} (${why})`).join(", ") + ".");
    if (good.length) out.push(good.map(({ site, got: { record: r } }) => `${site} FCP ${Math.round(r.fcp_ms)} ms, LCP ${Math.round(r.lcp_ms)} ms`).join("; ") + ".");
    return out.join(" ");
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

  const api = { WINDOW_PATH, SAMPLES_PATH, ASK_EVERY_MIN, IDLE_SECONDS, PAGE_TIMEOUT_MS, SETTLE_MS, MAX_LOADS, RUN_NOW_PATH, AWAY_SECONDS, RUN_NOW_ASK_MS, FORCED_ASK_MS, FORCE_STOP_PATH, LOAD_PATH,
    MAX_FRAME_MS, SLEEP_GAP_MS, LOCK_TEST_PATH, whyMissing, waySummary, LOCK_WAIT_MS, LOCK_SECOND_PASS_MS, presence, usable, passSummary, setupProblem,
    windowUrl, samplesUrl, roundPlan, shouldRun, roundSettled, batchBody, authInit };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainLab = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
