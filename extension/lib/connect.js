/*
 * PathBrain Field Recorder — connecting to PathBrain (pure; tested in test/connect.test.js).
 *
 * PathBrain's Devices page opens connect.html with its own address and test sites. One press there
 * lets the extension reach them and gets it a key of its own; nothing is copied by hand.
 */
(function (root) {
  "use strict";
  const R = root.PathBrainRecord || require("./record.js");
  const U = root.PathBrainUpload || require("./upload.js");

  const CONNECT_PATH = "/api/lab/connect";
  const MAX_SITES = 30;

  /** Is this a machine on the home network? Any website can open connect.html with an address of
   *  its own, and only one at home can be a PathBrain. */
  function atHome(hostname) {
    const h = String(hostname).toLowerCase();
    if (h === "localhost" || /^[a-z0-9-]*[a-z-][a-z0-9-]*$/.test(h) || /\.(local|lan|home|internal|home\.arpa)$/.test(h)) return true;
    if (/^\[(::1|f[cd][0-9a-f]{2}:.*|fe80:.*)\]$/.test(h)) return true;
    const ip = h.match(/^(\d+)\.(\d+)\.\d+\.\d+$/);
    if (!ip) return false;
    const [a, b] = [Number(ip[1]), Number(ip[2])];
    return a === 10 || a === 127 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31) || (a === 100 && b >= 64 && b <= 127);
  }

  /** What the link asks for: PathBrain's address (null: none, or not one at home) and the test sites. */
  function target(hash) {
    const q = new URLSearchParams(String(hash || "").replace(/^#/, ""));
    const server = U.normalizeServer(q.get("server"));
    const sites = (q.get("sites") || "").split(",").map((s) => R.normalizeSite(s)).filter(Boolean);
    return { server: server && atHome(new URL(server).hostname) ? server : null, sites: Array.from(new Set(sites)).slice(0, MAX_SITES) };
  }

  /** A first guess at this computer's name; a browser won't say its real one. */
  function guessName(platform) {
    return /mac/i.test(platform || "") ? "Mac" : /win/i.test(platform || "") ? "Windows PC" : /linux/i.test(platform || "") ? "Linux PC" : "My PC";
  }

  /** PathBrain's own page for its PCs. */
  function devicesUrl(server, query) { return `${server}/devices${query ? "?" + new URLSearchParams(query) : ""}`; }

  const api = { CONNECT_PATH, atHome, target, guessName, devicesUrl };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainConnect = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
