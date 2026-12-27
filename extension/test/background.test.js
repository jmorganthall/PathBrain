// node --test test/*.test.js  (no dependencies)
// Loads the real service worker in a sandbox with a fake chrome.* and fetch, to check the
// outbox: records queue, a 200 empties a batch, a failure keeps it, and the token goes only
// in the Authorization header to the configured address.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const DIR = path.join(__dirname, "..");

function sandbox({ status = 200, granted = true, missing = [] } = {}) {
  const alarms = {};
  const env = { cpu: 0.1, idle: "active", badge: "", json: {}, session: {}, pages: [], reloads: 0, opened: [] };
  const scripts = new Set();
  const store = {};
  const listeners = {};
  const on = (name) => ({ addListener: (fn) => { listeners[name] = fn; } });
  const calls = [];
  const tick = () => new Promise((r) => setTimeout(r, 1));
  const get = async (q) => {
    if (typeof q === "string") return q in store ? { [q]: store[q] } : {};
    const out = {};
    for (const [k, d] of Object.entries(q)) out[k] = k in store ? JSON.parse(JSON.stringify(store[k])) : d;
    return out;
  };
  let ticks = 0;
  const chrome = {
    system: { cpu: { getInfo: async () => { ticks += 100; return { processors: [{ usage: { total: ticks, idle: ticks * (1 - env.cpu) } }] }; } } },
    idle: { queryState: async () => env.idle, setDetectionInterval() {}, onStateChanged: on("idle") },
    runtime: { id: "me", getManifest: () => ({ version: "0" }), getURL: (p) => `chrome-extension://me/${p}`, onMessage: on("message"), onInstalled: on("installed"), onStartup: on("startup"), openOptionsPage() {}, reload: () => { env.reloads += 1; } },
    storage: { local: { get, set: async (o) => Object.assign(store, JSON.parse(JSON.stringify(o))), remove: async () => {} },
      session: { get: async (q) => Object.assign({}, q, env.session), set: async (o) => { Object.assign(env.session, o); } }, onChanged: on("changed") },
    permissions: { contains: async () => granted, onAdded: on("padded"), onRemoved: on("premoved") },
    scripting: {
      unregisterContentScripts: async ({ ids }) => { await tick(); for (const i of ids) if (!scripts.delete(i)) throw new Error("no such id"); },
      registerContentScripts: async ([s]) => { await tick(); if (scripts.has(s.id)) throw new Error("Duplicate script ID"); scripts.add(s.id); },
    },
    alarms: { get: async (n) => alarms[n], create: (n, o) => { alarms[n] = o; }, onAlarm: on("alarm") },
    tabs: { onRemoved: on("tabgone"), create: async ({ url }) => { env.opened.push(url); } },
    power: { requestKeepAwake: (level) => { env.awake = level; }, releaseKeepAwake: () => { env.awake = null; } },
    debugger: { onEvent: on("inspected"), onDetach: on("detached") },
    action: { setBadgeText: async ({ text }) => { env.badge = text; } },
  };
  // The next ask, 5 s away, must not keep the test process alive.
  const later = (fn, ms) => { const t = setTimeout(fn, ms); if (ms >= 5000) t.unref(); return t; };
  const ctx = {
    chrome, URL, URLSearchParams, AbortController, AbortSignal, setTimeout: later, clearTimeout, setInterval, clearInterval, performance, console: { log() { throw new Error("logged"); } },
    fetch: async (url, init) => { calls.push({ url, init }); if (status === 0) throw new Error("down"); return { status, ok: status === 200, json: async () => env.json }; },
  };
  ctx.navigator = { onLine: true };
  ctx.globalThis = ctx;
  ctx.self = { addEventListener() {}, clients: { matchAll: async () => env.pages } };
  ctx.importScripts = (...files) => { for (const f of files) if (missing.includes(f)) throw new Error("NetworkError"); else vm.runInContext(fs.readFileSync(path.join(DIR, f), "utf8"), ctx); };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(DIR, "background.js"), "utf8"), ctx);
  const send = (msg) => listeners.message(msg, { id: "me" });
  const settle = () => new Promise((r) => setTimeout(r, 30));
  return { chrome, lab: ctx.PathBrainLab, update: ctx.PathBrainUpdate, env, store, calls, send, settle, listeners, alarms, scripts, answer: (code) => { status = code; } };
}

const rec = (host, i) => ({ v: 2, host, recorded_at: new Date(i * 1000).toISOString(), nav_type: "navigate",
  ttfb_ms: 1, fcp_ms: 2, lcp_ms: 3, cls: 0, long_tasks: { count: 0, total_ms: 0, blocking_ms: 0, window_ms: 10000 },
  hidden_before_paint: false, started_at: new Date(i * 1000 - 500).toISOString(), response_end_ms: 2, load_event_ms: 9,
  resources: { items: [[5, 100]], dropped: 0 }, task_times: [], fill: null });

test("only the first records waiting keep their full detail, so storage can't run out", async () => {
  const s = sandbox();
  s.store.sites = ["reddit.com"];
  s.store.outbox = Array.from({ length: 499 }, (_, i) => rec("reddit.com", i));
  s.send({ type: "pb-record", record: rec("reddit.com", 500) });
  s.send({ type: "pb-record", record: rec("reddit.com", 501) });
  await s.settle();
  assert.ok(s.store.outbox[499].resources);
  assert.equal("resources" in s.store.outbox[500], false);
  assert.equal(s.store.outbox[500].lcp_ms, 3);
  assert.equal("resources" in s.store.records[0], false, "the local list is always kept small");
});

test("records queue for upload; a 200 empties the outbox in batches", async () => {
  const s = sandbox({ status: 200 });
  s.store.sites = ["wikipedia.org"];
  for (let i = 0; i < 250; i++) s.send({ type: "pb-record", record: rec("en.wikipedia.org", i) });
  s.send({ type: "pb-record", record: rec("evil.example", 0) }); // not on the list: dropped
  await s.settle();
  assert.equal(s.store.records.length, 250);
  assert.equal(s.store.outbox.length, 250);
  s.store.upload = { server: "http://192.168.2.6:8000", token: "tok-abc" };
  s.send({ type: "pb-upload-now" });
  await s.settle();
  assert.equal(s.calls.length, 2);
  assert.equal(s.calls[0].url, "http://192.168.2.6:8000/api/field/records");
  assert.equal(s.calls[0].init.headers.Authorization, "Bearer tok-abc");
  assert.equal(JSON.parse(s.calls[0].init.body).records.length, 200);
  assert.ok(!s.calls[0].init.body.includes("tok-abc"));
  assert.equal(s.store.outbox.length, 0);
  assert.equal(s.store.records.length, 250, "local records stay");
  assert.equal(s.store.upload_status.sent_total, 250);
});

for (const status of [0, 401, 403, 404, 500]) {
  test(`a failed upload (${status || "network"}) keeps the batch for the next try`, async () => {
    const s = sandbox({ status });
    s.store.sites = ["reddit.com"];
    s.store.upload = { server: "http://pb.lan:8000", token: "tok-xyz" };
    for (let i = 0; i < 3; i++) s.send({ type: "pb-record", record: rec("www.reddit.com", i) });
    await s.settle();
    s.listeners.alarm({ name: "pathbrain-upload" });
    await s.settle();
    assert.equal(s.calls.length, 1);
    assert.equal(s.store.outbox.length, 3);
    assert.equal(s.store.upload_status.ok, false);
    assert.ok(!JSON.stringify(s.store.upload_status).includes("tok-xyz"));
  });
}

test("nothing is sent without an address, a token and access to that address", async () => {
  for (const [upload, granted] of [[null, true], [{ server: "http://pb.lan:8000", token: "" }, true],
    [{ server: "http://pb.lan:8000", token: "t" }, false]]) {
    const s = sandbox({ granted });
    s.store.sites = ["youtube.com"];
    if (upload) s.store.upload = upload;
    s.send({ type: "pb-record", record: rec("www.youtube.com", 1) });
    await s.settle();
    s.send({ type: "pb-upload-now" });
    await s.settle();
    assert.equal(s.calls.length, 0);
    assert.equal(s.store.outbox.length, 1);
  }
});

test("installing sets both timers and the recorder, even with two syncs at once", async () => {
  const s = sandbox();
  s.listeners.installed({ reason: "update" });
  s.listeners.changed({ sites: {} }, "local"); // the install's own write to the site list
  await s.settle();
  assert.deepEqual(Object.keys(s.alarms).sort(), ["pathbrain-lab", "pathbrain-upload"]);
  assert.equal(s.alarms["pathbrain-lab"].periodInMinutes, 0.5);
  assert.equal(s.scripts.size, 1);
});

test("a round PathBrain didn't answer for is kept, and sent on the next try", async () => {
  const s = sandbox({ status: 0 });
  s.store.lab = { enabled: true, device: "PC" };
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab_pending = { window_id: 9, device: "PC", records: [rec("www.reddit.com", 1)] };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await s.settle();
  assert.equal(s.store.lab_pending.window_id, 9);
  s.answer(200);
  s.listeners.alarm({ name: "pathbrain-lab" });
  await s.settle();
  assert.equal(s.store.lab_pending, null);
});

test("Run now asks at once, stays on through the press, and ends when its owner comes back", async () => {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.env.json = { state: "running", message: "Started.", open: false, run_now: "running" };
  s.send({ type: "pb-run-now" });
  await s.settle();
  assert.equal(s.calls[0].url, "http://pb.lan:8000/api/lab/run-now");
  assert.ok(s.calls[1].url.includes("idle=run_now"), "works without lab mode, and says why it is free");
  assert.equal(s.store.lab_run.on, true);
  assert.equal(s.env.badge, "0");
  s.listeners.idle("active"); // still at the desk, never away
  await s.settle();
  assert.equal(s.store.lab_run.on, true);
  s.listeners.idle("idle");
  await s.settle();
  s.listeners.idle("active");
  await s.settle();
  assert.equal(s.store.lab_run.on, false);
  assert.ok(s.calls.some((c) => c.url.endsWith("/api/lab/run-now/stop")));
  assert.equal(s.env.badge, "");
});

test("Run now counts rounds PathBrain took, and ends with the session", async () => {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab_run = { on: true, away: true, rounds: 2, pages: 20, message: "" };
  s.store.lab_pending = { window_id: 9, device: null, records: [rec("www.reddit.com", 1)] };
  s.env.idle = "idle";
  s.env.json = { open: false, run_now: "ended" };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await s.settle();
  assert.deepEqual([s.store.lab_run.rounds, s.store.lab_run.pages, s.store.lab_run.on], [3, 21, false]);
  assert.ok(!s.calls.some((c) => c.url.endsWith("/stop")), "PathBrain already knows");
});

test("a refused Run now says why and leaves nothing running", async () => {
  const s = sandbox();
  s.send({ type: "pb-run-now" });
  await s.settle();
  assert.equal(s.store.lab_run.on, false);
  assert.match(s.store.lab_run.message, /Connect this browser/);
});

/** A sandbox whose test tab "loads" pages: leaving each one sends the message ``page`` returns. */
function withPages(s, page, kind = () => ({ frame_ms: 17, status: 200, blocked: false, sign_in: false })) {
  const c = s.chrome;
  const at = {}; // tab id -> the site it shows
  let tabs = 4;
  const heard = new Set();
  const did = s.env.did = [];
  s.env.pageLog = []; // [what, tab, when, address]
  const note = (name, answer) => async (...args) => { did.push([name, ...args]); return answer; };
  c.windows = { getLastFocused: async () => { if (s.env.noWindow) throw new Error("No last-focused window"); return { id: 1 }; },
    create: note("window", { id: 2, tabs: [{ id: 5, windowId: 2 }] }) };
  c.tabGroups = { query: async () => (s.env.groups || []), update: note("group look") };
  Object.assign(c.debugger, { attach: async (target) => { s.env.pageLog.push(["attach", target.tabId, Date.now()]); return note("attach")(target, "1.3"); }, detach: note("detach"), sendCommand: note("command") });
  c.tabs = {
    create: async (...args) => note("tab", { id: tabs += 1, windowId: 1 })(...args), group: note("group", 9), ungroup: note("ungroup"),
    remove: async (id) => { s.env.closed = true; s.env.pageLog.push(["remove", id, Date.now()]); },
    onRemoved: c.tabs.onRemoved,
    onUpdated: { addListener: (fn) => heard.add(fn), removeListener: (fn) => heard.delete(fn) },
    sendMessage: async (id, msg) => {
      if (msg.type === "pb-quiet") { if (!s.env.quiet) throw new Error("no receiver"); return { after_ms: 1 }; }
      const k = kind(at[id]); if (!k) throw new Error("no receiver"); return k; },
    update: async (id, { url }) => {
      if (!url) return; // muting it
      s.env.pageLog.push(["go", id, Date.now(), url]);
      if (at[id] && kind(at[id])) s.listeners.message(Object.assign({ type: "pb-record", frame_ms: 17 }, page(at[id])), { id: "me", tab: { id } });
      at[id] = url.startsWith("https") ? new URL(url).hostname : null;
      setTimeout(() => heard.forEach((fn) => fn(id, { status: "complete" })), 1);
    },
  };
  s.lab.SETTINGS.settle_ms = [1, 0, 1];
  s.store.sites = ["reddit.com", "wikipedia.org", "youtube.com"];
}
const until = async (ok) => { for (let i = 0; i < 400 && !ok(); i++) await new Promise((r) => setTimeout(r, 20)); };

test("every load reaches PathBrain, and a bad one carries why it doesn't count", async () => {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.idle = "locked";
  const sites = ["reddit.com", "wikipedia.org", "youtube.com", "news.google.com", "slickdeals.net", "chatgpt.com"];
  s.env.json = { open: true, window_id: 4, sites, loads_per_site: 1 };
  withPages(s, (host) => ({ record: Object.assign(rec(host, 1), host === "slickdeals.net" ? { lcp_ms: 60000 } : host === "chatgpt.com" ? { fcp_ms: null } : {}),
    hidden: host === "reddit.com" }), (host) => host === "news.google.com" ? null
    : { frame_ms: host === "youtube.com" ? 100 : 17, status: host === "youtube.com" ? 503 : 200, blocked: false, sign_in: false });
  s.listeners.alarm({ name: "pathbrain-lab" });
  const post = () => s.calls.find((c) => c.url.endsWith("/api/lab/samples"));
  await until(post);
  assert.deepEqual(JSON.parse(post().init.body).records.map((r) => [r.host, r.flags]), [["reddit.com", ["hidden"]],
    ["wikipedia.org", []], ["youtube.com", ["site_error", "slow_drawing"]], ["news.google.com", ["no_page"]],
    ["slickdeals.net", []], ["chatgpt.com", ["no_first_paint"]]]); // very slow still counts
  await s.settle();
  assert.match(s.store.lab_status.message, /Measured 2 page load.*4 not counted: reddit\.com \(the page was hidden\)/);
});

test("a busy processor and a dropped network are flagged", async () => {
  const s = sandbox();
  s.env.cpu = 0.9;
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  s.store.lab_sites = ["wikipedia.org"];
  s.send({ type: "pb-lab-check" });
  await until(() => s.store.lab_status && /timed/.test(s.store.lab_status.message));
  assert.match(s.store.lab_status.message, /0 of 1 pages timed.*busy with other work/);
  const out = s.lab.outcome({ site: "a.com", at: 0, loaded: true, page: null, sent: [], offline: true, cpu: 0 });
  assert.deepEqual([...out.record.flags], ["offline", "no_page"]);
});

test("bot checks and sign-in pages are recognised, ordinary pages are not", () => {
  const R = require("../lib/record.js");
  for (const t of ["Just a moment...", "Access Denied", "Are you a robot?"]) assert.ok(R.looksBlocked(t), t);
  for (const t of ["Reddit - The heart of the internet", "Google News", "Moments"]) assert.ok(!R.looksBlocked(t), t);
  for (const a of ["www.reddit.com/login/", "consent.google.com/m", "x.com/account/sign-in"]) assert.ok(R.looksLikeSignIn(a), a);
  for (const a of ["www.reddit.com/", "news.google.com/home", "en.wikipedia.org/wiki/Blogin"]) assert.ok(!R.looksLikeSignIn(a), a);
});

test("the lock test measures just after the lock and again later, and never asks PathBrain", async () => {
  const s = sandbox();
  s.env.idle = "locked";
  s.lab.SETTINGS.lock_second_pass_ms = [50, 0, 50];
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  s.send({ type: "pb-lock-test" });
  await until(() => s.store.lab_lock_test && s.store.lab_lock_test.lines.length === 4);
  const lines = s.store.lab_lock_test.lines;
  assert.match(lines[0], /^Just locked, as tests run: 3 of 3 pages timed, one load each\. A frame every 17 ms/);
  assert.match(lines[0], /This browser can measure while the computer is locked\.$/);
  assert.match(lines[1], /^Just locked, plain background tab, for comparison: 3 of 3/);
  assert.match(lines[2], /^Locked for a while, as tests run: 3 of 3/);
  assert.equal(s.env.did.filter(([what]) => what === "attach").length, 2, "developer tools only in their own part");
  await s.settle();
  assert.equal(s.env.awake, null);
  assert.equal(s.calls.length, 0);
});

test("the lock test counts nothing if the computer is never locked", async () => {
  const s = sandbox();
  s.lab.SETTINGS.lock_wait_ms = [10, 0, 10];
  s.send({ type: "pb-lock-test" });
  await until(() => /wasn't locked/.test(JSON.stringify(s.store.lab_lock_test || {})));
  assert.match(s.store.lab_lock_test.lines[0], /nothing was tested/);
});

test("the test loads the sites PathBrain tests, and a page passed through is not called a drop", async () => {
  const s = sandbox();
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  s.store.lab_sites = ["wikipedia.org", "reddit.com"];
  const update = s.chrome.tabs.update;
  s.chrome.tabs.update = async (id, to) => {
    if (to.url && to.url.includes("reddit")) s.listeners.message({ type: "pb-record", record: rec("www.reddit.com", 1), hidden: false, frame_ms: null }, { id: "me", tab: { id: 5 } });
    return update(id, to);
  };
  s.send({ type: "pb-lab-check" });
  await until(() => s.store.lab_status && /timed/.test(s.store.lab_status.message));
  assert.match(s.store.lab_status.message, /2 of 2 pages timed, one load each\. reddit\.com loaded another page first/);
  assert.ok(!/not counted|slickdeals|youtube/.test(s.store.lab_status.message));
});
/** A PC in use, asked by PathBrain for a forced round. */
function forced(page) {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.idle = "active";
  s.env.json = { open: true, window_id: 4, forced: true, sites: ["reddit.com", "wikipedia.org"], loads_per_site: 1 };
  s.lab.SETTINGS.forced_ask_ms = [10, 0, 10];
  withPages(s, page);
  return s;
}
const posts = (s, end) => s.calls.filter((c) => c.url.endsWith(end) && c.init.method === "POST");

test("a forced round runs while the PC is in use, behind its tab, and flags a page someone touched", async () => {
  const s = forced((host) => ({ record: rec(host, 1), hidden: false, touched: host === "reddit.com", frame_ms: 17 }));
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => posts(s, "/api/lab/samples").length);
  assert.deepEqual(JSON.parse(posts(s, "/api/lab/samples")[0].init.body).records.map((r) => [r.host, r.way, r.flags]),
    [["reddit.com", "tab", ["touched"]], ["wikipedia.org", "tab", []]]);
  assert.ok(s.calls.some((c) => /can_force=true/.test(c.url)));
  assert.ok(s.calls.some((c) => /measuring=4&page=[12]&pages=2/.test(c.url)), "says how far it is");
  await s.settle();
  assert.equal(s.store.lab_forced.on, false);
  assert.equal(posts(s, "/force/stop").length, 0, "closing its own tab is not a Stop");
});

for (const [how, act, told] of [
  ["closing its tab or group", (s) => s.listeners.tabgone(5), 1],
  ["Cancel on the debugging bar", (s) => s.listeners.detached({ tabId: 5 }, "canceled_by_user"), 1],
  ["Stop in the popup", (s) => s.send({ type: "pb-force-stop" }), 1],
  ["Stop in PathBrain", (s) => { s.env.json = { open: false }; }, 0]]) {
  test(`${how} ends a forced round at once and sends nothing`, async () => {
    const s = forced((host) => ({ record: rec(host, 1), hidden: false, touched: false, frame_ms: 17 }));
    s.chrome.tabs.update = async () => {}; // a page that never finishes loading
    s.listeners.alarm({ name: "pathbrain-lab" });
    await until(() => s.store.lab_forced && s.store.lab_forced.page === 1);
    act(s);
    await until(() => s.store.lab_forced.on === false);
    assert.equal(s.store.lab_forced.on, false);
    assert.equal(s.env.closed, true);
    assert.equal(posts(s, "/api/lab/samples").length, 0);
    assert.equal(posts(s, "/force/stop").length, told);
  });
}

test("each load is shown to PathBrain between two pages, and the round still goes whole", async () => {
  for (const live of [true, undefined]) { // an older PathBrain doesn't say it takes them
    const s = sandbox();
    s.store.upload = { server: "http://pb.lan:8000", token: "t" };
    s.store.lab = { enabled: true, device: "PC" };
    s.env.idle = "idle";
    s.env.json = { open: true, window_id: 4, live, sites: ["reddit.com", "wikipedia.org"], loads_per_site: 1 };
    withPages(s, (host) => ({ record: rec(host, 1), hidden: false, frame_ms: 17 }));
    const pageAt = [];
    const update = s.chrome.tabs.update;
    s.chrome.tabs.update = async (id, to) => { if (to.url) pageAt.push([to.url, posts(s, "/api/lab/load").length]); return update(id, to); };
    s.listeners.alarm({ name: "pathbrain-lab" });
    await until(() => posts(s, "/api/lab/samples").length);
    const shown = posts(s, "/api/lab/load").map((c) => JSON.parse(c.init.body).records.map((r) => r.host));
    assert.deepEqual(shown, live ? [["reddit.com"], ["wikipedia.org"]] : []);
    if (live) assert.deepEqual(pageAt.map(([, n]) => n), [0, 0, 1, 1], "the first is sent before the second page opens");
    assert.equal(JSON.parse(posts(s, "/api/lab/samples")[0].init.body).records.length, 2);
  }
});

test("a report on this computer is sent when PathBrain asks, and no round runs with it", async () => {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.idle = "idle";
  s.env.json = { open: false, report_due: true };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => posts(s, "/api/lab/machine").length);
  const report = JSON.parse(posts(s, "/api/lab/machine")[0].init.body);
  assert.deepEqual([report.device, report.cpu, report.request_ms.length], ["PC", null, 30]);
  assert.ok(report.speed.length > 1);
});

test("the test tab opens behind the one in use, in the PathBrain group, and is kept drawing", async () => {
  const s = sandbox();
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  const T = require("../lib/testtab.js");
  const ids = [];
  const view = { width: 1280, height: 800 };
  assert.equal(await T.open(s.chrome, async (id) => ids.push(id), { view }), 5);
  assert.deepEqual(ids, [5]);
  const did = s.env.did;
  assert.deepEqual(did[0], ["tab", { windowId: 1, url: "about:blank", active: false }]);
  assert.ok(!did.some(([what]) => what === "window"), "no window of its own");
  assert.deepEqual(did.find(([what]) => what === "group look")[2], { title: "PathBrain", color: "cyan", collapsed: false });
  assert.deepEqual(did.filter(([what]) => what === "command").map((d) => d[2]),
    ["Emulation.setFocusEmulationEnabled", "Emulation.setDeviceMetricsOverride", "Page.enable", "Page.startScreencast"]);
  s.env.groups = [{ id: 3 }];
  await T.open(s.chrome, async () => {}, { view });
  assert.deepEqual(did.filter(([what]) => what === "group")[1][1], { tabIds: [6], groupId: 3 }); // joins the one there
});

test("the computer is kept awake for a round and no longer, and a load it slept through is flagged", async () => {
  const s = sandbox();
  let during = null;
  withPages(s, (host) => { during = s.env.awake; return { record: rec(host, 1), hidden: false }; });
  s.store.lab_sites = ["wikipedia.org"];
  s.lab.SETTINGS.sleep_gap_ms = [-1, -1, -1]; // any gap at all counts as sleep
  s.send({ type: "pb-lab-check" });
  await until(() => s.store.lab_status && /timed/.test(s.store.lab_status.message));
  assert.match(s.store.lab_status.message, /went to sleep during it/);
  assert.equal(during, "system");
  assert.equal(s.env.awake, null);
});

test("with no window open the test tab gets one, not focused", async () => {
  const s = sandbox();
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  s.env.noWindow = true;
  await require("../lib/testtab.js").open(s.chrome, async () => {}, { view: { width: 1280, height: 800 } });
  assert.deepEqual(s.env.did[0], ["window", { url: "about:blank", focused: false }]);
});

test("a round somebody cancels while it was idle is dropped, and not tried again in the same run", async () => {
  const s = forced((host) => ({ record: rec(host, 1), hidden: false }));
  s.env.json.forced = false;
  s.env.idle = "idle";
  const update = s.chrome.tabs.update;
  s.chrome.tabs.update = async (id, to) => { if (to.url && to.url.includes("wikipedia")) s.listeners.detached({ tabId: 5 }, "canceled_by_user"); return update(id, to); };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => s.store.lab_status && /Cancel was pressed/.test(s.store.lab_status.message));
  assert.match(s.store.lab_status.message, /The round was dropped; the next run gets a new one/);
  assert.equal(posts(s, "/api/lab/samples").length, 0);
  assert.equal(s.store.lab_last_window, 4);
  assert.equal(s.env.closed, true);
});

test("a browser that refuses its inspect tools says so, and opens no window instead", async () => {
  const s = forced((host) => ({ record: rec(host, 1), hidden: false }));
  s.env.json.forced = false;
  s.env.idle = "idle";
  s.chrome.debugger.attach = async () => { throw new Error("Cannot attach to this target."); };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => s.store.lab_status);
  assert.match(s.store.lab_status.message, /A test round failed\. Cannot attach/);
  assert.equal(s.env.closed, true);
});

test("a round on a locked computer that drew nothing tells PathBrain it can't measure while locked", async () => {
  const s = forced((host) => ({ record: rec(host, 1), hidden: true }));
  s.env.json.forced = false;
  s.env.idle = "locked";
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => s.store.lab_locked && posts(s, "/api/lab/samples").length);
  assert.deepEqual(s.store.lab_locked, { version: "0", drew: false });
  await s.settle();
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => s.calls.some((c) => /locked_ok=false/.test(c.url)));
  assert.ok(s.calls.some((c) => /locked_ok=false/.test(c.url)));
  assert.equal(s.lab.drew([{ record: { flags: ["no_page"] } }]), null, "nothing arrived, so nothing learned");
  assert.equal(s.lab.drew([{ record: { flags: ["site_error"], fcp_ms: 2 } }]), true);
  assert.equal(s.lab.drew([{ record: { flags: ["timeout"] } }]), null, "a frozen page says nothing about drawing");
});

/** An idle PC's ordinary round over reddit, wikipedia and youtube. ``frozen`` sites load and then never answer. */
function ordinary(frozen = []) {
  const s = forced((host) => ({ record: rec(host, 1), hidden: false }));
  s.env.json = { open: true, window_id: 4, sites: ["reddit.com", "wikipedia.org", "youtube.com"], loads_per_site: 1 };
  s.env.idle = "idle";
  s.lab.SETTINGS.answer_ms = [100, 0, 100];
  let at = null;
  const { update, sendMessage } = s.chrome.tabs;
  s.chrome.tabs.update = async (id, to) => { if (to.url && to.url.startsWith("https")) at = new URL(to.url).hostname; return update(id, to); };
  s.chrome.tabs.sendMessage = async (...a) => frozen.includes(at) ? new Promise(() => {}) : sendMessage(...a);
  return s;
}
const sent = (s) => JSON.parse(posts(s, "/api/lab/samples")[0].init.body).records.map((r) => [r.host, r.flags]);

test("a page that never answers costs one load: the round goes on in a fresh tab", async () => {
  const s = ordinary(["reddit.com"]);
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => posts(s, "/api/lab/samples").length);
  assert.deepEqual(sent(s), [["reddit.com", ["timeout"]], ["wikipedia.org", []], ["youtube.com", []]]);
  assert.equal(s.env.did.filter(([what]) => what === "attach").length, 2, "one tab to start, one after the frozen page");
  await s.settle();
  assert.match(s.store.lab_status.message, /Measured 2 page load.*1 not counted: reddit\.com \(didn't finish loading in time\)/);
  assert.equal(s.env.closed, true);
});

test("a round stops once PathBrain has gone on without it, and still sends what it measured", async () => {
  const s = ordinary();
  const told = s.chrome.tabs.sendMessage;
  s.chrome.tabs.sendMessage = async (...a) => { s.env.json = { open: false }; return told(...a); }; // closed during the first page
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => posts(s, "/api/lab/samples").length);
  assert.deepEqual(sent(s), [["reddit.com", []]]);
  assert.ok(s.calls.some((c) => /measuring=4&page=2&pages=3/.test(c.url)), "says how far it is before each page");
  await s.settle();
  assert.match(s.store.lab_status.message, /The last 2 weren't measured: the round had to end early/);
});

/** A lab PC that is offered version 0.9.1 at its next ask, with updating set up. */
function offered(more = {}) {
  const s = sandbox();
  Object.assign(s.store, { upload: { server: "http://pb.lan:8000", token: "t" }, lab: { enabled: true, device: "PC" } }, more);
  s.env.json = { open: false, extension_update: "0.9.1", version: "0.9.1", files: [] };
  s.installs = 0;
  Object.assign(s.update, { access: async () => "on", folder: async () => ({}), problem: () => null, genuine: async () => {}, install: async () => { s.installs += 1; } });
  s.ask = async () => { s.listeners.alarm({ name: "pathbrain-lab" }); await s.settle(); };
  return s;
}

test("an offered version is installed, and the extension reloads", async () => {
  const s = offered();
  await s.ask();
  assert.equal(s.calls.at(-1).url, "http://pb.lan:8000/api/lab/extension/files");
  assert.deepEqual([s.installs, s.env.reloads, s.store.update_status.state], [1, 1, "installed"]);
});

test("no update while a Run now goes on, or while a page of the extension is open", async () => {
  const running = offered({ lab_run: { on: true, away: false, rounds: 0, pages: 0, message: "" } });
  await running.ask();
  const open = offered();
  open.env.pages = [{}];
  await open.ask();
  assert.deepEqual([running.installs, running.env.reloads, open.installs, open.env.reloads], [0, 0, 0, 0]);
});

test("a failed update says why, doesn't reload, and isn't tried again at every ask", async () => {
  const s = offered();
  s.update.genuine = async () => { throw new Error("background.js isn't the published one, so it was refused."); };
  await s.ask();
  assert.match(s.store.update_status.message, /refused/);
  s.update.genuine = async () => {};
  await s.ask();
  assert.deepEqual([s.installs, s.env.reloads], [0, 0]);
});

test("without access to its folder it asks its owner instead", async () => {
  const s = offered();
  s.update.access = async () => "ask";
  s.env.json.report_due = true;
  await s.ask();
  assert.equal(s.store.update_status.state, "waiting");
  assert.equal(s.installs, 0);
  assert.ok(s.calls.some((c) => c.url.includes("/api/lab/ping") || c.url.endsWith("/api/lab/machine")), "it still does its other work");
});

test("a first install goes on to connecting; an update, or a browser already connected, doesn't", async () => {
  for (const [reason, upload, opened] of [["install", null, ["http://nas:8000/devices?connect=1"]], ["update", null, []],
    ["install", { server: "http://nas:8000", token: "t" }, []]]) {
    const s = sandbox();
    s.env.json = { server: "http://nas:8000" };
    if (upload) s.store.upload = upload;
    await s.listeners.installed({ reason }); // until it's done, however busy the machine is
    assert.deepEqual(s.env.opened, opened);
  }
});

test("one way of the lock test failing doesn't stop the other, and PathBrain hears both", async () => {
  const s = sandbox();
  s.env.idle = "locked";
  s.lab.SETTINGS.lock_second_pass_ms = [50, 0, 50];
  withPages(s, (host) => ({ record: rec(host, 1), hidden: true, frame_ms: 17 }));
  s.chrome.debugger.attach = async () => { throw new Error("Cannot attach."); };
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.json = { open: false, lock_test: true }; // pressed on the Devices page
  s.listeners.alarm({ name: "pathbrain-lab" });
  const sent = () => s.calls.filter((c) => c.url.endsWith("/api/lab/lock-test")).map((c) => JSON.parse(c.init.body));
  await until(() => sent().some((b) => b.done));
  const { device, lines } = sent().find((b) => b.done);
  assert.equal(device, "PC");
  assert.match(lines[0], /as tests run: failed\. Cannot attach/);
  assert.match(lines[1], /0 of 3 pages timed, one load each\. 3 not counted: reddit\.com \(the page was hidden\)/);
  assert.match(lines[2], /^Locked for a while/);
  assert.equal(s.calls.filter((c) => /samples/.test(c.url)).length, 0, "nothing counts as a measurement");
});

test("PathBrain's numbers are used, and odd ones fall back to the built-in ones", async () => {
  const s = forced((host) => ({ record: rec(host, 1), hidden: false }));
  Object.assign(s.env.json, { forced: false, settings: { view_width: 1600, settle_ms: 7, page_timeout_ms: 90000, busy_cpu_pct: "5" } });
  s.env.idle = "idle";
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => posts(s, "/api/lab/samples").length);
  assert.equal(s.env.did.find((d) => d[2] === "Emulation.setDeviceMetricsOverride")[3].width, 1600);
  const S = s.lab.settings(s.store.lab_settings);
  assert.deepEqual([S.view_width, S.view_height, S.page_timeout_ms, S.busy_cpu_pct], [1600, 800, 25000, 60]);
});

test("a test tab the browser brought back after a crash is closed, and nobody else's group is", async () => {
  const T = require("../lib/testtab.js");
  const R = require("../lib/record.js");
  const sweep = async (tabs) => {
    const removed = [];
    const c = {
      tabGroups: { query: async () => [{ id: 1 }] },
      tabs: { query: async () => tabs.map((_u, i) => ({ id: i })), ungroup: async () => {}, remove: async (id) => removed.push(id) },
      debugger: { getTargets: async () => tabs.map((url, tabId) => ({ tabId, url })), detach: async () => { throw new Error("not attached"); } },
    };
    return [await T.sweep(c, (h) => R.isAllowed(h, ["reddit.com"])), removed.length];
  };
  assert.deepEqual(await sweep(["about:blank"]), [true, 1]);
  assert.deepEqual(await sweep(["https://www.reddit.com/"]), [true, 1]);
  assert.deepEqual(await sweep(["https://my.notes/"]), [false, 0]);
  assert.deepEqual(await sweep(["about:blank", "https://www.reddit.com/"]), [false, 0]);

  const s = sandbox();
  let swept = 0;
  s.chrome.tabGroups = { query: async () => { swept += 1; return []; } };
  Object.assign(s.store, { upload: { server: "http://pb.lan:8000", token: "t" }, lab: { enabled: true, device: "PC" } });
  s.env.json = { open: false };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await s.settle();
  assert.equal(swept, 0, "it looks only after a round that never closed its tab");
  s.store.lab_tab_left = true;
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => swept);
});

/** One round for test window 4, with ``answer`` added to PathBrain's; resolves to its loads. */
async function round(s, answer) {
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.idle = "locked";
  s.env.json = Object.assign({ open: true, window_id: 4, sites: ["reddit.com", "wikipedia.org", "youtube.com"], loads_per_site: 2 }, answer);
  s.listeners.alarm({ name: "pathbrain-lab" });
  const post = () => s.calls.find((c) => c.url.endsWith("/api/lab/samples"));
  await until(post);
  return JSON.parse(post().init.body).records;
}
const went = (s) => s.env.pageLog.filter(([what, , , url]) => what === "go" && url !== "about:blank");

test("the test tab is opened during the pause after a firewall change, and no page before it is over", async () => {
  const s = sandbox();
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  const began = Date.now();
  await round(s, { wait_ms: 900, loads_per_site: 1 });
  const attached = s.env.pageLog.find(([what]) => what === "attach");
  assert.ok(attached[2] - began < 500, "the tab is ready early");
  assert.ok(went(s)[0][2] - began >= 890, "the first page is not");
});

test("staggered loading gives every site a tab of its own, says so on each load, and closes them all", async () => {
  const s = sandbox();
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  const records = await round(s, { stagger_ms: 60 });
  assert.deepEqual(records.map((r) => [r.host, r.way]), ["reddit.com", "wikipedia.org", "youtube.com", "reddit.com", "wikipedia.org", "youtube.com"].map((h) => [h, "staggered"]));
  const [a, b, c] = went(s);
  assert.ok(b[2] - a[2] >= 55 && c[2] - b[2] >= 55, "each starts after the one before");
  assert.equal(new Set(went(s).map((g) => g[1])).size, 3);
  await s.settle();
  assert.equal(s.env.pageLog.filter(([what]) => what === "remove").length, 3);
});

test("a page is left once it is quiet, and one that can't say gets the whole wait", async () => {
  for (const [quiet, least, most] of [[true, 0, 700], [false, 780, 3000]]) {
    const s = sandbox();
    s.env.quiet = quiet;
    withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
    s.lab.SETTINGS.settle_ms = [3000, 0, 20000];
    await round(s, { sites: ["reddit.com"], loads_per_site: 1, settings: { settle_ms: 800, quiet_ms: 500 } });
    const [page, left] = s.env.pageLog.filter(([what]) => what === "go").slice(-2);
    assert.ok(left[2] - page[2] >= least && left[2] - page[2] < most, `${quiet}: ${left[2] - page[2]} ms`);
  }
});

test("without its updater, taken away by a virus scanner, the extension still starts, asks for work and says it can't update", async () => {
  const s = sandbox({ missing: ["lib/update.js"] });
  Object.assign(s.store, { upload: { server: "http://pb:8000", token: "t" }, lab: { enabled: true, device: "PC" }, sites: ["reddit.com"],
    update_status: { at: new Date().toISOString(), version: "0.9.9", message: "Not updated", state: "failed" } });
  s.env.json = { open: false, extension_update: "0.9.9" };
  s.listeners.alarm({ name: "pathbrain-lab" });
  await s.settle();
  const ask = s.calls.find((c) => c.url.includes("/api/lab/window"));
  assert.match(ask.url, /updates=none/);
  assert.equal(s.env.reloads, 0);
  s.send({ type: "pb-update-now" });
  await s.settle();
  assert.match(s.store.update_status.message, /updater file is missing/);
});
