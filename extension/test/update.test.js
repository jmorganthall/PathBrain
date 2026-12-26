"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const V = require("../lib/update.js");

const SHA = "a".repeat(40);
const NOW = { key: "k", version: "0.9.0" };

async function pkg(version, extra = {}, manifest = {}) {
  const texts = Object.assign({ "background.js": `// ${version}`, "lib/lab.js": `// lab ${version}`,
    "manifest.json": JSON.stringify(Object.assign({ key: "k", version, background: { service_worker: "background.js" } }, manifest)) }, extra);
  const files = [];
  for (const [path, text] of Object.entries(texts)) files.push({ path, text });
  return { version, commit: SHA, files };
}

/** A folder that, like the real one, shows a written file only once its writer is closed. */
function folder(files = {}, { failClose = null } = {}) {
  const order = [];
  const missing = () => Object.assign(new Error("gone"), { name: "NotFoundError" });
  const dir = (prefix) => ({
    kind: "directory",
    async getDirectoryHandle(name, { create }) {
      if (!create && !Object.keys(files).some((f) => f.startsWith(`${prefix}${name}/`))) throw missing();
      return dir(`${prefix}${name}/`);
    },
    async getFileHandle(name, { create }) {
      const path = prefix + name;
      if (!(path in files)) { if (!create) throw missing(); files[path] = ""; }
      return { kind: "file", getFile: async () => ({ text: async () => files[path] }),
        createWritable: async () => { let text = ""; return { write: async (t) => { text += t; }, abort: async () => {},
          close: async () => { if (failClose && failClose(path, text)) throw new Error("blocked"); files[path] = text; order.push(path); } }; } };
    },
    async* entries() {
      const seen = new Set();
      for (const f of Object.keys(files).filter((x) => x.startsWith(prefix))) {
        const [name, more] = f.slice(prefix.length).split("/");
        if (seen.has(name)) continue;
        seen.add(name);
        yield [name, more === undefined ? await this.getFileHandle(name, {}) : dir(`${prefix}${name}/`)];
      }
    },
  });
  return { files, order, dir: dir("") };
}

test("versions compare by number", () => {
  assert.ok(V.newer("0.10.0", "0.9.9") && V.newer("1.0", "0.9.9") && V.newer("0.9.0.1", "0.9.0"));
  assert.ok(!V.newer("0.9.0", "0.9.0") && !V.newer("0.8.9", "0.9.0") && !V.newer("x", "0.9.0"));
});

test("only a whole, newer copy of this extension is accepted", async () => {
  assert.equal(await V.problem(await pkg("0.9.1"), NOW), null);
  assert.match(await V.problem(await pkg("0.9.0"), NOW), /newer/);
  assert.match(await V.problem(await pkg("0.9.1", {}, { key: "other" }), NOW), /different/);
  assert.match(await V.problem(await pkg("0.9.1", {}, { background: { service_worker: "gone.js" } }), NOW), /incomplete/);
  for (const path of ["../evil.js", "/etc/x.js", "a/../b.js", "run.cmd", "previous/background.js", "a\\b.js"]) {
    assert.match(await V.problem(await pkg("0.9.1", { [path]: "x" }), NOW), /belong/, path);
  }
  assert.match(await V.problem({}, NOW), /no files/);
});

/** GitHub, with ``files`` published at SHA and that commit's place against main. */
function github(files, status = "ahead", code = 200) {
  return async (url) => {
    const at = (prefix) => (url.startsWith(prefix) ? url.slice(prefix.length) : null);
    const path = at(`https://raw.githubusercontent.com/jmorganthall/PathBrain/${SHA}/extension/`);
    const found = path === null || path in files;
    if (path === null) assert.ok(at(`https://api.github.com/repos/jmorganthall/PathBrain/compare/${SHA}...main`), url);
    return { ok: code === 200 && found, status: found ? code : 404, json: async () => ({ status }), text: async () => files[path] };
  };
}

test("only files published on the main branch are genuine", async () => {
  const p = await pkg("0.9.1");
  const files = Object.fromEntries(p.files.map((f) => [f.path, f.text]));
  await V.genuine(p, github(files));
  await V.genuine(p, github(files, "identical"));
  await assert.rejects(V.genuine(p, github({ ...files, "background.js": "// real" })), /background.js isn't the published one/);
  const { "lib/lab.js": _gone, ...missing } = files;
  await assert.rejects(V.genuine(p, github(missing)), /404/);
  for (const status of ["behind", "diverged", undefined]) await assert.rejects(V.genuine(p, github(files, status ?? null)), /main branch/);
  await assert.rejects(V.genuine(p, github(files, "ahead", 403)), /403/);
  await assert.rejects(V.genuine(p, async () => { throw new TypeError("offline"); }), /reach GitHub/);
  for (const commit of [undefined, "main", `${SHA}/../x`]) await assert.rejects(V.genuine({ ...p, commit }, github(files)), /published version/);
});

test("an update replaces the files, the manifest last, and keeps the old version", async () => {
  const f = folder({ "manifest.json": "old m", "background.js": "old b", "lib/lab.js": "old l", "pathbrain.json": "{}", "start-lab-browser.cmd": "c" });
  await V.install(f.dir, await pkg("0.9.1", { "lib/new.js": "new" }));
  assert.equal(f.files["background.js"], "// 0.9.1");
  assert.equal(f.files["lib/new.js"], "new");
  assert.equal(f.files["pathbrain.json"], "{}");
  assert.equal(f.order.at(-1), "manifest.json");
  assert.equal(f.files["previous/manifest.json"], "old m");
  assert.equal(f.files["previous/lib/lab.js"], "old l");
  await V.install(f.dir, await pkg("0.9.2"));
  assert.equal(f.files["previous/background.js"], "// 0.9.1");
  assert.ok(!Object.keys(f.files).some((p) => p.startsWith("previous/previous")));
});

test("when a file can't be saved, the old version stays whole", async () => {
  const old = { "manifest.json": "old m", "background.js": "old b", "lib/lab.js": "old l" };
  const f = folder({ ...old }, { failClose: (path, text) => path === "lib/lab.js" && text.includes("0.9.1") });
  await assert.rejects(V.install(f.dir, await pkg("0.9.1")), /blocked/);
  for (const [path, text] of Object.entries(old)) assert.equal(f.files[path], text, path);
});
