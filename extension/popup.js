/* PathBrain Field Recorder — the toolbar popup: Run now, Stop, how much it has collected, and what is
   missing when this computer isn't set up to test. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const many = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  const L = globalThis.PathBrainLab;
  const U = globalThis.PathBrainUpload;

  let forced = false;

  async function showSetup() {
    const { upload, lab, refused } = await chrome.storage.local.get({ upload: null, lab: null, refused: false });
    const origin = upload && U.normalizeServer(upload.server);
    const allowed = !!origin && await chrome.permissions.contains({ origins: [U.originPattern(origin)] });
    const problem = L.setupProblem({ upload, lab, allowed }) || (refused ? "Not connected: this browser was disconnected in PathBrain." : null);
    $("setup").hidden = !problem;
    $("setup").textContent = problem || "";
    $("connectrow").hidden = !problem;
    $("title").hidden = $("go").hidden = $("about").hidden = !U.configured(upload) || !allowed || refused;
  }

  /** PathBrain's Devices page starts connecting; without a known address, our own page asks for it. */
  async function connect() {
    const { upload } = await chrome.storage.local.get({ upload: null });
    let server = upload && U.normalizeServer(upload.server);
    if (!server) {
      try { server = U.normalizeServer((await (await fetch(chrome.runtime.getURL("pathbrain.json"))).json()).server); } catch (_e) { /* not a copy from PathBrain */ }
    }
    await chrome.tabs.create({ url: server ? globalThis.PathBrainConnect.devicesUrl(server, { connect: "1" }) : "connect.html" });
    window.close();
  }

  /** Which version this is, and an update that went wrong. Updating by itself is optional, so one
   *  that only waits for its owner to turn that on isn't mentioned. */
  async function showUpdate() {
    const { update_status: last } = await chrome.storage.local.get({ update_status: null });
    const mine = chrome.runtime.getManifest().version;
    const byItself = !!last && last.state === "ok" && last.version === mine && last.message.startsWith("Updated");
    $("version").textContent = `Version ${mine}${byItself ? `, updated itself ${new Date(last.at).toLocaleString()}` : ""}.`;
    const show = !!last && last.state === "failed";
    $("update").hidden = !show;
    $("update").textContent = show ? `${last.version ? `Version ${last.version} is ready. ` : ""}${last.message} See Automatic updates in Settings.` : "";
  }

  async function render() {
    await showSetup();
    await showUpdate();
    const { lab_run, lab_status, lab_forced } = await chrome.storage.local.get({ lab_run: null, lab_status: null, lab_forced: null });
    forced = !!(lab_forced && lab_forced.on);
    if (forced) $("about").hidden = true;
    if (forced) {
      $("title").textContent = "Testing now";
      $("count").textContent = `Page ${Math.max(1, lab_forced.page)} of ${lab_forced.pages}.`;
      $("message").textContent = "Started with Force test now in PathBrain. It runs in the tab group named PathBrain. You can keep using this PC, but heavy use can spoil a page.";
      $("go").textContent = "Stop";
      $("go").className = "stop";
      $("go").disabled = false;
      return;
    }
    const run = lab_run || { on: false, rounds: 0, pages: 0, message: "" };
    $("title").textContent = run.on ? "Running" : "Run now";
    $("count").textContent = run.on || run.rounds ? `${many(run.rounds, "round")} collected, ${many(run.pages, "page")}.` : "";
    $("message").textContent = [run.message, run.on && lab_status ? lab_status.message : ""].filter(Boolean).join(" ");
    $("go").textContent = run.on ? "Stop" : "Run now";
    $("go").className = run.on ? "stop" : "";
    $("go").disabled = false;
  }

  $("go").addEventListener("click", () => {
    const stopping = $("go").textContent === "Stop";
    $("go").disabled = true;
    $("message").textContent = stopping ? "Stopping…" : "Asking PathBrain…";
    chrome.runtime.sendMessage({ type: forced ? "pb-force-stop" : stopping ? "pb-run-stop" : "pb-run-now" });
  });
  $("connect").addEventListener("click", connect);
  $("settings").addEventListener("click", (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); });
  chrome.storage.onChanged.addListener((changes, area) => { if (area === "local") render(); });
  render();
})();
