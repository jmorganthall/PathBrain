/* PathBrain Field Recorder — the Connect page (lib/connect.js), opened from PathBrain's Devices page. */
(async function () {
  "use strict";
  // Any website may open this page, but none may lay it under its own content for a stolen click.
  if (window.top !== window) return;
  const C = globalThis.PathBrainConnect;
  const U = globalThis.PathBrainUpload;
  const R = globalThis.PathBrainRecord;
  const $ = (id) => document.getElementById(id);

  const { server: linked, sites } = C.target(location.hash);
  const { upload, lab } = await chrome.storage.local.get({ upload: null, lab: null });
  const was = (lab && String(lab.device || "").trim()) || null;
  let samePc = false; // pressed again after PathBrain said the name is taken

  $("name").value = was || C.guessName(navigator.userAgentData ? navigator.userAgentData.platform : navigator.platform);
  $("where").hidden = !!linked;
  $("server").value = linked || (upload && upload.server) || "";
  $("about").textContent = `${linked ? `PathBrain is at ${linked}. ` : ""}Your browser may ask you to allow PathBrain and the sites it tests.`;

  function fail(text) {
    $("problem").textContent = text;
    $("problem").hidden = !text;
    $("go").disabled = false;
  }

  async function connect(event) {
    event.preventDefault();
    const server = linked || U.normalizeServer($("server").value);
    const device = $("name").value.trim();
    if (!server) { fail("That isn't an address. Try something like http://192.168.1.10:8000."); return; }
    if (!device) { fail("Give this computer a name."); return; }
    fail("");
    $("go").disabled = true;
    // The browser shows this prompt only straight from the click, so everything goes in one.
    const origins = [U.originPattern(server)].concat(R.matchPatterns(sites));
    if (!(await chrome.permissions.request({ origins }))) { fail("Not connected, because the browser wasn't allowed to reach PathBrain. Press Connect and choose Allow."); return; }
    let res;
    try {
      res = await fetch(server + C.CONNECT_PATH, { method: "POST", credentials: "omit", cache: "no-store", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device, was, same_pc: samePc }), signal: AbortSignal.timeout(U.UPLOAD_TIMEOUT_MS) });
    } catch (_e) { fail(`PathBrain didn't answer at ${server}. Check that it is running, then try again.`); return; }
    if (res.status === 409) {
      samePc = true;
      $("go").textContent = "This is the same computer";
      fail(`${device} is already in PathBrain. If this is that computer, carry on. If not, change the name.`);
      return;
    }
    if (!res.ok) { fail(res.status === 404 ? "This PathBrain is too old for this. Update PathBrain first." : `PathBrain answered ${res.status}. Try again.`); return; }
    const { token } = await res.json();
    const { sites: listed } = await chrome.storage.local.get({ sites: [] });
    await chrome.storage.local.set({ upload: { server, token }, lab: { enabled: true, device }, refused: false, sites: Array.from(new Set(listed.concat(sites))).sort() });
    try { await chrome.runtime.sendMessage({ type: "pb-connected" }); } catch (_e) { /* it checks in by itself within 30 s */ }
    location.replace(C.devicesUrl(server, { connected: device }));
  }

  $("name").addEventListener("input", () => { samePc = false; $("go").textContent = "Connect"; });
  $("form").addEventListener("submit", connect);
  $("name").select();
})();
