/*
 * PathBrain Field Recorder — service worker. The single writer of the record store, and
 * the keeper of the content-script registration: the recorder runs only on allow-listed
 * hosts the user has granted.
 */
importScripts("lib/record.js", "lib/upload.js", "lib/lab.js", "lib/machine.js", "lib/update.js", "lib/testtab.js");
const R = globalThis.PathBrainRecord;
const U = globalThis.PathBrainUpload;
const L = globalThis.PathBrainLab;
const M = globalThis.PathBrainMachine;
const V = globalThis.PathBrainUpdate;
const T = globalThis.PathBrainTestTab;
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
let labTabId = null;
let labRecords = null;
let labBusy = false;
let labDropped = 0; // page loads of the last round that were hidden or drawn too slowly
let labStop = false; // set when Run now or a forced test ends mid-round: the round closes its window and is dropped
let labForced = false; // this round is a Force test now
let endNavigation = null; // stops waiting for the page being loaded

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function setLabStatus(message) {
  await chrome.storage.local.set({ lab_status: { at: new Date().toISOString(), message } });
}

/** Navigate the lab tab and resolve when it finishes loading (or after ``timeoutMs``). */
function navigate(tabId, url, timeoutMs) {
  return new Promise((resolve) => {
    let timer = null;
    function done() {
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(onUpdated);
      resolve();
    }
    function onUpdated(id, info) {
      if (id === tabId && info.status === "complete") done();
    }
    timer = setTimeout(done, timeoutMs);
    endNavigation = done;
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.update(tabId, { url }).catch(done);
  });
}

async function runRound(urls, { forced = false, onPage = () => {}, onLoads = null } = {}) {
  labRecords = [];
  // A normal, unfocused window: a minimized or hidden tab never paints, so it would
  // record no FCP/LCP. It closes again when the round ends. A forced round opens in front,
  // since someone is using this computer and another window would cover it.
  const win = await chrome.windows.create({ url: "about:blank", focused: forced, state: "normal",
    width: 1280, height: 900 });
  labTabId = win.tabs[0].id;
  await chrome.storage.local.set({ lab_window_open: win.id });
  let told = 0;
  try {
    await sleep(500);
    for (const [i, url] of urls.entries()) {
      if (labStop) throw new Error("stopped");
      onPage(i + 1);
      await navigate(labTabId, url, L.PAGE_TIMEOUT_MS);
      await sleep(L.SETTLE_MS);
      // No answer (the site isn't on the list, or it moved elsewhere) means no record either.
      try { await chrome.tabs.sendMessage(labTabId, { type: "pb-frames" }); } catch (_e) { /* no recorder there */ }
      if (labStop) throw new Error("stopped");
      await navigate(labTabId, "about:blank", 5000); // leaving the page sends its record
      await sleep(300);
      // Between two pages, with a blank one open, and finished before the next page starts.
      if (onLoads && labRecords.length > told) { await onLoads(labRecords.slice(told)); told = labRecords.length; }
    }
    return labRecords.slice();
  } finally {
    labTabId = null;
    labRecords = null;
    await closeLabWindow();
  }
}

/** Close the lab's window, including one left open by a worker Chrome stopped mid-round. */
async function closeLabWindow() {
  const { lab_window_open } = await chrome.storage.local.get({ lab_window_open: null });
  if (lab_window_open === null) return;
  try { await chrome.windows.remove(lab_window_open); } catch (_e) { /* already closed */ }
  await chrome.storage.local.set({ lab_window_open: null });
}

async function askForWindow(origin, token, info) {
  const about = { version: chrome.runtime.getManifest().version, can_force: true, can_report: true, can_lock_test: true, clock: new Date().toISOString() };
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
  const n = lab_pending.records.length;
  if (L.roundSettled(status)) await chrome.storage.local.set({ lab_pending: null });
  if (status === 200) await patchRun((run) => ({ rounds: run.rounds + 1, pages: run.pages + n }));
  await setLabStatus(status === 200
    ? `Measured ${n} page load(s) for test window ${lab_pending.window_id}.` + (labDropped ? ` ${labDropped} dropped: hidden, used, or the screen was drawing too slowly.` : "")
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

/** Stop the forced round here: close its window at once. ``tell``: PathBrain doesn't know yet. */
async function stopForced(tell) {
  if (!labForced || labStop) return;
  labStop = true;
  if (endNavigation) endNavigation();
  await closeLabWindow();
  if (tell) await postLab(L.FORCE_STOP_PATH);
}

/** One forced round. Every 2 seconds it says how far it is and hears whether it was stopped. */
async function forcedRound(origin, token, info, window, onLoads) {
  const urls = L.roundPlan(window.sites, window.loads_per_site);
  let page = 0;
  const say = async () => {
    try {
      const res = await askForWindow(origin, token, Object.assign({ measuring: window.window_id, page, pages: urls.length }, info));
      const now = res.ok ? await res.json() : null;
      if (now && labForced && !(now.open && now.window_id === window.window_id)) await stopForced(false);
    } catch (_e) { /* no answer: carry on, the round ends by itself */ }
  };
  labForced = true;
  await setForced({ on: true, page: 0, pages: urls.length });
  const timer = setInterval(say, L.FORCED_ASK_MS);
  try {
    return await runRound(urls, { forced: true, onLoads, onPage: (n) => { page = n; setForced({ page: n }); } });
  } finally {
    clearInterval(timer);
    labForced = false;
    await setForced({ on: false });
  }
}

// Closing the test window is a Stop too. (Our own close clears ``labTabId`` first.)
chrome.tabs.onRemoved.addListener((id) => { if (labTabId !== null && id === labTabId) stopForced(true); });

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
  if (!U.configured(upload)) return { state: "refused", message: "Set the PathBrain address and token in Settings first." };
  try {
    const res = await fetch(U.normalizeServer(upload.server) + L.RUN_NOW_PATH + path,
      Object.assign(L.authInit(upload.token, "POST"), { signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) }));
    if (res.status === 200) return await res.json();
    return { state: "refused", message: res.status === 404 ? "This PathBrain is too old for Run now, or has no token set."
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
  labStop = false;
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
  if (labBusy) labStop = true;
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

/** Load up to five of the listed sites once; resolves to ``L.passSummary``'s line. */
async function testPass() {
  const { sites } = await chrome.storage.local.get({ sites: [] });
  const urls = L.roundPlan(await granted(sites), 1).slice(0, 5);
  return L.passSummary(urls.length, await runRound(urls));
}

/** The options page's "Test it now": load the listed sites once and show the timings here. */
async function labCheck() {
  if (labBusy) { await setLabStatus("A round is already running."); return; }
  labBusy = true;
  try {
    await setLabStatus("Testing…");
    await setLabStatus(`Test: ${await testPass()}`);
  } catch (_e) {
    await setLabStatus("The test failed part-way.");
  } finally {
    labBusy = false;
  }
}

/** Wait until the computer is locked (or not), up to ``ms``. Asking keeps this worker alive. */
async function waitForLock(locked, ms) {
  const until = Date.now() + ms;
  for (;;) {
    // eslint-disable-next-line no-await-in-loop
    if (((await chrome.idle.queryState(L.AWAY_SECONDS)) === "locked") === locked) return true;
    if (Date.now() >= until) return false;
    // eslint-disable-next-line no-await-in-loop
    await sleep(Math.min(2000, Math.max(1, until - Date.now())));
  }
}

/** Close the lock test's tab, including one left by a worker Chrome stopped part-way. Kept in
 *  session storage: after a browser restart the same id could be somebody else's tab. */
async function closeTestTab() {
  const { lab_tab_open } = await chrome.storage.session.get({ lab_tab_open: null });
  if (lab_tab_open === null) return;
  await T.close(chrome, lab_tab_open);
  await chrome.storage.session.set({ lab_tab_open: null });
}

/** Load each url once in a background tab, for the lock test only. ``inspect``: with the browser's
 *  developer tools keeping it drawn. Resolves to one ``{ site, got, slept }`` per url. */
async function tabPass(urls, inspect) {
  const out = [];
  let slept = false;
  let beat = Date.now();
  const pulse = setInterval(() => { slept = slept || Date.now() - beat > L.SLEEP_GAP_MS; beat = Date.now(); }, 1000);
  try {
    labTabId = await T.open(chrome, (id) => chrome.storage.session.set({ lab_tab_open: id }), { inspect });
    for (const url of urls) {
      labRecords = [];
      slept = false;
      await navigate(labTabId, url, L.PAGE_TIMEOUT_MS);
      await sleep(L.SETTLE_MS);
      try { await chrome.tabs.sendMessage(labTabId, { type: "pb-frames" }); } catch (_e) { /* no recorder there */ }
      await navigate(labTabId, "about:blank", 5000); // leaving the page sends its record
      await sleep(300);
      out.push({ site: new URL(url).hostname, got: labRecords[labRecords.length - 1] || null, slept });
    }
    return out;
  } finally {
    clearInterval(pulse);
    labTabId = null;
    labRecords = null;
    await closeTestTab();
  }
}

/** The same pages the way rounds load them today, in the shape ``tabPass`` gives. */
async function windowPass(urls) {
  const got = await runRound(urls);
  return urls.map((url) => {
    const site = new URL(url).hostname;
    return { site, slept: false, got: got.filter((g) => ("." + g.record.host).endsWith("." + site)).pop() || null };
  });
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
 *  display has turned off? Three ways: the window tests use today, an ordinary background tab, and a
 *  background tab with developer tools. Nothing it loads counts as a measurement. */
async function lockTest() {
  if (labBusy) { await sayLockTest(["A round is running. Try again when it is done."], true); return; }
  labBusy = true;
  labStop = false;
  const lines = [];
  // So a sleeping computer isn't mistaken for a browser that stops drawing. The display may turn off.
  chrome.power.requestKeepAwake("system");
  try {
    await sayLockTest(["Lock this computer now (Windows key + L) and leave it for 6 minutes."], false);
    if (!(await waitForLock(true, L.LOCK_WAIT_MS))) {
      await sayLockTest(["This computer wasn't locked within 2 minutes, so nothing was tested."], true);
      return;
    }
    const lockedAt = Date.now();
    const { sites } = await chrome.storage.local.get({ sites: [] });
    const urls = L.roundPlan(await granted(sites), 1).slice(0, 3);
    const ways = [["window of its own (today's way)", () => windowPass(urls)], ["plain background tab", () => tabPass(urls, false)],
      ["background tab with developer tools", () => tabPass(urls, true)]];
    for (const [when, after] of [["Just locked", 0], ["Locked for a while", L.LOCK_SECOND_PASS_MS]]) {
      let stillLocked = !(await waitForLock(false, lockedAt + after - Date.now()));
      for (const [way, run] of ways) {
        if (!stillLocked) break;
        let line = "";
        try {
          line = L.waySummary(way, await run());
        } catch (e) {
          line = `${way}: failed. ${e.message}`; // one way failing says something about that way only
        }
        stillLocked = (await chrome.idle.queryState(L.AWAY_SECONDS)) === "locked";
        if (stillLocked) lines.push(`${when}, ${line}`);
        await sayLockTest(lines, false);
      }
      if (!stillLocked) { lines.push(`${when}: unlocked before this part finished, so the rest wasn't tested.`); break; }
    }
    await sayLockTest(lines, true);
  } catch (_e) {
    await sayLockTest(lines.concat(["The test failed part-way."]), true);
  } finally {
    chrome.power.releaseKeepAwake();
    labBusy = false;
  }
}

/** Show PathBrain the page loads just finished. Not kept: the whole round follows at its end. */
async function tellLoads(origin, token, windowId, device, loads) {
  const good = loads.filter(L.usable).map((g) => g.record);
  if (!good.length) return;
  try {
    await fetch(origin + L.LOAD_PATH, Object.assign(L.authInit(token, "POST", L.batchBody(windowId, device, good)),
      { signal: AbortSignal.timeout(3000) }));
  } catch (_e) { /* only the live view misses them */ }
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
  if (!U.configured(upload)) { await setUpdateStatus(null, "Set the PathBrain address and token first.", "failed"); return; }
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
  if (last && last.version && (last.state === "waiting" || last.state === "failed") && !V.newer(last.version, chrome.runtime.getManifest().version)) {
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
  if (lab_run.on || (lab && lab.enabled)) labNext = setTimeout(labTick, L.RUN_NOW_ASK_MS);
}

async function askAndMeasure() {
  const { lab, upload, lab_last_window } = await chrome.storage.local.get({ lab: null, upload: null, lab_last_window: null });
  if (!U.configured(upload)) return;
  const running = await checkPresence(await chrome.idle.queryState(L.AWAY_SECONDS));
  if (!running && !(lab && lab.enabled)) return;
  const origin = U.normalizeServer(upload.server);
  if (!(await chrome.permissions.contains({ origins: [U.originPattern(origin)] }))) return;
  await closeLabWindow();
  await sendRound(origin, upload.token);
  const idle = running ? "run_now" : await chrome.idle.queryState(L.IDLE_SECONDS);
  const info = { device: lab && lab.device, idle, updates: await V.access() };
  let window;
  try {
    const res = await askForWindow(origin, upload.token, info);
    if (!res.ok) { await setLabStatus(`PathBrain answered ${res.status} when asked for a test window.`); return; }
    window = await res.json();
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
  labStop = false;
  try {
    // Say the round is starting, so PathBrain keeps this profile applied until it is in.
    await askForWindow(origin, upload.token, Object.assign({ measuring: window.window_id }, info));
    const onLoads = window.live ? (loads) => tellLoads(origin, upload.token, window.window_id, info.device, loads) : null;
    const got = window.forced ? await forcedRound(origin, upload.token, info, window, onLoads)
      : await runRound(L.roundPlan(window.sites, window.loads_per_site), { onLoads });
    const records = got.filter(L.usable).map((g) => g.record);
    labDropped = got.length - records.length;
    await chrome.storage.local.set({ lab_last_window: window.window_id,
      lab_pending: L.batchBody(window.window_id, lab && lab.device, records) });
    await sendRound(origin, upload.token);
  } catch (_e) {
    await setLabStatus(labStop ? "Stopped part-way through a round; it was dropped."
      : "A test round failed part-way; it will try the next window.");
  } finally {
    labBusy = false;
    labStop = false;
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
    if (labTabId !== null && sender.tab && sender.tab.id === labTabId) {
      if (labRecords) labRecords.push({ record: msg.record, hidden: msg.hidden, touched: msg.touched, frame_ms: msg.frame_ms });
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
});
// Every time the worker starts (install, browser start, any event), so a timer can't be missing.
ensureAlarm();
ensureLabAlarm();
T.keepDrawing(chrome);
closeTestTab(); // left open by a worker stopped part-way
afterReload();
// First install: start from the default list. An update or reload keeps the user's edits
// (including an emptied list), because the key then already exists.
chrome.runtime.onInstalled.addListener(async () => {
  const have = await chrome.storage.local.get("sites");
  if (!Array.isArray(have.sites)) await chrome.storage.local.set({ sites: R.DEFAULT_SITES.slice() });
  await syncRegistration();
});
chrome.runtime.onStartup.addListener(syncRegistration);
chrome.permissions.onAdded.addListener(syncRegistration);
chrome.permissions.onRemoved.addListener(syncRegistration);
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.sites) syncRegistration();
});
chrome.idle.setDetectionInterval(L.AWAY_SECONDS);
chrome.idle.onStateChanged.addListener(checkPresence);
