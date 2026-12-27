/* PathBrain Field Recorder — options page: the allow-list and the local records. */
(function () {
  "use strict";
  const R = globalThis.PathBrainRecord;
  const U = globalThis.PathBrainUpload;
  const V = globalThis.PathBrainUpdate || null; // a virus scanner may have taken it away
  const $ = (id) => document.getElementById(id);
  const say = (text) => { $("status").textContent = text; };

  async function render() {
    const { sites, records } = await chrome.storage.local.get({ sites: [], records: [] });
    const list = $("sites");
    list.replaceChildren();
    if (!sites.length) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = "No sites on the list, so nothing is recorded.";
      list.append(li);
    }
    for (const site of sites) {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = site;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Remove";
      remove.addEventListener("click", () => removeSite(site));
      li.append(name, remove);
      list.append(li);
    }
    const { upload, upload_status, outbox, refused } = await chrome.storage.local.get({ upload: null, upload_status: null, outbox: [], refused: false });
    if (upload && upload.server && document.activeElement !== $("server")) $("server").value = upload.server;
    const on = U.configured(upload) && !refused;
    const parts = [`${outbox.length} waiting to send.`];
    if (upload_status && upload_status.at) {
      parts.push(`Last try ${new Date(upload_status.at).toLocaleString()}: ${upload_status.message}`);
      if (upload_status.sent_total) parts.push(`${upload_status.sent_total} sent in all.`);
    }
    $("upstate").textContent = parts.join(" ");
    $("count").textContent = `${records.length} record${records.length === 1 ? "" : "s"} stored (newest ${R.MAX_RECORDS} kept).`;
    const { lab, lab_status, lab_lock_test, lab_sites } = await chrome.storage.local.get({ lab: null, lab_status: null, lab_lock_test: null, lab_sites: null });
    renderLabSites(sites, lab_sites);
    $("connected").textContent = on ? `Connected to ${upload.server}${lab && lab.device ? ` as ${lab.device}` : ""}.` : "Not connected.";
    $("connect").textContent = on ? "Rename or reconnect" : "Connect";
    $("stop").hidden = !on;
    $("send").hidden = !on;
    $("labon").checked = !!(lab && lab.enabled);
    if (lab && lab.device && document.activeElement !== $("device")) $("device").value = lab.device;
    const labParts = [lab && lab.enabled ? "This browser is PathBrain's test machine." : "Lab mode is off."];
    if (lab_status && lab_status.at) labParts.push(`Last ${new Date(lab_status.at).toLocaleString()}: ${lab_status.message}`);
    $("labstate").textContent = labParts.join(" ");
    $("lockstate").textContent = lab_lock_test ? [`Lock test, ${new Date(lab_lock_test.at).toLocaleString()}`].concat(lab_lock_test.lines).join("\n") : "";
  }

  /** The sites PathBrain tests that this browser can't time yet, because they aren't listed. */
  let missing = [];
  function renderLabSites(sites, labSites) {
    missing = (labSites || []).filter((s) => !R.isAllowed(s, sites));
    $("labsites").textContent = !labSites ? "" : `PathBrain tests ${labSites.join(", ")}.`
      + (missing.length ? ` Not on the list above, so not timed: ${missing.join(", ")}.` : "");
    $("addlabsites").hidden = !missing.length;
  }

  async function addLabSites() {
    const add = missing.slice();
    // Inside the click, so Edge can prompt for them.
    if (!(await chrome.permissions.request({ origins: R.matchPatterns(add) }))) { say("Not added: access wasn't allowed."); return; }
    const { sites } = await chrome.storage.local.get({ sites: [] });
    await chrome.storage.local.set({ sites: Array.from(new Set(sites.concat(add))).sort() });
    say(`Added ${add.join(", ")}.`);
  }

  const STEPS = {
    none: ["Off. Choose the folder this extension is in. The browser then asks to edit files there: press Allow.", "Choose the folder"],
    ask: ["One step left. Press Finish, then choose Allow on every visit.", "Finish"],
    on: ["On. New versions install themselves.", "Check for an update now"],
  };
  let access = "none";

  async function renderUpdates() {
    $("upbutton").hidden = !V;
    if (!V) {
      $("upsteps").textContent = "Not possible here: the updater file is missing. A virus scanner may have removed it. New versions go in by hand.";
      $("upversion").textContent = `This is version ${chrome.runtime.getManifest().version}.`;
      return;
    }
    access = await V.access();
    [$("upsteps").textContent, $("upbutton").textContent] = STEPS[access];
    const { update_status: last } = await chrome.storage.local.get({ update_status: null });
    const waiting = last && last.state === "waiting" ? `Version ${last.version} is ready. ` : "";
    $("upversion").textContent = `This is version ${chrome.runtime.getManifest().version}. ${waiting}${last && (access !== "on" || !waiting) ? last.message : ""}`.trim();
  }

  /** The button does the next step. Both browser prompts must come from the click itself. */
  async function updateStep() {
    if (access === "on") { chrome.runtime.sendMessage({ type: "pb-update-now" }); return; }
    if (access === "ask") {
      const dir = await V.folder();
      if ((await dir.requestPermission({ mode: "readwrite" })) === "granted") chrome.runtime.sendMessage({ type: "pb-update-now" });
      await renderUpdates();
      return;
    }
    let dir;
    try { dir = await window.showDirectoryPicker({ id: "pathbrain", mode: "readwrite" }); } catch (_e) { return; /* closed */ }
    try {
      if (!(await V.isOurs(dir, chrome.runtime.getURL))) {
        $("upversion").textContent = `"${dir.name}" isn't the folder this extension runs from. Pick the one with manifest.json in it that you chose with Load unpacked.`;
        return;
      }
    } catch (e) {
      $("upversion").textContent = `The browser couldn't write to "${dir.name}": ${e.message}`;
      return;
    }
    await V.saveFolder(dir);
    // The browser offers "every visit" only for a folder used before a reload, so reload; this page comes back.
    await chrome.storage.local.set({ update_setup: true });
    chrome.runtime.reload();
  }

  async function saveLab() {
    const enabled = $("labon").checked;
    const { lab } = await chrome.storage.local.get({ lab: null });
    await chrome.storage.local.set({ lab: { enabled, device: (lab && lab.device) || "" } });
    say(enabled ? "Lab mode on. Rounds run when PathBrain opens a test window and this computer is idle." : "Lab mode off.");
    render();
  }

  /** PathBrain's Devices page starts connecting; without a known address, our own page asks for it. */
  async function connect() {
    const server = U.normalizeServer($("server").value);
    await chrome.tabs.create({ url: server ? globalThis.PathBrainConnect.devicesUrl(server, { connect: "1" }) : "connect.html" });
  }

  async function addSite(raw) {
    const site = R.normalizeSite(raw);
    if (!site) { say("That isn't a site name. Try something like example.com."); return; }
    const { sites } = await chrome.storage.local.get({ sites: [] });
    if (sites.includes(site)) { say(`${site} is already on the list.`); return; }
    // Must run inside the click: Edge shows its own prompt for exactly these hosts.
    const ok = await chrome.permissions.request({ origins: R.matchPatterns([site]) });
    if (!ok) { say(`Not added: access to ${site} wasn't allowed.`); return; }
    await chrome.storage.local.set({ sites: sites.concat([site]).sort() });
    say(`Recording ${site}. Reload its open tabs to start.`);
  }

  async function removeSite(site) {
    const { sites } = await chrome.storage.local.get({ sites: [] });
    await chrome.storage.local.set({ sites: sites.filter((s) => s !== site) });
    try { await chrome.permissions.remove({ origins: R.matchPatterns([site]) }); } catch (_e) { /* still covered by another entry */ }
    say(`Stopped recording ${site}. Its earlier records are kept until you clear them.`);
  }

  // A copy downloaded from PathBrain knows its address; offer it until one is saved.
  fetch(chrome.runtime.getURL("pathbrain.json")).then((r) => r.json()).then(({ server }) => {
    if (!$("server").value && U.normalizeServer(server)) $("server").value = U.normalizeServer(server);
  }).catch(() => { /* not a downloaded copy */ });

  $("addlabsites").addEventListener("click", addLabSites);
  $("labon").addEventListener("change", saveLab);
  $("connect").addEventListener("click", connect);
  $("upbutton").addEventListener("click", updateStep);
  $("labcheck").addEventListener("click", () => {
    chrome.runtime.sendMessage({ type: "pb-lab-check" });
    say("A tab group named PathBrain opens, loads each test site once, and closes. Your own tab stays in front.");
  });
  $("locktest").addEventListener("click", () => chrome.runtime.sendMessage({ type: "pb-lock-test" }));
  $("add").addEventListener("submit", (e) => {
    e.preventDefault();
    addSite($("site").value).then(() => { $("site").value = ""; });
  });
  $("upload").addEventListener("submit", async (e) => {
    e.preventDefault();
    const server = U.normalizeServer($("server").value);
    const typed = $("token").value.trim();
    const { upload } = await chrome.storage.local.get({ upload: null });
    const token = typed || (upload && upload.token) || "";
    if (!server) { say("That isn't a PathBrain address. Try something like http://192.168.2.6:8000."); return; }
    if (!token) { say("Enter the token set on the PathBrain server."); return; }
    // Inside the click: Edge asks to allow this one address, which the upload needs.
    const ok = await chrome.permissions.request({ origins: [U.originPattern(server)] });
    if (!ok) { say(`Not saved: access to ${server} wasn't allowed.`); return; }
    const { lab } = await chrome.storage.local.get({ lab: null });
    await chrome.storage.local.set({ upload: { server, token }, lab: { enabled: true, device: $("device").value.trim().slice(0, 64) || (lab && lab.device) || "" } });
    $("token").value = "";
    say(`Saved. Connected to ${server}.`);
    chrome.runtime.sendMessage({ type: "pb-upload-now" });
  });
  $("send").addEventListener("click", () => {
    chrome.runtime.sendMessage({ type: "pb-upload-now" });
    say("Sending in the background.");
  });
  $("stop").addEventListener("click", async () => {
    const { upload } = await chrome.storage.local.get({ upload: null });
    await chrome.storage.local.remove(["upload", "upload_status"]);
    if (upload && upload.server) {
      try { await chrome.permissions.remove({ origins: [U.originPattern(upload.server)] }); } catch (_e) { /* not granted */ }
    }
    say("Disconnected. Records wait here until you connect again.");
  });
  $("defaults").addEventListener("click", async () => {
    // Inside the click, so Edge can prompt for any default whose access was removed.
    const ok = await chrome.permissions.request({ origins: R.matchPatterns(R.DEFAULT_SITES) });
    const { sites } = await chrome.storage.local.get({ sites: [] });
    const merged = Array.from(new Set(sites.concat(R.DEFAULT_SITES))).sort();
    await chrome.storage.local.set({ sites: merged });
    say(ok ? "Default sites restored." : "Defaults put back on the list, but Edge access wasn't allowed, so they won't record until it is.");
  });
  $("clear").addEventListener("click", async () => {
    if (!confirm("Delete every stored record? This can't be undone.")) return;
    await chrome.storage.local.set({ records: [] });
    say("Records cleared.");
  });
  $("export").addEventListener("click", async () => {
    const { records } = await chrome.storage.local.get({ records: [] });
    const blob = new Blob([JSON.stringify(records, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `pathbrain-field-records-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  chrome.storage.onChanged.addListener((changes, area) => { if (area === "local") { render(); renderUpdates(); } });
  Promise.all([render(), renderUpdates()]).then(() => {
    // The lists above are filled in by now, so the section has reached its place.
    if (location.hash !== "#updates") return;
    $("updates").open = true;
    $("updates").scrollIntoView();
  });
})();
