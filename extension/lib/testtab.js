/*
 * PathBrain Field Recorder — the test tab (tested in test/testtab.test.js, and in a real browser).
 *
 * Tests load in a background tab, in a tab group named PathBrain, in a window that is already
 * open. The tab being looked at never changes. A background tab isn't drawn, so it would record
 * no FCP or LCP; the browser's inspect tools (chrome.debugger) tell this one tab to draw as if it
 * were in front. While they are attached the browser shows a bar saying so, with a Cancel button.
 */
(function (root) {
  "use strict";

  const GROUP = "PathBrain";
  /** Every load gets the same page size, however big the window it sits behind. */
  const VIEW = { width: 1280, height: 800, deviceScaleFactor: 0, mobile: false };

  /** A tiny picture stream nobody looks at. Without it the browser stops drawing a background tab
   *  part-way through a heavy page, and LCP comes out wrong; taking pictures keeps it drawing. */
  const PICTURES = { format: "jpeg", quality: 1, maxWidth: 16, maxHeight: 16 };

  /** The next picture comes only once this one is acknowledged. */
  function keepDrawing(chrome) {
    chrome.debugger.onEvent.addListener((source, method, params) => {
      if (method !== "Page.screencastFrame") return;
      chrome.debugger.sendCommand({ tabId: source.tabId }, "Page.screencastFrameAck", { sessionId: params.sessionId }).catch(() => {});
    });
  }

  /** The window last used, or null when none is open. */
  async function openWindow(chrome) {
    try {
      return await chrome.windows.getLastFocused({ windowTypes: ["normal"] });
    } catch (_e) { return null; }
  }

  /**
   * Open the test tab; resolves to its id. ``onTab`` hears the id first, so a round cut off
   * part-way can still close it. With no window open there is nothing to put a tab in, so one is
   * opened, not focused; it closes with its only tab. ``inspect`` false leaves it an ordinary
   * background tab, which only the lock test wants, to compare.
   */
  async function open(chrome, onTab, { inspect = true } = {}) {
    const home = await openWindow(chrome);
    const tab = home ? await chrome.tabs.create({ windowId: home.id, url: "about:blank", active: false })
      : (await chrome.windows.create({ url: "about:blank", focused: false })).tabs[0];
    await onTab(tab.id);
    await chrome.tabs.update(tab.id, { muted: true });
    const [have] = await chrome.tabGroups.query({ title: GROUP, windowId: tab.windowId });
    const groupId = await chrome.tabs.group(have ? { tabIds: [tab.id], groupId: have.id }
      : { tabIds: [tab.id], createProperties: { windowId: tab.windowId } });
    // Open, because the browser stops tabs in a collapsed group.
    await chrome.tabGroups.update(groupId, { title: GROUP, color: "cyan", collapsed: false });
    if (!inspect) return tab.id;
    const target = { tabId: tab.id };
    await chrome.debugger.attach(target, "1.3");
    await chrome.debugger.sendCommand(target, "Emulation.setFocusEmulationEnabled", { enabled: true });
    await chrome.debugger.sendCommand(target, "Emulation.setDeviceMetricsOverride", VIEW);
    await chrome.debugger.sendCommand(target, "Page.enable");
    await chrome.debugger.sendCommand(target, "Page.startScreencast", PICTURES);
    return tab.id;
  }

  /** Close the test tab. It leaves its group first, so the browser doesn't keep a saved copy of it. */
  async function close(chrome, tabId) {
    for (const step of [() => chrome.debugger.detach({ tabId }), () => chrome.tabs.ungroup(tabId), () => chrome.tabs.remove(tabId)]) {
      // eslint-disable-next-line no-await-in-loop
      try { await step(); } catch (_e) { /* already done, or the tab is gone */ }
    }
  }

  const api = { GROUP, VIEW, keepDrawing, open, close };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PathBrainTestTab = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
