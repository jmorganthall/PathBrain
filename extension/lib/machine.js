/*
 * PathBrain Field Recorder — what this computer is, for PathBrain to pick the best test PC
 * (tested in test/machine.test.js).
 *
 * Runs only when PathBrain asks: nobody is using this computer and nothing is being measured.
 * Everything goes to and comes from PathBrain itself, so none of it uses the internet line.
 */
(function (root) {
  "use strict";

  const PING_PATH = "/api/lab/ping";
  const DOWNLOAD_PATH = "/api/lab/download";
  const MACHINE_PATH = "/api/lab/machine";
  /** Which speed check this is (`pc_rank.CHECK`). Raise it when ``work`` changes. */
  const CHECK = 1;
  const SLICES = 6;
  const SLICE_MS = 60;
  const REQUESTS = 30;

  /** One unit of work of the kinds a page load is made of: parsing, objects, text, sorting. */
  function work(seed) {
    const rows = [];
    for (let i = 0; i < 120; i++) rows.push({ id: (i * 7919 + seed) % 1009, name: "item " + i, tags: ["a" + (i % 7), "b" + (i % 5)] });
    const back = JSON.parse(JSON.stringify(rows));
    back.sort((a, b) => a.id - b.id || (a.name < b.name ? -1 : 1));
    const seen = new Map();
    for (const r of back) seen.set(r.tags[0], (seen.get(r.tags[0]) || 0) + r.name.replace(/[aeiou]/g, "").length);
    let sum = 0;
    for (const v of seen.values()) sum += v;
    return sum;
  }

  /** Units of work a second, once per slice. The first slice warms up and is left out. */
  async function speed(now, pause) {
    const out = [];
    let keep = 0;
    for (let s = 0; s <= SLICES; s++) {
      const start = now();
      let n = 0;
      while (now() - start < SLICE_MS) { keep += work(n); n += 1; }
      if (s > 0) out.push((n * 1000) / (now() - start));
      // eslint-disable-next-line no-await-in-loop
      await pause(5);
    }
    return keep > 0 ? out : [];
  }

  /** Time ``REQUESTS`` small requests, one after another; the first opens the connection. */
  async function requests(ask, now) {
    const out = [];
    for (let i = 0; i <= REQUESTS; i++) {
      const start = now();
      // eslint-disable-next-line no-await-in-loop
      const res = await ask(PING_PATH);
      if (!res.ok) return [];
      if (i > 0) out.push(now() - start);
    }
    return out;
  }

  async function download(ask, now) {
    const start = now();
    const res = await ask(DOWNLOAD_PATH);
    if (!res.ok) return {};
    const { byteLength } = await res.arrayBuffer();
    return { download_bytes: byteLength, download_ms: now() - start };
  }

  /** ``system``: chrome.system. What a browser can't say stays null; it is never guessed. */
  async function specs(system) {
    const out = { cpu: null, cores: null, memory_bytes: null };
    try {
      const cpu = await system.cpu.getInfo();
      out.cpu = String(cpu.modelName || "").trim().slice(0, 200) || null;
      out.cores = cpu.numOfProcessors || null;
    } catch (_e) { /* this browser doesn't offer it */ }
    try {
      out.memory_bytes = (await system.memory.getInfo()).capacity || null;
    } catch (_e) { /* the same */ }
    return out;
  }

  /** Everything, one part at a time so none disturbs another. */
  async function report({ system, ask, now, pause, device, version }) {
    const about = await specs(system);
    // A part that fails is left out; the rest still ranks this computer.
    const request_ms = await requests(ask, now).catch(() => []);
    const moved = await download(ask, now).catch(() => ({}));
    return Object.assign({ device: device || null, extension_version: version, check: CHECK,
      speed: await speed(now, pause), request_ms }, about, moved);
  }

  const api = { PING_PATH, DOWNLOAD_PATH, MACHINE_PATH, CHECK, work, speed, requests, download, specs, report };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainMachine = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
