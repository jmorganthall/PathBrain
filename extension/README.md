# PathBrain Field Recorder (Microsoft Edge)

A small home-built browser extension that records how pages actually load in your own
browser, on sites you choose, so PathBrain can compare its lab runs with real browsing.
Edge runs Chrome Manifest V3 extensions, so this loads straight into Edge. It isn't in any
store and needs no build step.

## What it records

One record per **full page load**, on sites on the list only:

| Field | Meaning |
|---|---|
| `host` | The site's **hostname only** (e.g. `www.example.com`). Never the path, query string, fragment, port or scheme. |
| `ttfb_ms` | Time to first byte (navigation timing `responseStart`). |
| `fcp_ms` | First Contentful Paint. |
| `lcp_ms` | Largest Contentful Paint (final value before your first input or the tab going hidden). |
| `cls` | Cumulative Layout Shift (largest session window, ignoring shifts right after input). |
| `long_tasks` | Count, total duration and total blocking time (time past 50 ms) of long tasks that start in the first 10 s of the page (`window_ms`). |
| `nav_type` | `navigate`, `reload`, `back_forward` or `prerender`. |
| `hidden_before_paint` | The tab was hidden before first paint (a background-tab load). |
| `started_at`, `recorded_at`, `v` | When the load started, when the page was left, and the record format version. |
| `response_end_ms`, `load_event_ms` | When the page's own HTML finished, and the load event. |
| `resources` | When each file finished and its size, as numbers only (no names or addresses). First 10 s, at most 400. |
| `task_times` | Start and length of each long task in the first 10 s. |
| `fill` | How the visible part of the page filled in (below). |

Nothing else: no page content, titles, cookies or full addresses.

### Visual fill

From first paint, up to ten times a second until 10 seconds after the start, `lib/fill.js` looks at an 8 by 5 grid of points
on screen and notes what is painted at each. When the page is left, every sample is compared with
the last one, and only the result is kept: at each time, the share of the finished view already in
place. What was on screen never leaves the page. It stops at the first click, key press or scroll,
because after that the view isn't the load's. No screenshots, and no extra permission.

Looking waits for the page's spare moments (400 ms at most), never takes more than about a twentieth of
its time, and never more than about 8 ms in one go: a sample of a slow page is spread over several frames, and the next one waits longer. So a slow
page is seen less often. PathBrain leaves its smoothness out when it was seen less than twice a second
(`interpret/visual_fill.py`). `fill.cost_ms` records the real cost on every load. Up to 0.9.0 the grid
was 16 by 10 and a page with two samples over 30 ms got no fill at all, which left out almost every
heavy page. Two known limits: a CSS background image counts as painted
once its element is there, and a rotating banner never settles.

Records waiting to upload keep these lists for the first 500; past that they wait without them, so
the browser's 10 MB limit isn't reached. The local list on the options page never keeps them.

### Single-page apps (YouTube, Reddit, Facebook, Instagram)

These sites change "page" inside one document. TTFB, FCP and LCP fire only when the browser
loads a whole new document, so **only full loads are recorded**: opening the site, a reload,
or a link that loads a new document. Clicking from video to video on YouTube, or post to post on
Reddit, makes no new record. Long tasks are counted only in each page's first 10 seconds, so a
tab left open for hours doesn't pile its later work onto the load. CLS keeps the standard
definition (the worst burst of shifts over the page's life), which on these sites can include
shifts after in-app navigation. There's no honest, cheap way to give an in-app navigation its
own FCP/LCP, so this version doesn't try.

## Privacy defaults

- **Only sites on the list are recorded.** The list starts with seven sites, each covering its
  subdomains: `news.google.com`, `youtube.com`, `reddit.com`, `slickdeals.net`, `facebook.com`,
  `instagram.com` and `wikipedia.org`. Google News is `news.google.com` only, not the rest of
  Google (Search, Gmail and the like are not recorded).
- At install the extension is granted access to **those seven sites only**. Any site you add
  later gets its own Edge prompt for that site and its subdomains. Removing a site from the list
  stops recording it straight away; **Restore default sites** puts the seven back.
- **As a test PC it also tells PathBrain what it is**, about once a day while nobody uses it: the
  processor's name, cores, memory, a half-second speed check, and how fast this computer reaches
  PathBrain. That is what PathBrain picks the best PC by. It goes only to your PathBrain, and it is
  what the `system.cpu` and `system.memory` permissions are for.
- Records stay in this browser (`chrome.storage.local`, newest 5,000 kept) unless you turn on
  uploading below. Uploads go only to the PathBrain address you enter, with the token you enter.

## Install in Edge (load unpacked)

1. On PathBrain's Devices page, press **Connect this browser**, then **Download**, and unzip it
   somewhere it can stay. The download has PathBrain's address filled in, never a key.
2. In Edge, go to `edge://extensions`.
3. Turn on **Developer mode** (toggle on the left side of the page, or at the bottom).
4. Click **Load unpacked** and pick the `extension` folder (the one containing `manifest.json`).
5. PathBrain opens. Press **Connect**, and **Allow** in the browser's prompt.
   The rest is optional: the toolbar button's **Settings** has the list of sites.
6. Check the list. The seven default sites are already on it; remove any you don't want, or add
   one (e.g. `example.com`) and click **Allow** in Edge's prompt.
7. Reload any open tabs on those sites. From then on each full page load on them is recorded.

If Edge's per-extension **Site access** is set to "On click", recording won't run; leave it at
"On specific sites" (the default).

### Automatic updates (optional)

In **Settings**, under **Automatic updates**, press **Choose the folder**, pick the folder you chose
with Load unpacked and press **Allow**. The extension checks that it really runs from that folder and
reloads. Then press **Finish** and choose **Allow on every visit**. "Allow this time" lasts only until
the next reload.

From then on, when PathBrain comes with a newer version, the extension fetches the files from it
(`GET /api/lab/extension/files`, same token), checks that every one is genuine, writes them over its own
folder and reloads. Settings are kept. It does this only while Lab mode is on, never while a test is
running or queued or in the 30 minutes before the nightly session, and not while its settings page is open. It never goes back to an older version.
The version it replaced is kept in `previous/`: if a new one doesn't work, copy that folder's files
back over it and press **Reload**. `start-lab-browser.cmd` isn't updated this way.

PathBrain is plain `http` on the home network, so another machine there could pretend to be it. That
is why the extension trusts nothing PathBrain sends: it asks GitHub over `https` whether the version is on
this project's main branch, and compares every file with the published one. Anything else, or no
answer from GitHub, and it keeps the version it has. A PathBrain not built by GitHub offers no
updates. What remains is trust in the GitHub repository itself: whoever can change its main branch can
change the extension.

Microsoft Defender has taken `lib/update.js` for a trojan, probably because it writes program files. The
extension works without that file; new versions then go in by hand.

### By hand

To update, unzip the new download over the old folder, then click **Reload** on the extension's card
in `edge://extensions`. Don't remove the extension first: that deletes its address, token, PC name and
Lab mode setting. The toolbar popup says so when any of them is missing.
Edge may show a "developer mode extensions" notice at startup; that is expected for unpacked
extensions.

## Connecting to PathBrain

Press **Connect this browser** on PathBrain's Devices page. The first time, it shows how to add the
extension; once added, the extension opens that page itself. Then its own page (`connect.html`) asks
for a name and **Connect**, and the browser asks once to allow PathBrain's address and the test sites.
Nothing is copied by hand and nothing needs setting on the server.

PathBrain makes each PC a key of its own (`POST /api/lab/connect`), keeps only its hash, and takes it
back with **Disconnect** on the Devices page. It gives a key only to a request whose `Origin` is this
extension's, which no website can fake. PathBrain has no login, so someone on the home network who
builds such a request by hand could get one too; it allows sending measurements and starting a test,
which anyone who can open PathBrain can already do.

A PC set up earlier with the shared `PATHBRAIN_FIELD_INGEST_TOKEN` keeps working. **Connect by hand**
in Settings still takes an address and that token.

The service worker sends waiting records every 5 minutes, in batches of 200, in the background.
A page never waits on an upload, and the page script never talks to the network. A batch
leaves the outbox only when PathBrain accepts it; otherwise it stays and is tried again on the next
round. **Send records now** in Settings tries straight away. **Disconnect** there forgets the address
and key; records then wait (the newest 5,000).

### Extension ID

`manifest.json` carries a public `key`, so the extension's ID is always
`ocfdagedpmcnfecmanjblkkjejeoakkf`, wherever the folder is loaded from. PathBrain allows that
origin, and only for its upload endpoint (`/api/field/records`). If you load a copy without
the key, its ID changes; list the new origin in `PATHBRAIN_FIELD_INGEST_ORIGINS`
(comma-separated, e.g. `chrome-extension://<id>,extension://<id>`). No private key is needed or
kept: unpacked extensions only need the public half.

## Lab mode (PathBrain's test machine)

Off by default; turn it on only in an Edge or Chrome profile on the computer PathBrain should test
from, ideally a wired desktop, used for nothing else. Every 5 seconds the service worker asks
PathBrain `GET /api/lab/window` (same address and token as uploading); PathBrain's dashboard
shows that check-in. In each run PathBrain finishes its own loads first, then gives this
computer a turn with the same profile still applied. If this computer has had no keyboard or
mouse input for 5 minutes, it opens a tab group named PathBrain in the browser window already open, loads each
lab site there, closes it and posts the records with the run's id to `POST /api/lab/samples`. A round
PathBrain didn't answer for is kept and sent again. Lab records never go into the field outbox.
**Test it now** on the options page loads each site PathBrain tests once and shows their timings,
without starting anything in PathBrain. PathBrain's list is on its dashboard's Test PC card; a site must also be on this
extension's list to be timed. When a site passes through another page first (a redirect or a
bot check), only the final page is timed.

Every load is sent with what was wrong with it, if anything: the network dropped, the page never
arrived, the computer slept, a bot check, a site error (4xx or 5xx), a sign-in page, not finished in time (25 seconds), the
page was hidden, the screen drew less often than every 50 ms, a missing first or largest paint, or
the processor at least 60% busy. PathBrain keeps those loads, leaves them out of the results and
counts them by profile. A load that is only slow is a result and counts.

**Test while locked** checks that this computer can still
measure with its screen locked and its display off. `start-lab-browser.cmd` starts the separate profile, in Edge
(or Chrome: `start-lab-browser.cmd chrome`). Setup steps and the occlusion flags Windows needs are in
`docs/plan-loaded-ab.md`.

### The test tab

`lib/testtab.js` opens one muted background tab in a tab group named **PathBrain**, in the browser window
last used, and never switches the tab being looked at. With no window open there is nowhere to put
it, so it opens one, not focused, and closes it afterwards.

A background tab isn't drawn, so on its own it records no FCP or LCP. The browser's inspect tools
(the `debugger` permission) tell this one tab to act as if it were in front, give it a fixed
1280 by 800 page, and take a tiny picture of each frame, which is thrown away. Without the
pictures the browser stops drawing part-way through a heavy page and LCP comes out wrong. While
the tools are attached, the browser shows a bar saying PathBrain is debugging it. The extension uses them on its own
test tab only.

Closing the tab or the group, or pressing **Cancel** on the bar, ends the round and drops it.
PathBrain gets a fresh round in the next run. Loads carry `way: "tab"`, and PathBrain never pairs them
with loads from before 0.8.0, which came from a window of their own.

### Run now

The toolbar button opens a popup with **Run now**: measure straight away, without the 5 minute
wait. PathBrain starts an ordinary head-to-head session (or this computer joins the one already
running), so the firewall switches between profiles until it ends. It ends at **Stop**, at the
first input after you have been away for a minute, after 4 hours, in time for the nightly
session, or when this computer stops asking; PathBrain then puts the settings back. A session it
only joined goes on. The icon and the popup show how many rounds have been collected.

### Force test now

On PathBrain's Devices page, **Force test now** starts one round here at once, even while you are
using this computer. The page asks you to confirm first. A tab group named PathBrain opens
behind the tab in use, loads each lab site and closes. Typing, clicking or scrolling in that tab
spoils the page, and so does a very busy PC; such pages aren't counted. To stop it, close the group, press Cancel
on the browser's debugging bar, press **Stop** in the toolbar popup, or press Stop in
PathBrain. It measures the firewall settings as they are and never changes them. PathBrain keeps
the results apart from the idle ones.

## Checking it works

The options page shows how many records are stored. **Export JSON** downloads them, and
**Clear records** deletes them.

## Tests

The record-shaping and privacy logic (`lib/record.js`) has Node tests, with no dependencies:

```bash
cd extension && node --test test/*.test.js
```

The backend suite also runs them when `node` is on the path (`backend/tests/test_extension_js.py`).
