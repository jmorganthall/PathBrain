// node --test test/*.test.js  (no dependencies)
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const F = require("../lib/fill.js");
const R = require("../lib/record.js");

const shot = (t, looks) => ({ t, looks });

test("each sample becomes the share of the final view already in place", () => {
  const fill = F.summarize([shot(50, [0, 0, 0, 0]), shot(150, [7, 0, 0, 0]), shot(250, [7, 0, 0, 0]),
    shot(350, [7, 8, 5, 0]), shot(450, [7, 8, 9, 0])], "left", 1.234);
  // The fourth point is empty at the end, so it is left out; 5 was a placeholder, not the end look.
  assert.deepEqual(fill.samples, [[50, 0], [150, 0.3333], [350, 0.6667], [450, 1]]);
  assert.equal(fill.points, 3);
  assert.equal(fill.taken, 5);
  assert.equal(fill.end_ms, 450);
});

test("the last sample is kept even when nothing changed, to say how long the page was watched", () => {
  const fill = F.summarize([shot(50, [3]), shot(150, [3]), shot(950, [3])], "window", 0);
  assert.deepEqual(fill.samples, [[50, 1], [950, 1]]);
});

test("nothing sampled, or an empty final view, is no measurement", () => {
  assert.equal(F.summarize([], "left", 0), null);
  assert.equal(F.summarize([shot(50, [4]), shot(150, [0])], "left", 0), null);
});

test("a page that is slow to look at is looked at less, then not at all", () => {
  assert.equal(F.nextWait(2, 0), 100);
  assert.equal(F.nextWait(20, 0), 380, "sampling stays within a twentieth of the page's time");
  assert.equal(F.nextWait(F.TOO_SLOW_MS + 1, 0), (F.TOO_SLOW_MS + 1) * 19, "one hiccup is forgiven");
  assert.equal(F.nextWait(F.TOO_SLOW_MS + 1, 1), null);
});

/** Runs the real content script against a page that has just loaded. */
function page() {
  const listeners = {};
  const sent = [];
  let storageReads = 0;
  const add = (t, fn) => { (listeners[t] = listeners[t] || []).push(fn); };
  const ctx = {
    URL, Date, addEventListener: add, removeEventListener() {}, requestAnimationFrame() {}, setTimeout() {},
    location: { href: "https://www.reddit.com/r/secret?q=1" },
    document: { visibilityState: "visible", addEventListener: add },
    performance: { now: () => 1, timeOrigin: Date.UTC(2026, 11, 26, 12), getEntriesByType: () => [
      { type: "navigate", responseStart: 80, responseEnd: 120, loadEventEnd: 900 }] },
    PerformanceObserver: class {
      constructor(cb) { this.cb = cb; }
      observe({ type }) {
        if (type === "resource") this.cb({ getEntries: () => [{ name: "https://x/secret.js", responseEnd: 300.04, transferSize: 10 }] });
      }
    },
    chrome: {
      storage: { local: { get(_q, cb) { storageReads += 1; cb({ sites: ["reddit.com"] }); } } },
      runtime: { sendMessage: (m) => sent.push(m), onMessage: { addListener() {} } },
    },
  };
  ctx.window = ctx; ctx.top = ctx; ctx.globalThis = ctx;
  vm.createContext(ctx);
  for (const f of ["lib/record.js", "lib/fill.js", "content.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "..", f), "utf8"), ctx);
  }
  return { sent, reads: () => storageReads, fire: (t) => listeners[t].forEach((fn) => fn()) };
}

test("the record is handed over while the page is being left, with nothing to wait for", () => {
  const p = page();
  const readsBefore = p.reads();
  p.fire("pagehide");
  assert.equal(p.reads(), readsBefore, "a storage read here never comes back: the page is gone");
  assert.equal(p.sent.length, 1);
  const rec = JSON.parse(JSON.stringify(p.sent[0].record));
  assert.equal(R.isValidRecord(rec, ["reddit.com"]), true);
  assert.equal(rec.started_at, "2026-12-26T12:00:00.000Z");
  assert.deepEqual(rec.resources, { items: [[300, 10]], dropped: 0 });
  assert.equal(rec.load_event_ms, 900);
  assert.ok(!JSON.stringify(rec).includes("secret"));
  p.fire("pagehide");
  assert.equal(p.sent.length, 1, "one record per load");
});
