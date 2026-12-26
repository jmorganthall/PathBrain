/*
 * PathBrain Field Recorder — service worker. The single writer of the record store, and
 * the keeper of the content-script registration: the recorder runs only on allow-listed
 * hosts the user has granted.
 */
importScripts("lib/record.js", "lib/upload.js", "lib/lab.js");
const R = globalThis.PathBrainRecord;
const U = globalThis.PathBrainUpload;
const L = globalThis.PathBrainLab;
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
    js: ["lib/record.js", "content.js"],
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
      records: R.appendCapped(records, record, R.MAX_RECORDS),
      outbox: U.enqueue(outbox, record, U.MAX_OUTBOX),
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
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.update(tabId, { url }).catch(done);
  });
}

async function runRound(urls) {
  labRecords = [];
  // A normal, unfocused window: a minimized or hidden tab never paints, so it would
  // record no FCP/LCP. It closes again when the round ends.
  const win = await chrome.windows.create({ url: "about:blank", focused: false, state: "normal",
    width: 1280, height: 900 });
  labTabId = win.tabs[0].id;
  await chrome.storage.local.set({ lab_window_open: win.id });
  try {
    await sleep(500);
    for (const url of urls) {
      await navigate(labTabId, url, L.PAGE_TIMEOUT_MS);
      await sleep(L.SETTLE_MS);
      await navigate(labTabId, "about:blank", 5000); // leaving the page sends its record
      await sleep(300);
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
  const about = { version: chrome.runtime.getManifest().version, clock: new Date().toISOString() };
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
  await setLabStatus(status === 200
    ? `Measured ${n} page load(s) for test window ${lab_pending.window_id}.`
    : L.roundSettled(status)
      ? `PathBrain refused the round for window ${lab_pending.window_id} (${status}).`
      : `Couldn't send ${n} page load(s) for window ${lab_pending.window_id}; will try again.`);
}

/** The options page's "Test it now": load the listed sites once and show the timings here. */
async function labCheck() {
  if (labBusy) { await setLabStatus("A round is already running."); return; }
  labBusy = true;
  try {
    const { sites } = await chrome.storage.local.get({ sites: [] });
    const urls = L.roundPlan(await granted(sites), 1).slice(0, 5);
    await setLabStatus(`Testing ${urls.length} site(s)…`);
    const got = (await runRound(urls)).filter((r) => r.fcp_ms !== null && !r.hidden_before_paint);
    await setLabStatus(`Test: ${got.length} of ${urls.length} pages timed. ` + got.map((r) =>
      `${r.host} FCP ${Math.round(r.fcp_ms)} ms, LCP ${r.lcp_ms === null ? "none" : Math.round(r.lcp_ms) + " ms"}`).join("; "));
  } catch (_e) {
    await setLabStatus("The test failed part-way.");
  } finally {
    labBusy = false;
  }
}

async function labTick() {
  if (labBusy) return;
  const { lab, upload, lab_last_window } = await chrome.storage.local.get({ lab: null, upload: null, lab_last_window: null });
  if (!lab || !lab.enabled || !U.configured(upload)) return;
  const origin = U.normalizeServer(upload.server);
  if (!(await chrome.permissions.contains({ origins: [U.originPattern(origin)] }))) return;
  await closeLabWindow();
  await sendRound(origin, upload.token);
  const idle = await chrome.idle.queryState(L.IDLE_SECONDS);
  const info = { device: lab.device, idle };
  let window;
  try {
    const res = await askForWindow(origin, upload.token, info);
    if (!res.ok) { await setLabStatus(`PathBrain answered ${res.status} when asked for a test window.`); return; }
    window = await res.json();
  } catch (_e) {
    await setLabStatus("Couldn't reach PathBrain to ask for a test window.");
    return;
  }
  if (labBusy || !L.shouldRun({ labEnabled: true, idleState: idle, window, lastWindowId: lab_last_window })) return;
  labBusy = true;
  try {
    // Say the round is starting, so PathBrain keeps this profile applied until it is in.
    await askForWindow(origin, upload.token, Object.assign({ measuring: window.window_id }, info));
    const records = await runRound(L.roundPlan(window.sites, window.loads_per_site));
    await chrome.storage.local.set({ lab_last_window: window.window_id,
      lab_pending: L.batchBody(window.window_id, lab.device, records) });
    await sendRound(origin, upload.token);
  } catch (_e) {
    await setLabStatus("A test round failed part-way; it will try the next window.");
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
    if (labTabId !== null && sender.tab && sender.tab.id === labTabId) {
      if (labRecords) labRecords.push(msg.record);
    } else {
      store(msg.record);
    }
  } else if (msg.type === "pb-upload-now") uploadNow();
  else if (msg.type === "pb-lab-check") labCheck();
});
// Every time the worker starts (install, browser start, any event), so a timer can't be missing.
ensureAlarm();
ensureLabAlarm();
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
chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
