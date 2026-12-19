# Plan: one loaded A/B test

PathBrain answers one question: **which shaper setting makes the house feel fastest?**
"Fastest" means first paint and largest paint on real sites, not Mbps.

## Why the old tests couldn't answer it

Every test ran overnight on an empty link. fq_codel only acts when a queue forms, and an
empty link never forms one, so profiles measured within noise of each other (Dec 1: 29
measures within 3% across 9 matches). The effect felt in the day (quantum 500 up / ~7000
down) is a page loading while something else uses the line.

## The test

1. **Background load during every round** (`background_load.py`, built, off by default):
   a 25 Mbps paced stream (a TV playing video), a 50 MB full-speed download every 30 s
   (an app update) and a 10 MB full-speed upload every 20 s (a phone backing up photos).
   The bursts are what build a queue; the stream alone would not. The same recipe runs for
   both sides, so the night is no longer empty and the ring can stay at night, with no
   daytime firewall writes.
2. **Two sides only:** the crown against one challenger, back to back (the ring with one
   challenger seat). Back-to-back rounds cancel time-of-night drift, so no weather index.
3. **Two numbers:** median FCP and median LCP per round, over the methodology's site set.
4. **Comparability:** a new methodology version declares `condition: "load:<recipe id>"`.
   Idle runs, other recipes and rounds where the mix fell short are quarantined by the
   existing gate (`methodology.comparability`, `CONDITION_MARKER`). Raw is untouched.
5. **Verdict once a week:** for each back-to-back pair, challenger minus crown. Switch only
   if both the FCP and LCP median paired differences favour the challenger, by at least
   3%, with a bootstrap 95% interval that excludes zero. Otherwise keep. The card says
   "keep" or "switch" and how many ms faster.
   Size: at ~3 minutes a round, a night gives ~150 rounds (~75 pairs), so a week gives
   ~500 pairs, enough to see a 3% paired difference at the noise seen on Dec 1.
6. **Between experiments:** the same loaded test once a week on the live profile alone, as
   a "nothing got slower" check against its own last month.

## Real browsing (field recorder extension)

Already built (`extension/`, v0.2.0): Manifest V3, loads unpacked in Chrome
(`chrome://extensions`) as well as Edge. It records TTFB, FCP, LCP, CLS and long tasks per
full page load, hostname only, on an allowlist of sites, and posts batches to
`POST /api/field/records` with a LAN token and a fixed extension origin.

What it is for: the before/after check on each switch, and the weekly regression check, on
the browsing a person actually does. It is not an A/B input (device, Wi-Fi and sites vary).

Gap to fix: ingest stamps a record with the live profile only when no firewall write has
happened since the crown follower's last check, so after a night ring most records carry
no profile. Fix: keep the raw record as is and attribute it at read time from a profile
timeline (each write's resulting fingerprint, plus each crown check).

## Keep, freeze, cut

- **Keep:** profiles and the one firewall write path, the browser sensor, raw plus a
  versioned methodology, host health, the ring (one challenger seat), Auto-apply, the
  Verdict card, background load, the field recorder.
- **Switch off (settings):** SQM-off seat, Explore share and prospect seat, portable test
  on every leg.
- **Freeze, then cut after a clean month:** sweep, experiments, baseline test, challenger
  race, profile test and refresh (each writes the firewall outside the ring), the
  hypothesis engine, the weather index, composite scores, belief layer, 16 of 22 pages.

## Switch-over (needs a yes; each affects the live setup)

1. Deploy this build to the NAS (container restart).
2. Turn on `background_load` and set the ring to one challenger.
3. Publish the loaded methodology (changes what Auto-apply follows).
4. Run a week, read the first verdict, then start cutting.
