# Plan: the desktop lab under load

PathBrain answers one question: **which shaper setting makes the house feel fastest?**
"Fastest" means first paint and largest paint on real sites, not Mbps.

## Why the old tests couldn't answer it

1. **Empty link.** Every test ran overnight with nothing else online. fq_codel only acts when
   a queue forms, and an empty link never forms one, so profiles measured within noise
   (Dec 1: 29 measures within 3% across 9 matches).
2. **Weak instrument.** The NAS's headless Chromium measured; a busy NAS moved scores about
   30 times more than the profiles did.

## The design

PathBrain switches settings and keeps the books. A wired desktop does the measuring.

1. **The window.** A PathBrain run is already the stretch where one profile is applied and
   checked: the runner reads the firewall fingerprint at the start and fails the run if it
   moved. `GET /api/lab/window` offers the run in progress as a test window
   (`lab.py`, off by default).
2. **The desktop.** The field recorder extension in lab mode (`extension/lib/lab.js`) asks
   every 30 seconds. PathBrain opens the window once the NAS has finished its own loads, and
   holds the run until the desktop's round is in (`desktop.give_turn`), so the two never load
   pages at once and a short run is never cut off. When a window is open and the desktop has been idle 5 minutes, it opens a
   background tab in a tab group named PathBrain (`extension/lib/testtab.js`), loads the lab sites twice each, and posts the timings
   (`POST /api/lab/samples`). Real pages, real Chrome, a fast machine, wired.
3. **The load.** While a run measures, the NAS runs a fixed household mix
   (`background_load.py`, off by default): a 25 Mbps paced stream, a 50 MB full-speed
   download every 30 s, a 10 MB full-speed upload every 20 s. The load comes from another
   device than the one measuring, which is the case that matters: fairness between devices
   sharing the line. The bursts build the queue; the stream alone would not.
4. **What counts.** A sample counts only if its run completed (profile held), the load was
   recorded inside the run's window, and the page painted while visible
   (`lab.summary`, `GET /api/lab/summary`). Results group by profile and load condition.
5. **Two sides, at night.** The ring already alternates the crown and challengers back to
   back overnight, so no daytime firewall writes are needed. Set it to one challenger seat.
6. **Head to head, each measure on its own** (`lab.head_to_head`, `GET /api/lab/head-to-head`).
   Back-to-back windows of two profiles under the same load condition pair up. Each site is
   compared only with itself; the pair's gap is the median over its sites. First paint, largest
   paint and smoothness are then judged separately over the pairs with the ring's paired test,
   never blended. Every result carries the size of the gap, so "not settled" never reads as
   "no difference". A clean sweep needs 8 pairs.
7. **Who wins.** Clearly better on one measure and clearly worse on none. When the two paints
   split, the side clearly nearer both bests wins (sqrt(gap_lcp^2 + gap_fcp^2) per site); any
   other split is a trade-off with no winner.
8. **The crown** (`lab.decide`, off until `lab.decides_crown`). The sitting crown defends and
   changes hands only when it is beaten back to back. Ties, trade-offs and circles leave it
   where it is and say so. Only ordinary page loads count: windows measured under the
   background load are judged separately (`condition=load:<id>`) and never move the crown.
   So turn `background_load` off for the nights that should decide it.
9. **Smoothness is a stand-in.** `lab.smoothness_metric` is `layout_shift` for now: of what the
   recorder measures, it is the one about how the page visibly fills in. Two measures of the page filling in are
   judged beside it and never reach the crown unless chosen here, both in ms after first paint
   and up to 90% filled: `wait_after_first_paint` (how long the average part of the view waits)
   and `longest_freeze` (the longest stretch in which nothing more appeared). They need the
   extension's page fill, which very heavy pages don't have. Changing the setting re-judges all
   past pairs; `null` leaves smoothness out.

## The self-test: is a gap bigger than the noise?

`GET /api/lab/self-test`, or as plain text on the NAS:

    docker exec pathbrain python scripts/lab_self_test.py --days 30

It reads runs already on record and writes nothing. For each metric, in milliseconds where
the metric has them, and for the NAS browser and the desktop separately:

- **One profile against itself:** 19 of 20 back-to-back rounds differ by less than this.
- **Best to worst profile:** the distance the profile scatter shows, next to the distance the
  same runs give with the profile names shuffled within each day. Profiles are measured on
  different days, and days differ, so only a spread wider than the shuffled one is about the
  profiles.
- **Smallest gap a match reliably shows**, for 1 to 40 rounds.
- **The match:** the fastest first paint profile against the fastest largest paint profile
  (or `--a` and `--b`), paired round by round, and whether each gap is past the noise.
- **Desktop page loads:** how many planned loads counted, and why the others didn't.

It needs 20 same-profile rounds. Ring nights supply them (its reference profile recurs), and
so does **Test current profile**, which never writes the firewall. Runs with background load
are left out: the question is ordinary page loading.

## Field records (everyday browsing)

The extension's field mode stays as is, on your everyday browser: the before/after check on
each switch and the weekly "nothing got slower" check. Gap still open: field records are
stamped with a profile only when no firewall write happened since the crown follower's last
check, so after a night ring most carry none. Fix later: attribute at read time from a
profile timeline.

## Desktop setup (JM-HPDT)

1. Copy `extension/` to the desktop, e.g. `C:\PathBrain\extension`.
2. Double-click `start-lab-browser.cmd` in it. It starts Edge (`start-lab-browser.cmd chrome`
   for Chrome) with its own profile (`%LOCALAPPDATA%\PathBrainLab`), apart from everyday
   browsing, so cache and extensions stay fixed, and with
   `--disable-features=CalculateNativeWinOcclusion --disable-backgrounding-occluded-windows`.
   Without those, the browser marks a covered window, and every window once the screen is
   locked or the display is off, as hidden, and a hidden page never paints. The extension
   flags any lab load that was hidden at any point, or that was drawn less often than every
   50 ms: with the display off, Windows can leave the browser drawing on a slower timer.
3. First time only: on the Extensions page (`edge://extensions`), turn on Developer mode, choose Load
   unpacked and pick the folder. A script can't be relied on for this step. In the
   page that opens press Connect, then press Test it now in the extension's Settings.
   Then press Test while locked, lock the PC and leave it for 6 minutes. It loads the sites
   just after the lock and again later, normally with the display off, without touching
   PathBrain or the firewall. Both lines should show all pages timed, about 17 ms a frame at 60 Hz, and paint
   times close to Test it now's.
4. Keep the desktop awake overnight (sleep off; the display can turn off).

## Keep, freeze, cut

- **Keep:** profiles and the one firewall write path, raw plus a versioned methodology,
  host health, the ring (one challenger seat), Auto-apply, the Verdict card, background
  load, the lab, the field recorder.
- **Switch off (settings):** SQM-off seat, Explore share and prospect seat, portable test
  on every leg.
- **Frozen (December 2026, `frozen.py`), then cut after a clean month:** sweep, experiments,
  baseline test, challenger race, profile test, refresh and Explore start no new sessions; 11 of
  22 pages moved to the Frozen menu group. The duels still import from the race, refresh, profile
  test, fused ranking and weather modules, so cutting those needs that code moved first.
- **Still to freeze or cut:** the hypothesis engine, composite scores, the belief layer. Once the
  lab has a month of data, the NAS browser test can go too.

## Switch-over (needs a yes; each affects the live setup)

1. Deploy this build to the NAS (container restart).
2. Set the desktop up as above.
3. Turn on `lab`; leave `background_load` off (its windows never decide the crown); set the
   ring to one challenger.
4. Run a week, read the lab summary, then build the weekly verdict and start cutting.

## Slow loads and bad sites

`GET /api/lab/loads` (and the card on the Duels page) shows every stored load per site and
profile, with the spread, the outliers and what was left out.

`lab.rule` says how a match is won. `typical` (the default) judges each site's median.
`typical_and_slow` also judges the slowest first and largest paint of each site in a round, and
refuses a win to a profile that is clearly worse on any one site. Either can be tried on past
testing without changing the crown: `GET /api/lab/matchups?rule=typical_and_slow`.
