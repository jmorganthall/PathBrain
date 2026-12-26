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
   every minute. When a window is open and the desktop has been idle 5 minutes, it opens a
   window of its own, loads the lab sites twice each, and posts the timings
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
6. **Head to head, every metric on its own** (`lab.head_to_head`, `GET /api/lab/head-to-head`).
   Back-to-back windows of two profiles pair up. In each pair, every lab metric (largest and
   first paint, latency under load, time to first byte, layout shift, blocking time, long
   tasks) is won separately, and the pair keeps both sides' medians.
7. **The rule is an input, not stored.** Pairs are judged from raw each time, so a new rule
   re-judges all past testing. Default rule: the paint intersection (each side's percent gap
   behind the faster largest paint and the faster first paint, combined as
   sqrt(gap_lcp^2 + gap_fcp^2); smaller wins), then latency under load on a tie.
   `GET /api/lab/standings` ranks every profile by the same distance to the best-of-both point.
8. **Not wired to Auto-apply.** Auto-apply still follows the ring's Verdict. Pointing it at
   the lab rule is part of the switch-over and needs a yes.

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

1. A separate Chrome profile used only for testing, so its cache and extensions stay fixed.
2. Start that profile with
   `--disable-features=CalculateNativeWinOcclusion --disable-backgrounding-occluded-windows`.
   Without them, Windows reports a covered or locked window as hidden, and a hidden page
   never paints (those loads are dropped as `hidden_before_paint`).
3. Load `extension/` unpacked there, keep the lab sites on its site list, set the PathBrain
   address and token, turn on Lab mode and name the device.
4. Keep the desktop awake overnight (sleep off; the display can turn off).

## Keep, freeze, cut

- **Keep:** profiles and the one firewall write path, raw plus a versioned methodology,
  host health, the ring (one challenger seat), Auto-apply, the Verdict card, background
  load, the lab, the field recorder.
- **Switch off (settings):** SQM-off seat, Explore share and prospect seat, portable test
  on every leg.
- **Freeze, then cut after a clean month:** sweep, experiments, baseline test, challenger
  race, profile test and refresh (each writes the firewall outside the ring), the
  hypothesis engine, the weather index, composite scores, belief layer, 16 of 22 pages.
  Once the lab has a month of data, the NAS browser test can go too.

## Switch-over (needs a yes; each affects the live setup)

1. Deploy this build to the NAS (container restart).
2. Set the desktop up as above.
3. Turn on `lab` and `background_load`; set the ring to one challenger.
4. Run a week, read the lab summary, then build the weekly verdict and start cutting.
