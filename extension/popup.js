/* PathBrain Field Recorder — the toolbar popup: Run now, Stop, and how much it has collected. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const many = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  async function render() {
    const { lab_run, lab_status } = await chrome.storage.local.get({ lab_run: null, lab_status: null });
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
    chrome.runtime.sendMessage({ type: stopping ? "pb-run-stop" : "pb-run-now" });
  });
  $("settings").addEventListener("click", (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); });
  chrome.storage.onChanged.addListener((changes, area) => { if (area === "local") render(); });
  render();
})();
