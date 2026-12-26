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
  const env = { idle: "active", badge: "", json: {} };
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
    runtime: { id: "me", getManifest: () => ({ version: "0" }), onMessage: on("message"), onInstalled: on("installed"), onStartup: on("startup"), openOptionsPage() {} },
    storage: { local: { get, set: async (o) => Object.assign(store, JSON.parse(JSON.stringify(o))), remove: async () => {} }, onChanged: on("changed") },
    permissions: { contains: async () => granted, onAdded: on("padded"), onRemoved: on("premoved") },
    scripting: {
      unregisterContentScripts: async ({ ids }) => { await tick(); for (const i of ids) if (!scripts.delete(i)) throw new Error("no such id"); },
      registerContentScripts: async ([s]) => { await tick(); if (scripts.has(s.id)) throw new Error("Duplicate script ID"); scripts.add(s.id); },
    },
    alarms: { get: async (n) => alarms[n], create: (n, o) => { alarms[n] = o; }, onAlarm: on("alarm") },
    action: { setBadgeText: async ({ text }) => { env.badge = text; } },
  };
  const ctx = {
    chrome, URL, URLSearchParams, AbortController, AbortSignal, setTimeout, clearTimeout, console: { log() { throw new Error("logged"); } },
    fetch: async (url, init) => { calls.push({ url, init }); if (status === 0) throw new Error("down"); return { status, ok: status === 200, json: async () => env.json }; },
  };
  ctx.globalThis = ctx;
  ctx.importScripts = (...files) => { for (const f of files) vm.runInContext(fs.readFileSync(path.join(DIR, f), "utf8"), ctx); };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(DIR, "background.js"), "utf8"), ctx);
  const send = (msg) => listeners.message(msg, { id: "me" });
  const settle = () => new Promise((r) => setTimeout(r, 30));
  return { env, store, calls, send, settle, listeners, alarms, scripts, answer: (code) => { status = code; } };
}

const rec = (host, i) => ({ v: 1, host, recorded_at: new Date(i * 1000).toISOString(), nav_type: "navigate",
  ttfb_ms: 1, fcp_ms: 2, lcp_ms: 3, cls: 0, long_tasks: { count: 0, total_ms: 0, blocking_ms: 0, window_ms: 10000 },
  hidden_before_paint: false });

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
