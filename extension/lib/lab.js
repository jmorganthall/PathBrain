/*
 * PathBrain Field Recorder — lab mode helpers (pure; tested in test/lab.test.js).
 *
 * In lab mode the extension is PathBrain's test machine: every 30 seconds it asks PathBrain
 * whether it is this computer's turn to measure (GET /api/lab/window). When one is, and nobody is
 * using this computer, it loads the lab sites in a background tab, collects the record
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
  /** The whole processor this busy during a load (its own work included) skews the timing. */
  const BUSY_CPU_PCT = 60;
  /** A one-second timer this late means the computer slept in between. */
  const SLEEP_GAP_MS = 10000;
  /** The lock test: how long to wait for the lock, and when its second pass starts, by which
   *  time Windows has usually turned the display off. */
  const LOCK_WAIT_MS = 60000;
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

  /** How these loads were measured: in a background tab kept drawing (lib/testtab.js). PathBrain
   *  never pairs them with loads measured another way (before 0.8.0, in a window of their own). */
  const WAY = "tab";

  /** Why a load isn't a fair measurement, in the words the tests show. PathBrain keeps the
   *  codes with the load and leaves it out of the results. Being slow is never a flag. */
  const FLAGS = {
    asleep: "the computer went to sleep during it",
    offline: "the network dropped",
    no_page: "the site's page never arrived (an error page, or sent to another site)",
    site_error: "the site answered with an error",
    blocked: "a bot check or block page",
    sign_in: "a sign-in or consent page",
    timeout: "didn't finish within 25 s",
    hidden: "the page was hidden",
    touched: "someone typed, clicked or scrolled in the page",
    slow_drawing: "the screen was drawing too slowly",
    no_first_paint: "no first paint recorded",
    no_largest_paint: "no largest paint recorded",
    busy_pc: "the PC was busy with other work",
  };

  /**
   * One asked-for page load as PathBrain gets it: the record plus its flags. ``sent`` holds the
   * messages the tab sent (a site can pass through a page before its real one, so the last
   * counts), ``page`` what the loaded page said about itself, null when it never answered.
   * With the display off, Windows can make the browser draw only every 100 ms, which would
   * round every paint up to the next step: that is ``slow_drawing``.
   */
  function outcome({ site, at, loaded, page, sent, offline, cpu, slept = false }) {
    const flags = [];
    if (slept) flags.push("asleep");
    if (offline) flags.push("offline");
    const last = page && sent.length ? sent[sent.length - 1] : null;
    if (!last) {
      flags.push("no_page");
      return { passed: false, frame_ms: null, record: { v: 2, host: site, recorded_at: new Date(at).toISOString(), way: WAY, flags } };
    }
    const { record } = last;
    const hidden = last.hidden || record.hidden_before_paint;
    if (page.blocked) flags.push("blocked");
    if (page.status >= 400) flags.push("site_error");
    if (page.sign_in) flags.push("sign_in");
    if (!loaded) flags.push("timeout");
    if (hidden) flags.push("hidden");
    else if (page.frame_ms > MAX_FRAME_MS) flags.push("slow_drawing");
    if (last.touched) flags.push("touched");
    if (record.fcp_ms === null) flags.push("no_first_paint");
    else if (record.lcp_ms === null) flags.push("no_largest_paint");
    if (cpu >= BUSY_CPU_PCT) flags.push("busy_pc");
    return { passed: sent.length > 1, frame_ms: page.frame_ms, record: Object.assign({}, record, { way: WAY, flags }) };
  }

  const counts = (load) => !load.record.flags.length;

  /** What a browser that isn't drawing its pages causes, as when the computer is locked. */
  const NOT_DRAWN = ["hidden", "slow_drawing", "no_first_paint"];

  /** Did the browser draw at all? True once any load was drawn, false when none that arrived was,
   *  null when nothing arrived to tell by. */
  function drew(got) {
    const arrived = got.filter((g) => !g.record.flags.includes("no_page"));
    return arrived.length ? arrived.some((g) => !g.record.flags.some((f) => NOT_DRAWN.includes(f))) : null;
  }

  /** What a round left out and why; empty when every load counted. */
  function leftOut(got) {
    const bad = got.filter((g) => !counts(g));
    if (!bad.length) return "";
    return `${bad.length} not counted: ` + bad.map(({ record: r }) => `${r.host} (${r.flags.map((f) => FLAGS[f]).join("; ")})`).join(", ") + ".";
  }

  /** The result of a test, in words. Each page is loaded once, so nothing here is an average. */
  function passSummary(got) {
    const good = got.filter(counts);
    const via = Array.from(new Set(got.filter((g) => g.passed).map((g) => g.record.host)));
    const frames = got.map((g) => g.frame_ms).filter((v) => typeof v === "number").sort((a, b) => a - b);
    const out = [`${good.length} of ${got.length} pages timed, one load each.`];
    if (leftOut(got)) out.push(leftOut(got));
    if (via.length) out.push(`${via.join(", ")} loaded another page first; only the final one is timed.`);
    if (frames.length) out.push(`A frame every ${Math.round(frames[Math.floor(frames.length / 2)])} ms.`);
    if (good.length) out.push(good.map(({ record: r }) => `${r.host} FCP ${Math.round(r.fcp_ms)} ms, LCP ${Math.round(r.lcp_ms)} ms`).join("; ") + ".");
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
    MAX_FRAME_MS, SLEEP_GAP_MS, LOCK_WAIT_MS, LOCK_SECOND_PASS_MS, presence, FLAGS, outcome, counts, drew, leftOut, passSummary, setupProblem,
    windowUrl, samplesUrl, roundPlan, shouldRun, roundSettled, batchBody, authInit };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainLab = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
