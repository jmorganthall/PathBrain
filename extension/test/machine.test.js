// The report that lets PathBrain pick the best PC: what it holds, and that a part this
// computer can't give is left out rather than guessed.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const M = require("../lib/machine.js");

const clock = () => performance.now();
const pause = () => Promise.resolve();
const system = { cpu: { getInfo: async () => ({ modelName: " Fast CPU ", numOfProcessors: 24 }) },
  memory: { getInfo: async () => ({ capacity: 80 * 1024 ** 3 }) } };

test("a report holds the specs, the speed check and the connection to PathBrain", async () => {
  const asked = [];
  const ask = async (path) => { asked.push(path); return { ok: true, arrayBuffer: async () => new ArrayBuffer(1000) }; };
  const r = await M.report({ system, ask, now: clock, pause, device: "PC", version: "1" });
  assert.equal(r.cpu, "Fast CPU");
  assert.equal(r.cores, 24);
  assert.equal(r.memory_bytes, 80 * 1024 ** 3);
  assert.equal(r.check, M.CHECK);
  assert.ok(r.speed.length > 1 && r.speed.every((v) => v > 0));
  assert.equal(r.request_ms.length, 30, "the first one only opens the connection");
  assert.equal(r.download_bytes, 1000);
  assert.deepEqual([...new Set(asked)], [M.PING_PATH, M.DOWNLOAD_PATH], "nothing but PathBrain is contacted");
});

test("what can't be read is left out, never guessed", async () => {
  const r = await M.report({ system: undefined, ask: async () => ({ ok: false }), now: clock, pause, device: "", version: "1" });
  assert.deepEqual([r.device, r.cpu, r.cores, r.memory_bytes, r.request_ms.length], [null, null, null, null, 0]);
  assert.equal("download_ms" in r, false);
});
