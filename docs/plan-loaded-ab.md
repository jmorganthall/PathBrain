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
6. **Head to head, each metric on its own** (`lab.head_to_head`, `GET /api/lab/head-to-head`).
   Back-to-back windows of two profiles pair up. In each pair, largest paint, first paint and
   latency under load (the background load's once-a-second probe) are each won separately,
   and the counts are kept per metric. The pair goes to whoever won largest paint; a tie
   there falls to first paint, then latency. No blended score.
7. **Verdict once a week (next step, not built).** Switch only if the challenger wins most
   pairs and its median largest-paint gap is a clear win; otherwise keep.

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
