/*
 * PathBrain Field Recorder — service worker. The single writer of the record store, and
 * the keeper of the content-script registration: the recorder runs only on allow-listed
 * hosts the user has granted.
 */
importScripts("lib/record.js", "lib/upload.js", "lib/lab.js", "lib/machine.js", "lib/testtab.js", "lib/connect.js");
// A virus scanner may take this one away, because it writes program files. Everything else goes on without it.
try { importScripts("lib/update.js"); } catch (_e) { /* no updates by itself on this computer */ }
const R = globalThis.PathBrainRecord;
const U = globalThis.PathBrainUpload;
const L = globalThis.PathBrainLab;
const M = globalThis.PathBrainMachine;
const T = globalThis.PathBrainTestTab;
const V = globalThis.PathBrainUpdate || null;
const C = globalThis.PathBrainConnect;
const SCRIPT_ID = "pathbrain-recorder";

async function granted(sites) {
  const out = [];
  for (const site of sites) {
    // eslint-disable-next-line no-await-in-loop
    if (await chrome.permissions.contains({ origins: R.matchPatterns([site]) })) out.push(site);
  }
  return out;
}

// One at a time: installing writes the site list, which asks for a second sync while the
// first is still registering, and Chrome refuses the same script id twice.
let syncing = Promise.resolve();
function syncRegistration() {
  syncing = syncing.then(registerRecorder).catch(() => {});
  return syncing;
}

async function registerRecorder() {
  const { sites } = await chrome.storage.local.get({ sites: [] });
  const live = await granted(sites || []);
  try {
    await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] });
  } catch (_e) { /* not registered yet */ }
  if (!live.length) return;
  await chrome.scripting.registerContentScripts([{
    id: SCRIPT_ID,
    matches: R.matchPatterns(live),
    js: ["lib/record.js", "lib/fill.js", "content.js"],
    runAt: "document_start",
    allFrames: false,
    persistAcrossSessions: true,
  }]);
}

// One storage write at a time, so records from two tabs closing together, or a record landing
// while an upload trims the outbox, are never lost.
let queue = Promise.resolve();
function serial(fn) {
  const run = queue.then(fn);
  queue = run.catch(() => {});
  return run;
}

function store(record) {
  return serial(async () => {
    const { sites, records, outbox } = await chrome.storage.local.get({ sites: [], records: [], outbox: [] });
    if (!R.isValidRecord(record, sites)) return;
    await chrome.storage.local.set({
      records: R.appendCapped(records, R.slim(record), R.MAX_RECORDS),
      outbox: U.enqueue(outbox, outbox.length < U.MAX_FULL ? record : R.slim(record), U.MAX_OUTBOX),
    });
  }).catch(() => {});
}

// ── Upload to PathBrain (S34) ─────────────────────────────────────────────────────────────
// From here only, never from a page: a page hands its record over and is done. A batch
// leaves the outbox only on a 200; anything else keeps it for the next alarm. The token is
// read from storage per try and never written anywhere else.
const ALARM = "pathbrain-upload";
let uploading = false;

async function setStatus(fields) {
  const { upload_status } = await chrome.storage.local.get({ upload_status: {} });
  await chrome.storage.local.set({ upload_status: Object.assign({}, upload_status, fields) });
}

async function postBatch(upload, batch) {
  const origin = U.normalizeServer(upload.server);
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), U.UPLOAD_TIMEOUT_MS);
  try {
    const res = await fetch(U.ingestUrl(origin), Object.assign(U.requestInit(upload.token, batch), { signal: ctl.signal }));
    return res.status;
  } catch (_e) {
    return 0;
  } finally {
    clearTimeout(timer);
  }
}

async function uploadNow() {
  if (uploading) return;
  uploading = true;
  try {
    const { upload, outbox } = await chrome.storage.local.get({ upload: null, outbox: [] });
    if (!U.configured(upload) || !outbox.length) return;
    const origin = U.normalizeServer(upload.server);
    if (!(await chrome.permissions.contains({ origins: [U.originPattern(origin)] }))) {
      await setStatus({ at: new Date().toISOString(), ok: false, message: "Access to the PathBrain address isn't allowed; save it again on this page." });
      return;
    }
    let pending = outbox.length;
    while (pending > 0) {
      // eslint-disable-next-line no-await-in-loop
      const { outbox: box } = await chrome.storage.local.get({ outbox: [] });
      const batch = U.takeBatch(box, U.BATCH_SIZE);
      if (!batch.length) break;
      // eslint-disable-next-line no-await-in-loop
      const status = await postBatch(upload, batch);
      const verdict = U.classify(status);
      if (!verdict.ok) {
        // eslint-disable-next-line no-await-in-loop
        await setStatus({ at: new Date().toISOString(), ok: false, http: status, message: verdict.message });
        return;
      }
      // Through the store queue, so a record arriving meanwhile is never lost.
      // eslint-disable-next-line no-await-in-loop
      await serial(async () => {
        const { outbox: now } = await chrome.storage.local.get({ outbox: [] });
        await chrome.storage.local.set({ outbox: U.afterAccepted(now, batch.length) });
      });
      pending -= batch.length;
      // eslint-disable-next-line no-await-in-loop
      const { upload_status } = await chrome.storage.local.get({ upload_status: {} });
      // eslint-disable-next-line no-await-in-loop
      await setStatus({ at: new Date().toISOString(), ok: true, http: 200, message: verdict.message,
        sent_total: (upload_status.sent_total || 0) + batch.length });
    }
  } finally {
    uploading = false;
  }
}

async function ensureAlarm() {
  const have = await chrome.alarms.get(ALARM);
  if (!have) chrome.alarms.create(ALARM, { periodInMinutes: U.UPLOAD_EVERY_MIN, delayInMinutes: 1 });
}

// ── Lab mode: this computer is PathBrain's test machine (lib/lab.js) ─────────────────
// Records from the lab's own tab go into the round, never into the field outbox.

const LAB_ALARM = "pathbrain-lab";
/** The round's own tabs: id -> ``{got, end, stuck}``, the messages its page sent and what stops waiting for it. */
const labTabs = new Map();
let labBusy = false;
let labLeftOut = ""; // what the last round had to leave out, in words
let offlineAt = 0; // when the network last dropped
self.addEventListener("offline", () => { offlineAt = Date.now(); });

/** Processor time so far over all cores, in ticks: [busy, all]. */
async function cpuTicks() {
  const { processors } = await chrome.system.cpu.getInfo();
  return processors.reduce(([b, t], { usage: u }) => [b + u.total - u.idle, t + u.total], [0, 0]);
}
let labStop = null; // why a round must end now, in words: it closes its tab and is dropped
let labForced = false; // this round is a Force test now

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** PathBrain's numbers for loading pages, or the built-in ones until it has sent some. */
async function settings() {
  const { lab_settings } = await chrome.storage.local.get({ lab_settings: null });
  return L.settings(lab_settings);
}

/** Keep the computer from sleeping; the display may still turn off. Counted, so a round inside the
 *  lock test doesn't let go for both. */
let awake = 0;
function keepAwake(on) {
  awake += on ? 1 : -1;
  if (awake) chrome.power.requestKeepAwake("system");
  else chrome.power.releaseKeepAwake();
}

async function setLabStatus(message) {
  await chrome.storage.local.set({ lab_status: { at: new Date().toISOString(), message } });
}

/** Navigate the lab tab; resolves true when it finishes loading, false after ``timeoutMs``. */
function navigate(tabId, url, timeoutMs) {
  return new Promise((resolve) => {
    let timer = null;
    function done(ok) {
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(onUpdated);
      resolve(ok);
    }
    function onUpdated(id, info) {
      if (id === tabId && info.status === "complete") done(true);
    }
    timer = setTimeout(() => done(false), timeoutMs);
    const tab = labTabs.get(tabId);
    if (tab) tab.end = () => done(false);
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.update(tabId, { url }).catch(() => done(false));
  });
}

/** ``promise``, but ``otherwise`` if it takes longer than ``ms``. A frozen page never answers. */
function within(promise, ms, otherwise) {
  let timer = null;
  return Promise.race([promise, new Promise((resolve) => { timer = setTimeout(() => resolve(otherwise), ms); })])
    .finally(() => clearTimeout(timer));
}
const STUCK = Symbol("no answer");

/** Open a round's test tabs, ``count`` of them, in place of any it had. Resolves to their ids. */
async function openLabTabs(S, inspect, count) {
  await closeLabTabs();
  await chrome.storage.local.set({ lab_tab_left: true });
  const opened = [];
  const note = (tab) => { opened.push(tab); return chrome.storage.session.set({ lab_tab_open: opened }); };
  for (let n = 0; n < count; n++) {
    const id = await within(T.open(chrome, note, { inspect, view: { width: S.view_width, height: S.view_height } }), S.open_tab_ms, STUCK);
    if (id === STUCK) throw new Error("The test tab didn't open in time.");
    labTabs.set(id, { got: [], end: null });
  }
  await sleep(500);
  return opened;
}

/** Give a loaded page time for late paints: until nothing on it has changed for ``quiet_ms``, and
 *  never longer than ``settle_ms``. 0, or a page that can't say, means all of ``settle_ms``. */
async function settleDown(tabId, S, loaded) {
  const until = Date.now() + S.settle_ms;
  if (loaded && S.quiet_ms) {
    const ask = chrome.tabs.sendMessage(tabId, { type: "pb-quiet", quiet_ms: S.quiet_ms, most_ms: S.settle_ms }).catch(() => null);
    if (await within(ask, S.settle_ms, null)) return;
  }
  await sleep(Math.max(0, until - Date.now()));
}

const RECORD_WAIT_MS = 300;

/** The page's record is sent as it is left: go on once it is in. */
async function recordIn(tab) {
  const until = Date.now() + RECORD_WAIT_MS;
  while (Date.now() < until && !tab.got.some((m) => typeof m.frame_ms === "number")) await sleep(10);
}

/** Load one url in one test tab and leave it again; resolves to its ``L.outcome``. */
async function loadOne(tabId, url, S, { way, sleptAt }) {
  const tab = labTabs.get(tabId);
  if (!tab) throw new Error(labStop || "The test tab is gone.");
  tab.got = [];
  const at = Date.now();
  if (!navigator.onLine) offlineAt = at;
  const before = await within(cpuTicks(), S.answer_ms, null);
  const loaded = await navigate(tabId, url, S.page_timeout_ms);
  await settleDown(tabId, S, loaded);
  const after = await within(cpuTicks(), S.answer_ms, null);
  let page = null;
  try { page = await within(chrome.tabs.sendMessage(tabId, { type: "pb-frames" }), S.answer_ms, STUCK); } catch (_e) { /* an error page, or off the list */ }
  tab.stuck = page === STUCK;
  if (tab.stuck) page = null;
  if (labStop) throw new Error(labStop);
  await navigate(tabId, "about:blank", S.leave_page_ms); // leaving the page sends its record
  await recordIn(tab);
  return L.outcome({ site: new URL(url).hostname, at, loaded, stuck: tab.stuck, page: page || null, sent: tab.got, way,
    slept: sleptAt() >= at, offline: offlineAt >= at || !navigator.onLine,
    cpu: before && after ? (100 * (after[0] - before[0])) / Math.max(1, after[1] - before[1]) : null }, S);
}

/** Load every url in turn; resolves to one ``L.outcome`` per url, bad loads included. ``inspect``
 *  false, for the lock test, leaves out the developer tools that keep the tab drawn. ``stillOpen``,
 *  asked between two pages, ends the round there when false; what it has measured is kept.
 *  ``readyAt``: the tab is opened now, blank, and the first page waits for this time (the firewall
 *  was only just changed). ``stagger`` is an experiment: ``{each, ms}`` loads ``each`` pages beside
 *  one another, every one in a tab of its own and started ``ms`` after the one before. */
async function runRound(urls, { onPage = () => {}, onLoads = null, stillOpen = null, inspect = true, readyAt = 0, stagger = null } = {}) {
  const S = await settings();
  const out = [];
  const together = stagger ? stagger.each : 1;
  let slept = 0; // when the computer was last found to have slept
  let beat = Date.now();
  const pulse = setInterval(() => { if (Date.now() - beat > S.sleep_gap_ms) slept = Date.now(); beat = Date.now(); }, 1000);
  const how = { way: stagger ? L.STAGGERED : L.WAY, sleptAt: () => (Date.now() - beat > S.sleep_gap_ms ? Date.now() : slept) };
  keepAwake(true);
  try {
    let tabs = await openLabTabs(S, inspect, together);
    while (Date.now() < readyAt && !labStop) await sleep(Math.min(250, Math.max(1, readyAt - Date.now())));
    for (let i = 0; i < urls.length; i += together) {
      if (labStop) throw new Error(labStop);
      if (i && stillOpen && !(await stillOpen(i + 1))) break;
      if (tabs.some((id) => labTabs.get(id) && labTabs.get(id).stuck)) {
        // The next page can't load in a frozen tab. If a new one won't open either, keep what there is.
        try { tabs = await openLabTabs(S, inspect, together); } catch (_e) { break; }
        if (labStop) throw new Error(labStop);
      }
      onPage(i + 1);
      const got = await Promise.all(urls.slice(i, i + together).map(async (url, n) => {
        if (n) await sleep(n * stagger.ms);
        return loadOne(tabs[n], url, S, how);
      }));
      out.push(...got);
      // Between two pages, with a blank one open, and finished before the next page starts.
      if (onLoads) await within(onLoads(got), S.answer_ms, null);
    }
    return out;
  } finally {
    clearInterval(pulse);
    keepAwake(false);
    await closeLabTabs();
  }
}

/** Close the test tabs, including any left open by a worker Chrome stopped mid-round. Kept in
 *  session storage: after a browser restart the same id could be somebody else's tab. */
async function closeLabTabs() {
  labTabs.clear(); // closing them ourselves is not somebody closing them
  const { lab_tab_open } = await chrome.storage.session.get({ lab_tab_open: null });
  if (lab_tab_open === null) { await closeRestoredTab(); return; }
  for (const id of [].concat(lab_tab_open)) await T.close(chrome, id);
  await chrome.storage.session.set({ lab_tab_open: null });
  await chrome.storage.local.set({ lab_tab_left: false });
}

/** ``lab_tab_left``, unlike the id, outlives the browser: a round began and never closed its tab. */
async function closeRestoredTab() {
  const { lab_tab_left, lab_sites, sites } = await chrome.storage.local.get({ lab_tab_left: false, lab_sites: null, sites: [] });
  if (!lab_tab_left || labTabs.size) return;
  if (await T.sweep(chrome, (host) => R.isAllowed(host, (lab_sites || []).concat(sites)))) await chrome.storage.local.set({ lab_tab_left: false });
}

async function askForWindow(origin, token, info) {
  const about = { version: chrome.runtime.getManifest().version, can_force: true, can_report: true, can_lock_test: true, can_wait: true, clock: new Date().toISOString() };
  return fetch(L.windowUrl(origin, Object.assign(about, info)),
    Object.assign(L.authInit(token, "GET"), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
}

/** Post the round waiting in storage. It stays there until PathBrain gives a final answer. */
async function sendRound(origin, token) {
  const { lab_pending } = await chrome.storage.local.get({ lab_pending: null });
  if (!lab_pending) return;
  let status = 0;
  try {
    status = (await fetch(L.samplesUrl(origin), Object.assign(L.authInit(token, "POST", lab_pending),
      { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }))).status;
  } catch (_e) { /* no answer */ }
  const n = lab_pending.records.filter((r) => !(r.flags || []).length).length;
  if (L.roundSettled(status)) await chrome.storage.local.set({ lab_pending: null });
  if (status === 200) await patchRun((run) => ({ rounds: run.rounds + 1, pages: run.pages + n }));
  await setLabStatus(status === 200
    ? `Measured ${n} page load(s) for test window ${lab_pending.window_id}.` + (labLeftOut && ` ${labLeftOut}`)
    : L.roundSettled(status)
      ? `PathBrain refused the round for window ${lab_pending.window_id} (${status}).`
      : `Couldn't send ${n} page load(s) for window ${lab_pending.window_id}; will try again.`);
}

// ── Force test now: PathBrain asked for one round while this computer is in use ─────────

function setForced(fields) {
  return serial(async () => {
    const { lab_forced } = await chrome.storage.local.get({ lab_forced: { on: false, page: 0, pages: 0 } });
    const next = Object.assign({}, lab_forced, fields);
    await chrome.storage.local.set({ lab_forced: next });
    await chrome.action.setBadgeText({ text: next.on ? "TEST" : "" });
  });
}

/** End the round under way at once and drop it. ``why`` is what the options page and popup say. */
async function stopRound(why) {
  if (labStop) return;
  labStop = why;
  for (const tab of labTabs.values()) if (tab.end) tab.end();
  await closeLabTabs();
}

/** Stop the forced round here. ``tell``: PathBrain doesn't know yet. */
async function stopForced(tell, why = "Stopped.") {
  if (!labForced || labStop) return;
  await stopRound(why);
  if (tell) await postLab(L.FORCE_STOP_PATH);
}

/** One forced round. Every 2 seconds it says how far it is and hears whether it was stopped. */
async function forcedRound(origin, token, info, window, urls, how) {
  let page = 0;
  const say = async () => {
    try {
      const res = await askForWindow(origin, token, Object.assign({ measuring: window.window_id, page, pages: urls.length }, info));
      const now = res.ok ? await res.json() : null;
      if (now && labForced && !(now.open && now.window_id === window.window_id)) await stopForced(false);
    } catch (_e) { /* no answer: carry on, the round ends by itself */ }
  };
  const S = await settings();
  labForced = true;
  await setForced({ on: true, page: 0, pages: urls.length });
  const timer = setInterval(say, S.forced_ask_ms);
  try {
    return await runRound(urls, Object.assign({ onPage: (n) => { page = n; setForced({ page: n }); } }, how));
  } finally {
    clearInterval(timer);
    labForced = false;
    await setForced({ on: false });
  }
}

// Somebody closed the test tab or its group, or pressed Cancel on the browser's debugging bar:
// that is a Stop too. (Our own close clears ``labTabs`` first.)
function lostTab(tabId, why) {
  if (!labTabs.has(tabId)) return;
  if (labForced) stopForced(true, why);
  else stopRound(why);
}
chrome.tabs.onRemoved.addListener((id) => lostTab(id, "Stopped: the test tab was closed."));
T.keepDrawing(chrome);
chrome.debugger.onDetach.addListener(({ tabId }, reason) => {
  if (reason === "canceled_by_user") lostTab(tabId, "Stopped: Cancel was pressed on the browser's debugging bar.");
  else if (reason !== "target_closed") lostTab(tabId, "Stopped: the browser's inspect tools were taken away from the test tab.");
});

// ── Run now: measure while its owner is away (popup.html) ───────────────────────────────

const NOT_RUNNING = { on: false, away: false, rounds: 0, pages: 0, message: "" };

/** Change a Run now in progress; does nothing once it has ended. The icon shows the rounds. */
function patchRun(fields) {
  return serial(async () => {
    const { lab_run } = await chrome.storage.local.get({ lab_run: NOT_RUNNING });
    if (!lab_run.on) return;
    const next = Object.assign({}, lab_run, typeof fields === "function" ? fields(lab_run) : fields);
    await chrome.storage.local.set({ lab_run: next });
    await chrome.action.setBadgeText({ text: next.on ? String(next.rounds) : "" });
  });
}

/** Tell PathBrain something, with no body. It ends a round it hears nothing from by itself. */
async function postLab(path) {
  const { upload } = await chrome.storage.local.get({ upload: null });
  if (!U.configured(upload)) return;
  try {
    await fetch(U.normalizeServer(upload.server) + path,
      Object.assign(L.authInit(upload.token, "POST"), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
  } catch (_e) { /* unreachable */ }
}

async function postRunNow(path) {
  const { upload } = await chrome.storage.local.get({ upload: null });
  if (!U.configured(upload)) return { state: "refused", message: "Connect this browser to PathBrain first." };
  try {
    const res = await fetch(U.normalizeServer(upload.server) + L.RUN_NOW_PATH + path,
      Object.assign(L.authInit(upload.token, "POST"), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
    if (res.status === 200) return await res.json();
    return { state: "refused", message: [401, 403, 404].includes(res.status) ? "This browser isn't connected any more. Connect it again."
      : `PathBrain answered ${res.status}.` };
  } catch (_e) {
    return { state: "refused", message: "Couldn't reach PathBrain." };
  }
}

async function startRunNow() {
  const { lab_run } = await chrome.storage.local.get({ lab_run: NOT_RUNNING });
  if (lab_run.on) return;
  const answer = await postRunNow("");
  const on = answer.state !== "refused";
  await serial(async () => {
    await chrome.storage.local.set({ lab_run: Object.assign({}, NOT_RUNNING, { on, message: answer.message }) });
    await chrome.action.setBadgeText({ text: on ? "0" : "" });
  });
  if (on) await labTick();
}

/** ``tell``: PathBrain doesn't know yet. ``why`` is what the popup says. */
async function endRunNow(why, tell) {
  const { lab_run } = await chrome.storage.local.get({ lab_run: NOT_RUNNING });
  if (!lab_run.on) return;
  if (labBusy) await stopRound(why);
  await patchRun({ on: false, message: why });
  if (!tell) return;
  const answer = await postRunNow("/stop");
  // Unreachable: PathBrain ends the session itself once this computer stops asking.
  await serial(async () => {
    const { lab_run: now } = await chrome.storage.local.get({ lab_run: NOT_RUNNING });
    if (!now.on) await chrome.storage.local.set({ lab_run: Object.assign({}, now, { message: `${why} ${answer.state === "ended" ? answer.message : ""}`.trim() }) });
  });
}

/** Note that its owner left, or end Run now because they are back. True while it is on. */
async function checkPresence(idleState) {
  const { lab_run } = await chrome.storage.local.get({ lab_run: NOT_RUNNING });
  const where = L.presence(lab_run, idleState);
  if (where === "away" && !lab_run.away) await patchRun({ away: true });
  if (where === "back") await endRunNow("You came back, so it stopped.", true);
  return where === "away" || where === "leaving";
}

/** Load the sites PathBrain tests (until it has said which, the first five listed) once. */
async function testPass(inspect = true) {
  const { sites, lab_sites } = await chrome.storage.local.get({ sites: [], lab_sites: null });
  const urls = L.roundPlan(lab_sites || (await granted(sites)).slice(0, 5), 1);
  return runRound(urls, { inspect });
}

/** The options page's "Test it now": load the listed sites once and show the timings here. */
async function labCheck() {
  if (labBusy) { await setLabStatus("A round is already running."); return; }
  labBusy = true;
  labStop = null;
  try {
    await setLabStatus("Testing…");
    await setLabStatus(`Test: ${L.passSummary(await testPass())}`);
  } catch (e) {
    await setLabStatus(`The test failed part-way. ${e.message}`);
  } finally {
    labBusy = false;
  }
}

/** After loads made with the computer locked all along: remember if this browser drew them. */
async function noteLocked(got) {
  const drew = L.drew(got);
  if (drew !== null) await chrome.storage.local.set({ lab_locked: { version: chrome.runtime.getManifest().version, drew } });
  return drew;
}

/** Wait until the computer is locked (or not), up to ``ms``. Asking keeps this worker alive. */
async function waitForLock(locked, ms) {
  const until = Date.now() + ms;
  const { away_seconds } = await settings();
  for (;;) {
    // eslint-disable-next-line no-await-in-loop
    if (((await chrome.idle.queryState(away_seconds)) === "locked") === locked) return true;
    if (Date.now() >= until) return false;
    // eslint-disable-next-line no-await-in-loop
    await sleep(Math.min(2000, Math.max(1, until - Date.now())));
  }
}

/** Show the lock test's findings here, and on PathBrain's Devices page when it is set up. */
async function sayLockTest(lines, done) {
  const at = new Date().toISOString();
  await chrome.storage.local.set({ lab_lock_test: { at, lines } });
  const { upload, lab } = await chrome.storage.local.get({ upload: null, lab: null });
  if (!U.configured(upload)) return;
  const { device } = L.batchBody(0, lab && lab.device, []);
  try {
    await fetch(U.normalizeServer(upload.server) + L.LOCK_TEST_PATH, Object.assign(
      L.authInit(upload.token, "POST", { device, at, lines, done }), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
  } catch (_e) { /* it stays on the options page */ }
}

/** "Test while locked": can this computer time pages with its screen locked, and still once the
 *  display has turned off? Two ways: as tests run, and in an ordinary background tab, to show what the
 *  developer tools add. Nothing it loads counts as a measurement. */
async function lockTest() {
  if (labBusy) { await sayLockTest(["A round is running. Try again when it is done."], true); return; }
  labBusy = true;
  labStop = null;
  const lines = [];
  keepAwake(true); // so a sleeping computer isn't mistaken for a browser that stops drawing
  try {
    const S = await settings();
    await sayLockTest(["Lock this computer now (Windows key + L) and leave it for 6 minutes."], false);
    if (!(await waitForLock(true, S.lock_wait_ms))) {
      await sayLockTest([`This computer wasn't locked within ${Math.round(S.lock_wait_ms / 60000)} minutes, so nothing was tested.`], true);
      return;
    }
    const lockedAt = Date.now();
    for (const [when, after] of [["Just locked", 0], ["Locked for a while", S.lock_second_pass_ms]]) {
      let stillLocked = !(await waitForLock(false, lockedAt + after - Date.now()));
      for (const [way, inspect] of [["as tests run", true], ["plain background tab, for comparison", false]]) {
        if (!stillLocked) break;
        let got = null;
        let line = "";
        try {
          got = await testPass(inspect);
          line = L.passSummary(got);
        } catch (e) {
          if (labStop) throw e;
          line = `failed. ${e.message}`; // one way failing says something about that way only
        }
        stillLocked = (await chrome.idle.queryState(S.away_seconds)) === "locked";
        if (!stillLocked) break;
        const drew = inspect && got ? await noteLocked(got) : null;
        lines.push(`${when}, ${way}: ${line}` + (drew === null ? "" : drew ? " This browser can measure while the computer is locked."
          : " This browser can't measure while the computer is locked, so leave it unlocked for tests."));
        await sayLockTest(lines, false);
      }
      if (!stillLocked) { lines.push(`${when}: unlocked before this part finished, so the rest wasn't tested.`); break; }
    }
    await sayLockTest(lines, true);
  } catch (e) {
    await sayLockTest(lines.concat([`The test failed part-way. ${e.message}`]), true);
  } finally {
    keepAwake(false);
    labBusy = false;
  }
}

/** Show PathBrain the page loads just finished. Not kept: the whole round follows at its end. */
async function tellLoads(origin, token, windowId, device, loads) {
  const good = loads.filter(L.counts).map((g) => g.record);
  if (!good.length) return;
  try {
    await fetch(origin + L.LOAD_PATH, Object.assign(L.authInit(token, "POST", L.batchBody(windowId, device, good)),
      { signal: AbortSignal.timeout(3000) }));
  } catch (_e) { /* only the live view misses them */ }
}

/** Say how far the round is, and hear whether it is still our turn: PathBrain goes on without a PC
 *  it hears nothing from, and what is measured after that counts for nothing. No answer is no
 *  reason to stop. */
async function turnIsOpen(origin, token, info, windowId, page, pages) {
  try {
    const res = await within(askForWindow(origin, token, Object.assign({ measuring: windowId, page, pages }, info)), 3000, null);
    const now = res && res.ok ? await res.json() : null;
    return !now || (now.open && now.window_id === windowId);
  } catch (_e) { return true; }
}

/** This computer's specs and its connection to PathBrain, so the best PC gets picked. */
async function sendReport(origin, token, device) {
  labBusy = true;
  try {
    const ask = (path) => fetch(origin + path, Object.assign(L.authInit(token, "GET"), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
    const report = await M.report({ system: chrome.system, ask, now: () => performance.now(), pause: sleep,
      device: L.batchBody(0, device, []).device, version: chrome.runtime.getManifest().version });
    await fetch(origin + M.MACHINE_PATH, Object.assign(L.authInit(token, "POST", report), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
  } catch (_e) { /* PathBrain asks again */ } finally {
    labBusy = false;
  }
}

// ── Updating itself (lib/update.js) ─────────────────────────────────────────────────────

function setUpdateStatus(version, message, state) {
  return chrome.storage.local.set({ update_status: { at: new Date().toISOString(), version, message, state } });
}

/**
 * Install the version PathBrain ships and reload. Never while this computer measures or still has
 * a round or records to send. ``asked``: its owner pressed the button, so an open settings page or an
 * earlier failure doesn't hold it back. True when it is about to reload.
 */
async function updateSelf(origin, token, offered, asked) {
  const { lab_pending, lab_run, update_status: last } = await chrome.storage.local.get({ lab_pending: null, lab_run: NOT_RUNNING, update_status: null });
  if (labBusy || uploading || lab_pending || lab_run.on) {
    if (asked) await setUpdateStatus(offered, "This computer is testing. Try again when it is done.", "failed");
    return false;
  }
  if (!V) {
    if (asked) await setUpdateStatus(offered, "This copy can't update itself: its updater file is missing.", "failed");
    return false;
  }
  const access = await V.access();
  if (access !== "on") {
    if (!last || last.version !== offered || last.state !== "waiting") {
      await setUpdateStatus(offered, access === "ask" ? "The browser wants you to allow it again."
        : "Turn on automatic updates to install it.", "waiting");
    }
    return false;
  }
  if (!asked) {
    if (last && last.version === offered && last.state === "failed" && Date.now() - Date.parse(last.at) < V.RETRY_MS) return false;
    // Reloading would close a settings page someone is typing in.
    if ((await self.clients.matchAll({ type: "window", includeUncontrolled: true })).length) return false;
  }
  labBusy = true; // no round may start on half an update
  let version = offered;
  try {
    const res = await fetch(origin + V.FILES_PATH, Object.assign(L.authInit(token, "GET"), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
    if (res.status === 409) throw new Error("PathBrain is running a test or about to. Try again when it is done.");
    if (!res.ok) throw new Error(`PathBrain answered ${res.status}.`);
    const pkg = await res.json();
    version = pkg.version;
    const mine = chrome.runtime.getManifest();
    if (asked && pkg.version === mine.version) { await setUpdateStatus(version, `Version ${version} is the newest.`, "ok"); return false; }
    const problem = V.problem(pkg, mine);
    if (problem) throw new Error(problem);
    await V.genuine(pkg, (url) => fetch(url, { credentials: "omit", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
    await V.install(await V.folder(), pkg);
    await setUpdateStatus(version, "Installed; reloading.", "installed");
    chrome.runtime.reload();
    return true;
  } catch (e) {
    await setUpdateStatus(version, `Not updated: ${e.message}`, "failed");
    return false;
  } finally {
    labBusy = false;
  }
}

async function updateNow() {
  const { upload } = await chrome.storage.local.get({ upload: null });
  if (!U.configured(upload)) { await setUpdateStatus(null, "Connect this browser to PathBrain first.", "failed"); return; }
  await updateSelf(U.normalizeServer(upload.server), upload.token, null, true);
}

/** After a reload: say how the update went, and bring back the settings page a setup step closed. */
async function afterReload() {
  const { update_status: last, update_setup } = await chrome.storage.local.get({ update_status: null, update_setup: false });
  if (last && last.state === "installed") {
    const now = chrome.runtime.getManifest().version;
    await (now === last.version ? setUpdateStatus(now, `Updated to ${now}.`, "ok")
      : setUpdateStatus(last.version, `Not updated: the browser still runs ${now}.`, "failed"));
  }
  if (last && last.version && (last.state === "waiting" || last.state === "failed") && !(V && V.newer(last.version, chrome.runtime.getManifest().version))) {
    await chrome.storage.local.remove("update_status"); // installed by hand since
  }
  if (update_setup) { await chrome.storage.local.set({ update_setup: false }); await chrome.tabs.create({ url: "options.html#updates" }); }
}

let labAsking = false;
let labNext = null;

/** One ask at a time, then again soon after; the alarm covers a stopped worker. */
async function labTick() {
  if (labBusy || labAsking) return;
  labAsking = true;
  try {
    await askAndMeasure();
  } finally {
    labAsking = false;
  }
  const { lab_run, lab } = await chrome.storage.local.get({ lab_run: NOT_RUNNING, lab: null });
  clearTimeout(labNext);
  if (lab_run.on || (lab && lab.enabled)) labNext = setTimeout(labTick, (await settings()).ask_every_ms);
}

async function askAndMeasure() {
  const { lab, upload, lab_last_window } = await chrome.storage.local.get({ lab: null, upload: null, lab_last_window: null });
  if (!U.configured(upload)) return;
  const S = await settings();
  chrome.idle.setDetectionInterval(S.away_seconds);
  const running = await checkPresence(await chrome.idle.queryState(S.away_seconds));
  if (!running && !(lab && lab.enabled)) return;
  const origin = U.normalizeServer(upload.server);
  if (!(await chrome.permissions.contains({ origins: [U.originPattern(origin)] }))) return;
  await closeLabTabs();
  await sendRound(origin, upload.token);
  const idle = running ? "run_now" : await chrome.idle.queryState(S.idle_seconds);
  const { lab_locked } = await chrome.storage.local.get({ lab_locked: null });
  const info = { device: lab && lab.device, idle, updates: V ? await V.access() : "none" };
  // Found out by an earlier version, it may no longer hold.
  if (lab_locked && lab_locked.version === chrome.runtime.getManifest().version) info.locked_ok = lab_locked.drew;
  let window;
  let readyAt = 0; // the firewall was just changed: no page before this
  try {
    const res = await askForWindow(origin, upload.token, info);
    await chrome.storage.local.set({ refused: [401, 403, 404].includes(res.status) }); // its key was taken back
    if (!res.ok) { await setLabStatus(`PathBrain answered ${res.status} when asked for a test window.`); return; }
    window = await res.json();
    readyAt = Date.now() + (window.wait_ms || 0);
    if (window.settings) await chrome.storage.local.set({ lab_settings: window.settings });
    if (Array.isArray(window.sites) && window.sites.length) await chrome.storage.local.set({ lab_sites: window.sites });
    if (running && window.run_now === "ended") { await endRunNow("The session finished.", false); return; }
  } catch (_e) {
    await setLabStatus("Couldn't reach PathBrain to ask for a test window.");
    return;
  }
  if (window.extension_update && await updateSelf(origin, upload.token, window.extension_update, false)) return;
  if (window.lock_test) { lockTest(); return; }
  if (window.report_due && !labBusy) { await sendReport(origin, upload.token, info.device); return; }
  if (labBusy || !L.shouldRun({ labEnabled: true, idleState: idle, window, lastWindowId: lab_last_window })) return;
  labBusy = true;
  labStop = null;
  try {
    // Say the round is starting, so PathBrain keeps this profile applied until it is in.
    const plan = L.roundPlan(window.sites, window.loads_per_site);
    await askForWindow(origin, upload.token, Object.assign({ measuring: window.window_id, page: 1, pages: plan.length }, info));
    const onLoads = window.live ? (loads) => tellLoads(origin, upload.token, window.window_id, info.device, loads) : null;
    const how = { onLoads, readyAt, stagger: window.stagger_ms ? { each: window.sites.length, ms: window.stagger_ms } : null };
    const got = window.forced ? await forcedRound(origin, upload.token, info, window, plan, how)
      : await runRound(plan, Object.assign({
        stillOpen: (page) => turnIsOpen(origin, upload.token, info, window.window_id, page, plan.length) }, how));
    if (idle === "locked" && (await chrome.idle.queryState(S.idle_seconds)) === "locked") await noteLocked(got);
    const records = got.map((g) => g.record);
    labLeftOut = [L.leftOut(got), got.length < plan.length ? `The last ${plan.length - got.length} weren't measured: the round had to end early.` : ""].filter(Boolean).join(" ");
    await chrome.storage.local.set({ lab_last_window: window.window_id,
      lab_pending: L.batchBody(window.window_id, lab && lab.device, records) });
    await sendRound(origin, upload.token);
  } catch (e) {
    // Not again in this run: someone may have just closed the tab, or it would fail the same way.
    await chrome.storage.local.set({ lab_last_window: window.window_id });
    await setLabStatus(`${labStop ? "" : "A test round failed. "}${e.message} The round was dropped; the next run gets a new one.`);
  } finally {
    labBusy = false;
  }
}

async function ensureLabAlarm() {
  const have = await chrome.alarms.get(LAB_ALARM);
  if (!have || have.periodInMinutes !== L.ASK_EVERY_MIN) {
    chrome.alarms.create(LAB_ALARM, { periodInMinutes: L.ASK_EVERY_MIN, delayInMinutes: L.ASK_EVERY_MIN });
  }
}

chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === ALARM) uploadNow();
  else if (a.name === LAB_ALARM) labTick();
});

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (sender.id !== chrome.runtime.id || !msg) return;
  if (msg.type === "pb-record") {
    const tab = sender.tab && labTabs.get(sender.tab.id);
    if (tab) {
      // One per page left, in the order they were.
      tab.got.push({ record: msg.record, hidden: msg.hidden, touched: msg.touched, frame_ms: msg.frame_ms });
    } else {
      store(msg.record);
    }
  } else if (msg.type === "pb-upload-now") uploadNow();
  else if (msg.type === "pb-lab-check") labCheck();
  else if (msg.type === "pb-lock-test") lockTest();
  else if (msg.type === "pb-run-now") startRunNow();
  else if (msg.type === "pb-run-stop") endRunNow("Stopped.", true);
  else if (msg.type === "pb-force-stop") stopForced(true);
  else if (msg.type === "pb-update-now") updateNow();
  else if (msg.type === "pb-connected") labTick();
});
// Every time the worker starts (install, browser start, any event), so a timer can't be missing.
ensureAlarm();
ensureLabAlarm();
closeLabTabs(); // left open by a worker stopped part-way
afterReload();
// First install: start from the default list. An update or reload keeps the user's edits
// (including an emptied list), because the key then already exists.
chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  const have = await chrome.storage.local.get("sites");
  if (!Array.isArray(have.sites)) await chrome.storage.local.set({ sites: R.DEFAULT_SITES.slice() });
  await syncRegistration();
  if (reason === "install") await offerToConnect();
});

/** Just installed: go on to connecting, through PathBrain's page, which knows the test sites. */
async function offerToConnect() {
  const { upload } = await chrome.storage.local.get({ upload: null });
  if (U.configured(upload)) return;
  let server = null;
  try { server = U.normalizeServer((await (await fetch(chrome.runtime.getURL("pathbrain.json"))).json()).server); } catch (_e) { /* not a copy from PathBrain */ }
  await chrome.tabs.create({ url: server ? C.devicesUrl(server, { connect: "1" }) : "connect.html" });
}
chrome.runtime.onStartup.addListener(syncRegistration);
chrome.permissions.onAdded.addListener(syncRegistration);
chrome.permissions.onRemoved.addListener(syncRegistration);
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.sites) syncRegistration();
});
settings().then((S) => chrome.idle.setDetectionInterval(S.away_seconds));
chrome.idle.onStateChanged.addListener(checkPresence);
