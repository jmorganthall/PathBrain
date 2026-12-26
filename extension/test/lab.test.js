"use strict";
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert");
const L = require("../lib/lab.js");

test("a round loads every site, then every site again", () => {
  assert.deepStrictEqual(L.roundPlan(["a.com", "b.org"], 2),
    ["https://a.com/", "https://b.org/", "https://a.com/", "https://b.org/"]);
});

test("a round refuses anything that isn't a bare hostname, and is capped", () => {
  assert.deepStrictEqual(L.roundPlan(["https://x.com/a", "ok.com", "x.com/../y"], 1), ["https://ok.com/"]);
  const many = Array.from({ length: 100 }, (_, i) => `s${i}.com`);
  assert.strictEqual(L.roundPlan(many, 10).length, L.MAX_LOADS);
});

test("a round runs only when idle, on a window not yet measured", () => {
  const win = { open: true, window_id: 7 };
  assert.strictEqual(L.shouldRun({ labEnabled: true, idleState: "idle", window: win, lastWindowId: 6 }), true);
  assert.strictEqual(L.shouldRun({ labEnabled: true, idleState: "locked", window: win, lastWindowId: null }), true);
  assert.strictEqual(L.shouldRun({ labEnabled: true, idleState: "active", window: win, lastWindowId: 6 }), false);
  assert.strictEqual(L.shouldRun({ labEnabled: true, idleState: "idle", window: win, lastWindowId: 7 }), false);
  assert.strictEqual(L.shouldRun({ labEnabled: false, idleState: "idle", window: win, lastWindowId: 6 }), false);
  assert.strictEqual(L.shouldRun({ labEnabled: true, idleState: "idle", window: { open: false }, lastWindowId: 6 }), false);
});

test("the upload body names the window and the device, and nothing else", () => {
  assert.deepStrictEqual(L.batchBody(7, "  JM-HPDT ", [{ v: 1 }]), { window_id: 7, device: "JM-HPDT", records: [{ v: 1 }] });
  assert.strictEqual(L.batchBody(7, "   ", []).device, null);
});

test("requests carry the bearer token and never cookies", () => {
  const get = L.authInit(" t0k ", "GET");
  assert.strictEqual(get.headers.Authorization, "Bearer t0k");
  assert.strictEqual(get.credentials, "omit");
  assert.strictEqual(get.body, undefined);
  const post = L.authInit("t", "POST", { a: 1 });
  assert.strictEqual(post.headers["Content-Type"], "application/json");
  assert.strictEqual(post.body, '{"a":1}');
});

test("the ask says who is asking and leaves out what it doesn't know", () => {
  assert.strictEqual(L.windowUrl("http://pb:8000"), "http://pb:8000/api/lab/window");
  assert.strictEqual(L.windowUrl("http://pb:8000", { device: "My PC", idle: "idle", measuring: undefined }),
    "http://pb:8000/api/lab/window?device=My+PC&idle=idle");
});

test("a round is kept only when another try could work", () => {
  for (const s of [0, 401, 403, 404, 500, 503]) assert.strictEqual(L.roundSettled(s), false, String(s));
  for (const s of [200, 413, 422]) assert.strictEqual(L.roundSettled(s), true, String(s));
});

test("the popup says what is missing on a computer that can't test", () => {
  const upload = { server: "http://pb.lan:8000", token: "t" };
  const lab = { enabled: true, device: "PC" };
  assert.equal(L.setupProblem({ upload, lab, allowed: true }), null);
  assert.match(L.setupProblem({ upload: null, lab: null, allowed: false }), /press Connect this browser/);
  assert.match(L.setupProblem({ upload: { server: upload.server, token: "" }, lab, allowed: true }), /press Connect this browser/);
  assert.match(L.setupProblem({ upload, lab, allowed: false }), /isn't allowed/);
  assert.match(L.setupProblem({ upload, lab: null, allowed: true }), /Lab mode is off/);
  assert.match(L.setupProblem({ upload, lab: { enabled: true, device: " " }, allowed: true }), /no name/);
});

test("PathBrain and the extension agree on every number, its usual value and its limits", () => {
  const python = fs.readFileSync(path.join(__dirname, "../../backend/pathbrain/domain/lab.py"), "utf8");
  const theirs = Object.fromEntries(Array.from(python.split("class PageSettings")[1].split("\nclass ")[0]
    .matchAll(/^    (\w+): int = Field\(default=(\d+), ge=(\d+), le=(\d+)\)/gm), (m) => [m[1], m.slice(2).map(Number)]));
  assert.deepEqual(theirs, L.SETTINGS);
});
