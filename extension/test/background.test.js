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
  const env = { cpu: 0.1, idle: "active", badge: "", json: {} };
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
    runtime: { id: "me", getManifest: () => ({ version: "0" }), onMessage: on("message"), onInstalled: on("installed"), onStartup: on("startup"), openOptionsPage() {} },
    storage: { local: { get, set: async (o) => Object.assign(store, JSON.parse(JSON.stringify(o))), remove: async () => {} }, onChanged: on("changed") },
    permissions: { contains: async () => granted, onAdded: on("padded"), onRemoved: on("premoved") },
    scripting: {
      unregisterContentScripts: async ({ ids }) => { await tick(); for (const i of ids) if (!scripts.delete(i)) throw new Error("no such id"); },
      registerContentScripts: async ([s]) => { await tick(); if (scripts.has(s.id)) throw new Error("Duplicate script ID"); scripts.add(s.id); },
    },
    alarms: { get: async (n) => alarms[n], create: (n, o) => { alarms[n] = o; }, onAlarm: on("alarm") },
    tabs: { onRemoved: on("tabgone") },
    action: { setBadgeText: async ({ text }) => { env.badge = text; } },
  };
  // The next ask, 5 s away, must not keep the test process alive.
  const later = (fn, ms) => { const t = setTimeout(fn, ms); if (ms >= 5000) t.unref(); return t; };
  const ctx = {
    chrome, URL, URLSearchParams, AbortController, AbortSignal, setTimeout: later, clearTimeout, setInterval, clearInterval, console: { log() { throw new Error("logged"); } },
    fetch: async (url, init) => { calls.push({ url, init }); if (status === 0) throw new Error("down"); return { status, ok: status === 200, json: async () => env.json }; },
  };
  ctx.navigator = { onLine: true };
  ctx.self = { addEventListener() {} };
  ctx.globalThis = ctx;
  ctx.importScripts = (...files) => { for (const f of files) vm.runInContext(fs.readFileSync(path.join(DIR, f), "utf8"), ctx); };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(DIR, "background.js"), "utf8"), ctx);
  const send = (msg) => listeners.message(msg, { id: "me" });
  const settle = () => new Promise((r) => setTimeout(r, 30));
  return { chrome, lab: ctx.PathBrainLab, env, store, calls, send, settle, listeners, alarms, scripts, answer: (code) => { status = code; } };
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
function withPages(s, page, kind = () => ({ frame_ms: 17, status: 200, blocked: false, sign_in: false })) {
  const c = s.chrome;
  let at = null;
  c.windows = { create: async (o) => { s.env.opened = o; return { id: 1, tabs: [{ id: 5 }] }; }, remove: async () => { s.env.closed = true; } };
  c.tabs = {
    onRemoved: c.tabs.onRemoved,
    onUpdated: { addListener: (fn) => { c.done = fn; }, removeListener() {} },
    sendMessage: async () => { const k = kind(at); if (!k) throw new Error("no receiver"); return k; },
    update: async (_id, { url }) => {
      if (at && kind(at)) s.listeners.message(Object.assign({ type: "pb-record" }, page(at)), { id: "me", tab: { id: 5 } });
      at = url.startsWith("https") ? new URL(url).hostname : null;
      setTimeout(() => c.done(5, { status: "complete" }), 1);
    },
  };
  s.lab.SETTLE_MS = 1;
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
  s.lab.LOCK_SECOND_PASS_MS = 50;
  withPages(s, (host) => ({ record: rec(host, 1), hidden: false }));
  s.send({ type: "pb-lock-test" });
  await until(() => s.store.lab_lock_test && s.store.lab_lock_test.lines.length === 2);
  assert.match(s.store.lab_lock_test.lines[0], /^Just locked: 3 of 3 pages timed, one load each\. A frame every 17 ms/);
  assert.match(s.store.lab_lock_test.lines[1], /^Locked for a while: 3 of 3/);
  assert.equal(s.calls.length, 0);
});

test("the lock test counts nothing if the computer is never locked", async () => {
  const s = sandbox();
  s.lab.LOCK_WAIT_MS = 10;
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
    if (to.url.includes("reddit")) s.listeners.message({ type: "pb-record", record: rec("www.reddit.com", 1), hidden: false, frame_ms: null }, { id: "me", tab: { id: 5 } });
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
