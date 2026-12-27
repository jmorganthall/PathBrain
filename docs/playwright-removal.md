# What goes when Playwright goes

Nothing here is deleted yet. It waits for the NAS's Edge to do well beside the PC on trial nights
(`docs/edge-container.md`). Line counts are from main on 2026-12-27.

## Decide first

Deleting the page loader ends the NAS's own page loads. Three things still live on them:

1. **The Away test's home reference.** `plugins/benchmark_portable.py` borrows the same Chromium
   (`BrowserBenchmark.borrow_browser`). It has to move to the NAS's Edge, or home runs come only
   from a person's own browser.
2. **Scores.** Every methodology's crown metrics are browser metrics, so a run without them gets no
   axis or Overall score. The Dashboard, Scores over time, Overall ranking and Settings Impact keep
   their history and stop getting anything new.
3. **The old ring's NAS legs** (`duel.py`). With a PC free the race already measures on the PC alone
   (`pc_leg`). With none free it falls back to the NAS, and would have to wait instead.

## Goes completely

| File | Lines | Why |
|---|---|---|
| `plugins/benchmark_browser.py` | 947 | The page loader. First move `compute_navigation_metrics` and `extract_paint_metrics` to `interpret/`: `derive.py` needs them to read old runs. `warm_load_wanted` has no other use. |
| `browser_procs.py` | 358 | Counts and kills leaked Playwright and Chromium processes. |
| `tests/test_browser.py`, `test_browser_leak.py`, `test_browser_recycle.py` | 753 | They test the two files above. Keep the cases for the two moved functions. |
| `playwright==1.44.0` in `requirements.txt` | 1 | |
| `mcr.microsoft.com/playwright/python` in `Dockerfile` | 1 | See "The image" below. |

## Goes in part

| File | Lines | What goes, what stays |
|---|---|---|
| `resource_guard.py` | 304 | Goes: clearing up orphaned browsers and recycling Chromium. Stays: holding scheduled work when the server is short of memory. |
| `probes.py` | 272 | Goes: closing a browser on the thread that opened it. Stays: the time limit on ping, DNS, TCP, TLS and HTTP. |
| `main.py` | | The browser and process counts in the health answer. |
| `config_store.py`, `pages/Config.tsx`, `pages/Methodology.tsx` | | The `browser` section and its form. `methodology.py` reads its site list and browser settings to tell two rubrics apart, so stored configs stay readable. |
| `devices.py` | | The "page loads (headless browser)" line of the NAS's row. |
| `runner.py` | 1,690 | The browser's own iteration cap and warm chunks. |
| `docker-compose.ghcr.yml` | | The 4 GB limit is sized for Chromium. |

## Could go, but reads history

These only say whether the NAS's browser was healthy. With no new NAS page loads they have nothing new
to judge, but old results are still filtered by them. They go when the old scores do.

| File | Lines | Who still asks |
|---|---|---|
| `instrument_drift.py` | 946 | A card on the Methodology page, and `evidence.py`. |
| `instrument_health.py` | 788 | `ranking.py`, `overall_ranking.py`, `runner.py`, `database.py`, the research export. |
| `host_pressure.py` | 320 | `runner.py` and `duel.py`. |
| `host_adjust.py` | 300 | `duel.py` and `ranking.py`, for the ring's NAS legs. |
| `idle_audit.py`, `warm_agreement.py` | 131, 232 | The Methodology page. |

## Stays

- `interpret/smoothness.py` (713 lines). The architecture review counted it as deletable, but the Away
  test uses it (`interpret/portable.py`), and so does reading old raw. The PC's own loads don't:
  their smoothness comes from `interpret/visual_fill.py`.
- `interpret/derive.py` and `interpret/waterfall.py`: old raw is never rewritten, so it has to stay
  readable. Pillow stays with them, for the old filmstrips.
- Ping, DNS, TCP, TLS and HTTP: they never used the browser.
- Every stored run and score.

## The image

The Playwright image is also where Edge gets what it needs today: the browser libraries, fonts,
`Xvfb` and the `pwuser` account (`edge_container.py` brings only Edge itself). So the change is:

1. PathBrain moves to a plain Python image plus `tini`.
2. The Edge container gets an image of its own with those libraries, `Xvfb` and an ordinary user, and
   the build publishes both.
3. The compose block changes to the new image, one paste for the person who runs it.

## Order

1. Trial nights, and a yes from Josh.
2. Let the NAS's Edge into real tests: drop `PcKey.trial` for it.
3. Move the Away test's home reference.
4. Stop the NAS's page loads, with the code still there, for a week.
5. Delete "Goes completely" and "Goes in part", with the image change, in one release.
