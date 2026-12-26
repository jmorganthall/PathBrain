/*
 * PathBrain Field Recorder — installing a new version over this one (tested in test/update.test.js).
 *
 * An unpacked extension is a folder on this computer. Its owner lets it write to that folder once
 * (options page); from then on it can fetch the version PathBrain ships, write it there and reload.
 * PathBrain is plain http, so nothing it sends is trusted: every file must equal the one in the
 * project's main branch on GitHub, asked over https. Everything is checked before anything is
 * written, and the old version is kept in ``previous/``.
 */
(function (root) {
  "use strict";

  const FILES_PATH = "/api/lab/extension/files";
  const PREVIOUS = "previous";
  /** Where the only code this extension may become is published. */
  const REPO = "jmorganthall/PathBrain";
  /** After a failed try, wait this long before trying the same version again by itself. */
  const RETRY_MS = 30 * 60000;
  /** Written to find out whether a chosen folder is the one this extension runs from. */
  const CHECK_FILE = "folder-check.js";

  /** Is version ``a`` later than ``b``? Compared number by number, as browsers do. */
  function newer(a, b) {
    const x = String(a).split(".").map(Number);
    const y = String(b).split(".").map(Number);
    if (x.concat(y).some((n) => !Number.isInteger(n))) return false;
    for (let i = 0; i < Math.max(x.length, y.length); i++) {
      if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
    }
    return false;
  }

  /** Only plain names, at most one folder deep, and never into the kept copy. */
  function safePath(path) {
    return /^([a-z0-9_-]+\/)?[a-z0-9_-]+\.(js|json|html|css|md)$/i.test(path) && !path.startsWith(PREVIOUS + "/");
  }

  /** Why this package must not be installed over ``current`` (this version's manifest), or null. */
  function problem(pkg, current) {
    if (!pkg || !Array.isArray(pkg.files) || !pkg.files.length) return "PathBrain sent no files.";
    for (const f of pkg.files) {
      if (typeof f.path !== "string" || typeof f.text !== "string" || !safePath(f.path)) return "PathBrain sent a file that doesn't belong in the extension.";
    }
    const names = new Set(pkg.files.map((f) => f.path));
    if (names.size !== pkg.files.length) return "PathBrain sent the same file twice.";
    let manifest;
    try { manifest = JSON.parse(pkg.files.find((f) => f.path === "manifest.json").text); } catch (_e) { return "The new version has no readable manifest."; }
    if (manifest.key !== current.key) return "The new files belong to a different extension.";
    if (manifest.version !== pkg.version || !newer(manifest.version, current.version)) return "It isn't a newer version.";
    if (!manifest.background || !names.has(manifest.background.service_worker)) return "The new version is incomplete.";
    return null;
  }

  /**
   * Throws unless every file is exactly what GitHub has at the package's commit, and that commit is on
   * the main branch. The second half matters: GitHub also serves commits from anyone's fork or branch
   * under this project's address.
   */
  async function genuine(pkg, get) {
    if (!/^[0-9a-f]{40}$/.test(pkg.commit || "")) throw new Error("PathBrain didn't say which published version this is.");
    const ask = async (url) => {
      let res;
      try { res = await get(url); } catch (_e) { throw new Error("couldn't reach GitHub to check it."); }
      if (!res.ok) throw new Error(`GitHub answered ${res.status} when asked to check it.`);
      return res;
    };
    const base = await (await ask(`https://api.github.com/repos/${REPO}/compare/${pkg.commit}...main?per_page=1&page=2`)).json();
    if (base.status !== "identical" && base.status !== "ahead") throw new Error("this version isn't on the project's main branch.");
    await Promise.all(pkg.files.map(async (f) => {
      const published = await (await ask(`https://raw.githubusercontent.com/${REPO}/${pkg.commit}/extension/${f.path}`)).text();
      if (published !== f.text) throw new Error(`${f.path} isn't the published one, so it was refused.`);
    }));
  }

  async function fileAt(dir, path, create) {
    const parts = path.split("/");
    let at = dir;
    // eslint-disable-next-line no-await-in-loop
    for (const p of parts.slice(0, -1)) at = await at.getDirectoryHandle(p, { create });
    return at.getFileHandle(parts[parts.length - 1], { create });
  }
  async function read(dir, path) {
    try { return await (await (await fileAt(dir, path, false)).getFile()).text(); } catch (e) {
      if (e.name === "NotFoundError") return null;
      throw e;
    }
  }
  async function write(dir, path, text) {
    const out = await (await fileAt(dir, path, true)).createWritable();
    await out.write(text);
    await out.close();
  }

  /** This version's files, as they are on disk. */
  async function readAll(dir) {
    const out = [];
    async function walk(at, prefix) {
      for await (const [name, handle] of at.entries()) {
        const path = prefix + name;
        if (handle.kind === "directory") { if (!prefix && name !== PREVIOUS) await walk(handle, name + "/"); }
        else if (safePath(path) && name !== CHECK_FILE) out.push({ path, text: await (await handle.getFile()).text() });
      }
    }
    await walk(dir, "");
    return out;
  }

  /**
   * Write a checked package over this version. A file being written stays beside the real one until
   * it is closed, so all are written first and then swapped in together, the manifest last. If a
   * swap fails, the old files go back.
   */
  async function install(dir, pkg) {
    const old = await readAll(dir);
    for (const f of old) await write(dir, `${PREVIOUS}/${f.path}`, f.text); // eslint-disable-line no-await-in-loop
    const files = pkg.files.slice().sort((a, b) => (a.path === "manifest.json") - (b.path === "manifest.json"));
    const staged = [];
    let swapped = false;
    try {
      for (const f of files) {
        // eslint-disable-next-line no-await-in-loop
        const out = await (await fileAt(dir, f.path, true)).createWritable();
        staged.push(out);
        await out.write(f.text); // eslint-disable-line no-await-in-loop
      }
      swapped = true;
      while (staged.length) { await staged[0].close(); staged.shift(); } // eslint-disable-line no-await-in-loop
      for (const f of files) if ((await read(dir, f.path)) !== f.text) throw new Error(`${f.path} wasn't saved`); // eslint-disable-line no-await-in-loop
    } catch (e) {
      for (const out of staged) { try { await out.abort(); } catch (_e) { /* already closed */ } } // eslint-disable-line no-await-in-loop
      if (swapped) for (const f of old) await write(dir, f.path, f.text); // eslint-disable-line no-await-in-loop
      throw e;
    }
  }

  /** Does this extension run from ``dir``? Two copies can look alike, so write a file and ask the
   *  browser for it. It is a script, because some computers refuse only those. */
  async function isOurs(dir, urlOf) {
    const mark = `// ${crypto.randomUUID()}`;
    await write(dir, CHECK_FILE, mark);
    try {
      return (await (await fetch(urlOf(CHECK_FILE), { cache: "no-store" })).text()) === mark;
    } catch (_e) {
      return false;
    } finally {
      await dir.removeEntry(CHECK_FILE);
    }
  }

  // The folder handle. Only IndexedDB can keep one.
  function store(mode, run) {
    return new Promise((resolve, reject) => {
      const open = indexedDB.open("pathbrain-update", 1);
      open.onupgradeneeded = () => open.result.createObjectStore("folder");
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const t = open.result.transaction("folder", mode);
        const req = run(t.objectStore("folder"));
        t.oncomplete = () => { open.result.close(); resolve(req.result); };
        t.onerror = () => { open.result.close(); reject(t.error); };
      };
    });
  }
  const saveFolder = (dir) => store("readwrite", (s) => s.put(dir, "own"));
  const folder = () => store("readonly", (s) => s.get("own"));

  /** ``none``: no folder chosen. ``ask``: the browser wants a click first. ``on``: it can update itself. */
  async function access() {
    try {
      const dir = await folder();
      if (!dir) return "none";
      return (await dir.queryPermission({ mode: "readwrite" })) === "granted" ? "on" : "ask";
    } catch (_e) {
      return "none";
    }
  }

  const api = { FILES_PATH, PREVIOUS, RETRY_MS, newer, safePath, problem, genuine, install, isOurs, saveFolder, folder, access };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainUpdate = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
