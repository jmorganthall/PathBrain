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

function sandbox({ status = 200, granted = true } = {}) {
  const alarms = {};
  const env = { idle: "active", badge: "", json: {}, pages: [], reloads: 0, session: {} };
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
  const chrome = {
    idle: { queryState: async () => env.idle, setDetectionInterval() {}, onStateChanged: on("idle") },
    runtime: { id: "me", getManifest: () => ({ version: "0" }), onMessage: on("message"), onInstalled: on("installed"), onStartup: on("startup"), openOptionsPage() {}, reload: () => { env.reloads += 1; } },
    storage: { local: { get, set: async (o) => Object.assign(store, JSON.parse(JSON.stringify(o))), remove: async () => {} },
      session: { get: async (q) => Object.assign({}, q, env.session), set: async (o) => { Object.assign(env.session, o); } }, onChanged: on("changed") },
    permissions: { contains: async () => granted, onAdded: on("padded"), onRemoved: on("premoved") },
    scripting: {
      unregisterContentScripts: async ({ ids }) => { await tick(); for (const i of ids) if (!scripts.delete(i)) throw new Error("no such id"); },
      registerContentScripts: async ([s]) => { await tick(); if (scripts.has(s.id)) throw new Error("Duplicate script ID"); scripts.add(s.id); },
    },
    alarms: { get: async (n) => alarms[n], create: (n, o) => { alarms[n] = o; }, onAlarm: on("alarm") },
    tabs: { onRemoved: on("tabgone") },
    power: { requestKeepAwake: (level) => { env.awake = level; }, releaseKeepAwake: () => { env.awake = null; } },
    debugger: { onEvent: on("inspected") },
    action: { setBadgeText: async ({ text }) => { env.badge = text; } },
  };
  // The next ask, 5 s away, must not keep the test process alive.
  const later = (fn, ms) => { const t = setTimeout(fn, ms); if (ms >= 5000) t.unref(); return t; };
  const ctx = {
    chrome, URL, URLSearchParams, AbortController, AbortSignal, setTimeout: later, clearTimeout, setInterval, clearInterval, performance, console: { log() { throw new Error("logged"); } },
    fetch: async (url, init) => { calls.push({ url, init }); if (status === 0) throw new Error("down"); return { status, ok: status === 200, json: async () => env.json }; },
  };
  ctx.globalThis = ctx;
  ctx.self = { clients: { matchAll: async () => env.pages } };
  ctx.importScripts = (...files) => { for (const f of files) vm.runInContext(fs.readFileSync(path.join(DIR, f), "utf8"), ctx); };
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
  s.listeners.installed();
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
  assert.match(s.store.lab_run.message, /address and token/);
});

/** A sandbox whose lab window "loads" pages: leaving each one sends the message ``page`` returns. */
function withPages(s, page) {
  const c = s.chrome;
  let at = null;
  c.windows = { create: async (o) => { s.env.opened = o; return { id: 1, tabs: [{ id: 5 }] }; }, remove: async () => { s.env.closed = true; } };
  const did = s.env.did = [];
  const note = (name, answer) => async (...args) => { did.push([name, ...args]); return answer; };
  c.windows.getLastFocused = async () => ({ id: 1 });
  c.tabGroups = { query: async () => [], update: note("group look") };
  Object.assign(c.debugger, { attach: note("attach"), detach: note("detach"), sendCommand: note("command") });
  c.tabs = {
    create: note("tab", { id: 5, windowId: 1 }), group: note("group", 9), ungroup: note("ungroup"), remove: note("remove"),
    onRemoved: c.tabs.onRemoved,
    onUpdated: { addListener: (fn) => { c.done = fn; }, removeListener() {} },
    sendMessage: async () => 17,
    update: async (_id, { url }) => {
      if (!url) return; // muting it
      if (at) s.listeners.message(Object.assign({ type: "pb-record" }, page(at)), { id: "me", tab: { id: 5 } });
      at = url.startsWith("https") ? new URL(url).hostname : null;
      setTimeout(() => c.done(5, { status: "complete" }), 1);
    },
  };
  s.lab.SETTLE_MS = 1;
  s.store.sites = ["reddit.com", "wikipedia.org", "youtube.com"];
}
const until = async (ok) => { for (let i = 0; i < 400 && !ok(); i++) await new Promise((r) => setTimeout(r, 20)); };

test("a page hidden at any point, or drawn too slowly, never reaches PathBrain", async () => {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.idle = "locked";
  s.env.json = { open: true, window_id: 4, sites: ["reddit.com", "wikipedia.org", "youtube.com"], loads_per_site: 1 };
  withPages(s, (host) => ({ record: rec(host, 1), hidden: host === "reddit.com", frame_ms: host === "youtube.com" ? 100 : 17 }));
  s.listeners.alarm({ name: "pathbrain-lab" });
  const post = () => s.calls.find((c) => c.url.endsWith("/api/lab/samples"));
  await until(post);
  assert.deepEqual(JSON.parse(post().init.body).records.map((r) => r.host), ["wikipedia.org"]);
  await s.settle();
  assert.match(s.store.lab_status.message, /Measured 1 page load.*2 dropped/);
});

test("the lock test measures just after the lock and again later, and never asks PathBrain", async () => {
  const s = sandbox();
  s.env.idle = "locked";
  s.lab.LOCK_SECOND_PASS_MS = 50;
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false, frame_ms: 17 }));
  s.send({ type: "pb-lock-test" });
  await until(() => s.store.lab_lock_test && s.store.lab_lock_test.lines.length === 6);
  const lines = s.store.lab_lock_test.lines;
  assert.match(lines[0], /^Just locked, window of its own \(today's way\): 3 of 3 pages timed\. reddit\.com FCP 2 ms/);
  assert.match(lines[1], /^Just locked, plain background tab: 3 of 3 pages timed\. reddit\.com FCP 2 ms, LCP 3 ms/);
  assert.match(lines[2], /^Just locked, background tab with developer tools: 3 of 3/);
  assert.match(lines[3], /^Locked for a while, window/);
  assert.equal(s.env.did.filter(([what]) => what === "attach").length, 2, "developer tools only in their own part");
  assert.ok(s.env.did.filter(([what]) => what === "tab").every(([, o]) => o.active === false), "never the tab in front");
  await s.settle();
  assert.equal(s.env.awake, null);
  assert.equal(s.calls.length, 0);
});

test("the lock test counts nothing if the computer is never locked", async () => {
  const s = sandbox();
  s.lab.LOCK_WAIT_MS = 10;
  s.send({ type: "pb-lock-test" });
  await until(() => /wasn't locked/.test(JSON.stringify(s.store.lab_lock_test || {})));
  assert.match(s.store.lab_lock_test.lines[0], /nothing was tested/);
});

/** A PC in use, asked by PathBrain for a forced round. */
function forced(page) {
  const s = sandbox();
  s.store.upload = { server: "http://pb.lan:8000", token: "t" };
  s.store.lab = { enabled: true, device: "PC" };
  s.env.idle = "active";
  s.env.json = { open: true, window_id: 4, forced: true, sites: ["reddit.com", "wikipedia.org"], loads_per_site: 1 };
  s.lab.FORCED_ASK_MS = 10;
  withPages(s, page);
  return s;
}
const posts = (s, end) => s.calls.filter((c) => c.url.endsWith(end) && c.init.method === "POST");

test("a forced round runs while the PC is in use, in front, and leaves out a page someone touched", async () => {
  const s = forced((host) => ({ record: rec(host, 1), hidden: false, touched: host === "reddit.com", frame_ms: 17 }));
  s.listeners.alarm({ name: "pathbrain-lab" });
  await until(() => posts(s, "/api/lab/samples").length);
  assert.equal(s.env.opened.focused, true);
  assert.deepEqual(JSON.parse(posts(s, "/api/lab/samples")[0].init.body).records.map((r) => r.host), ["wikipedia.org"]);
  assert.ok(s.calls.some((c) => /can_force=true/.test(c.url)));
  assert.ok(s.calls.some((c) => /measuring=4&page=[12]&pages=2/.test(c.url)), "says how far it is");
  await s.settle();
  assert.equal(s.store.lab_forced.on, false);
  assert.equal(posts(s, "/force/stop").length, 0, "closing its own window is not a Stop");
});

for (const [how, act, told] of [
  ["closing its window", (s) => s.listeners.tabgone(5), 1],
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
    s.chrome.tabs.update = async (id, to) => { pageAt.push([to.url, posts(s, "/api/lab/load").length]); return update(id, to); };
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

test("the lock test says why a load is missing, and one way failing doesn't stop the others", async () => {
  const L = require("../lib/lab.js");
  const load = (o, more) => ({ site: "a.com", slept: false, got: Object.assign({ record: rec("a.com", 1), hidden: false, frame_ms: 17 }, o), ...more });
  assert.equal(L.whyMissing(load({})), null);
  assert.match(L.whyMissing(load({ hidden: true })), /hidden/);
  assert.match(L.whyMissing(load({ frame_ms: 100 })), /every 100 ms/);
  assert.match(L.whyMissing(load({ frame_ms: null })), /wasn't being drawn/);
  assert.match(L.whyMissing(load({}, { slept: true })), /slept/);
  assert.match(L.whyMissing({ site: "a.com", slept: false, got: null }), /never arrived/);

  const s = sandbox();
  s.env.idle = "locked";
  s.lab.LOCK_SECOND_PASS_MS = 50;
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
  assert.match(lines[1], /0 of 3 pages timed\. Missing: reddit\.com \(the browser treated the page as hidden\)/);
  assert.match(lines[2], /developer tools: failed\. Cannot attach/);
  assert.match(lines[3], /^Locked for a while/);
  assert.equal(s.calls.filter((c) => /samples/.test(c.url)).length, 0, "nothing counts as a measurement");
});
