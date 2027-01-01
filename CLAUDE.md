# CLAUDE.md — PathBrain developer guide

PathBrain finds out which firewall (SQM) settings make real web pages load best at home, by testing
two settings **profiles** back to back on a real PC and keeping every page load. What counts as
"best" is a rule applied to the stored tests afterwards, so the rule can change any day without
retesting. The questions are first paint (FCP), largest paint (LCP) and smoothness, on an ordinary
connection. Performance on an overloaded line is not the goal.

## How it works now

1. **PathBrain switches settings and keeps the books. A device does the measuring.** The browser
   extension (`extension/`) in everyday Edge on a PC asks for work, loads the test sites, and posts
   what each load measured.
2. **Every load is kept as sent**, in `lab_samples` (`lab.store_batch`). Whether it counts is decided
   when it is read, with a reason in words (`lab.why_not_counted`). Being slow is never a reason.
3. **The pair is the fact.** Two profiles measured one right after the other on the same device,
   connected the same way, are a pair. It is written to `lab_pairs` when it is run (`lab_pairs.record`):
   which two tests, on which device, in what order and why. It never says who won. Judging reads that
   table and never works out for itself which tests belong together. Each site is compared only with itself.
4. **The winner is a calculation.** It is worked out from raw loads on every read, under the rule in
   force. It is never a permanent fact about a profile. `head_to_head_rank.scale` puts every profile on
   one scale from all pairs, and `lab.decide` takes the one in front.
   The standard rule is FCP x LCP. Josh can pick any measure, or several multiplied (`grade_rule.py`),
   which only decides after Josh is shown its winner and presses.
5. **There is always a winner.** Whoever is in front has it, by any margin, and it moves when the lead
   moves (Josh, 2026-12-27: "If a pair is 0.001% better, crown it. If that changes later, move it
   back"). Switching costs nothing. Never add a minimum lead, a minimum number of pairs or a wait for
   certainty, and never write "no winner", "not settled" or "too close". Every
   back-to-back pair counts, light tests too, so any profile can win.

**Smoothness** is read in ms from the page fill the extension records: the wait after first paint and
the longest freeze (`interpret/visual_fill.py`). Both are shown and can be ranked by. The
standard rule doesn't weigh smoothness; `lab._judge` still reads it to steer testing.

The word "crown" in the code means "the profile the current rule picks from the pairs". It is an
output of steps 3 to 5. Tell Josh results in milliseconds per measure, not as a blended score.

**Who picks the winner today:** with `lab.decides_crown` on, the PC's pairs (`lab.decide`). With it
off, which is only the shipped default, the older night race on the NAS (`crowning.resolve`).

**The old engine is still here.** Before the PC, a headless browser on the NAS measured pages and a
versioned methodology scored them (Responsiveness / Smoothness / Speed / Overall). With the PC
deciding, those scores are retired: they stay readable, they only suggest what the PC tests first
(`pc_order.py`), and they are never evidence for a win. Never mix NAS and PC loads in one number.
Most of the backend's lines belong to that engine, so a file's size says nothing about its
importance. Don't extend it.

### Where it is heading

Not merged when this was written (2026-12-27). Check the code before relying on any of it, and when
one lands, move it into the rules above in the same PR.

- **The NAS as one more device.** Edge with the same extension already runs in its own container
  (`edge_container.py`, `docs/edge-container.md`), on trial: only Force test now and trial nights (`nas_trial.py`) use it, and its loads
  count toward nothing (`LabSample.trial`). If it proves itself, the headless browser goes.
- After those: retiring `duel.py`, which only runs the night when `night.takes_over` says no.

## Layout

- `backend/pathbrain/` — FastAPI app; `backend/tests/` — pytest suite; `extension/` — the Edge
  extension that measures; `frontend/` — React/MUI app, built into the backend image.
- `docs/numbers.md` — the numbers Claude picked, for Josh to review. `docs/methodology.md` — the old
  engine's scoring. `docs/history/` and `docs/plan-*.md` are history: the code and this file win.

The head-to-head engine (`backend/pathbrain/`):

- `lab.py`, `domain/lab.py` — store loads, say which count, judge, decide.
- `lab_pairs.py` — the stored pairs: written by the race, all-day testing, the night and the first look, read by
  every judge, and filled in from older tests at the start.
- `desktop.py` — which PC is there and whose turn it is (while a session runs, the next PC asks for
  work every second, else every 5); `devices.py`, `testing_hours.py`,
  `pc_rank.py`, `pc_links.py`, `pc_keys.py` — the PCs, their hours, speed, connection and keys.
- `test_queue.py` — the one queue of tests on a PC: whose turn it is, switching, measuring, stopping,
  and putting Josh's settings back. All-day pairs (`allday.py`), the first look (`first_look.py`),
  NAS trial nights (`nas_trial.py`), the staggered loading test (`stagger_trial.py`), the SQM off match (`off_match.py`), the line-up (`line_up.py`), the night (`night.py`) and Force test now (`forced_test.py`) are
  its sources: they only say which profile they want next. A new kind of test is one more source.
  With the PC not deciding, or `night.light_first` off, the old night race (`duel.py`, through
  `runner.py` or `pc_leg.py`) runs instead and hands out its own turns; nothing else may
  (`test_test_queue.py`).
- `night.py` — head-to-heads on the PC, and light tests for profiles it never tried.
- `matchmaking.py` — what is tested next, by night and by day, from what the PC measured: number one
  races the field, the closest first, and the next one only when it has met everyone. The top, the
  challengers and untested profiles share the time (`testing_time` config), and the same two rest 8
  hours before they meet again (`test_night.py`).
- `head_to_head_rank.py` — the one scale: the winner, the table, both charts and the matchmaking read it; `grade_rule.py` — the rule in force.
- `pc_order.py`, `known_good.py` — the old race's line-up, and which settings may be switched by day.
- `results_table.py`, `lab_loads.py`, `lab_arrivals.py` — what the pages show.
- `verdict.py` — the one read of "who wins now"; `crown_follower.py` — Auto-apply, which follows it.

Shared:

- `firewall_write.py` — the only firewall write path; `firewall_guard.py` — its guard and ledger;
  `link_watch.py` — did a write interrupt the connection; `providers/` — `opnsense.py`, `mock.py`.
- `shaper_fields.py` — the shaper-field registry (identity / writable / sweepable).
- `coordinator.py` — the apply-firewall + benchmark lock; `job_queue.py` — the one queue.
- `config.py` — env-only infra config; `config_store.py` — DB-backed runtime config.
- `models.py` / `database.py` — ORM and DB session; `main.py`, `api/routes_*.py` — the app.

The old NAS engine: `runner.py`, `plugins/`, `interpret/`, `raw_access.py`, `metrics.py`,
`methodology.py`, `scoring/`, `crowning.py`, `overall_ranking.py`, `pooled_field.py`,
`instrument_health.py`, `host_pressure.py`, and the frozen tools (`frozen.py`). `duel.py` runs the
night race, so it can't be deleted yet. The lab judges with its own statistics (`lab_stats.py`).

## Commands

```bash
# Backend tests (from backend/)
cd backend && pip install -r requirements-dev.txt && python -m pytest

# Run backend (dev)
cd backend && uvicorn pathbrain.main:app --reload --port 8000

# Frontend (dev, proxies /api -> :8000)
cd frontend && npm install && npm run dev

# Frontend build (must pass before commit)
cd frontend && npm run build

# Full stack via Docker
docker compose up --build   # -> http://localhost:8000
```

## Rules

### Two habits for every change

- **Say what it removes**, not only what it adds. If it removes nothing, say why the old way has to
  stay. The PR template has a section for it.
- **List every number you picked.** A threshold, count, wait or default that Josh did not choose gets
  a row in `docs/numbers.md`, in the same PR. `test_numbers_doc.py` checks each row against the code.

### Page loads, pairs and wins

- **Never change or delete a stored load.** Bad data is left out when it is read, with a reason.
  The database refuses it for `lab_samples` and `lab_pairs` (`database._protect_lab`), and
  `lab.store_batch` skips a load it already has (`test_lab_pairs.py`).
- **A load says what measured it:** extension version, browser and the site list in force. A pair whose
  two halves are known to differ in one of them is left out. Loads from before the stamps count.
- **One look-back,** part of the rule in force (`grade_rule.look_back`). Without one, every pair counts.
- **One rule says whether a load counts:** `lab.why_not_counted`. Every usable load counts for its
  profile; only head-to-heads may leave one out, because it has no partner
  (`test_lab_loads.py::test_a_forced_tests_loads_count_for_the_profile_but_never_in_a_head_to_head`,
  `test_first_look.py::test_it_can_never_pass_for_a_head_to_head`).
- **Pairs stay fair:** same device, same connection, same way of opening pages, same load on the
  line, close in time, equal numbers of loads (`lab_pairs.py`, `test_lab_flags.py`,
  `test_lab.py::test_loaded_and_ordinary_windows_never_mix`).
- **A head-to-head counts only if every page loaded in both tests** (Josh, 2026-12-28). A page that failed
  or stalled (`lab.STALLED_MS`) leaves the pair out, and it is run again once (`lab.hiccup`,
  `test_queue.there_and_back`, `test_lab_flags.py`). The good loads still count for
  their profile. A page the PC only drew too slowly did load: that load and its match are left out, not the pair.
- **Measures are judged apart** (`test_lab.py::test_each_metric_is_judged_on_its_own_and_a_split_is_a_trade_off`).
  What a person is shown and what wins is the rule in force, and nothing changes the rule in force but Josh's press
  (`grade_rule.use`, `test_head_to_head_rank.py`).
- **Store no derived result.** A cache is fine if it can be emptied safely. A new measure is one
  reader in `lab._FROM_RECORD` and one name in `domain/lab.py`, and re-judges all past pairs.
- **A winner is shown with its rule and its lead** in ms per measure (`Verdict.lead`,
  `test_lab_verdict.py`). `HeadToHead.leader` is who is ahead in one match; `winner` is the stricter
  test, which only steers testing.
- **One read says who wins:** `verdict.current()` or `GET /api/verdict`. A page or engine doesn't work
  out its own winner (`test_archguard_chain.py`). A ranking by another rule is fine, if it names the
  rule and moves nothing.
- **Only Auto-apply leaves a new profile on the firewall by itself** (`crown_follower.py`, off by
  default): whoever is in front on the PC, by any margin. One that runs the line slower than now waits for
  Josh's press. Every test puts the settings back.
- **Unmeasurable is absent, never 0**
  (`test_methodology.py::test_unmeasurable_crown_metric_is_quarantined`).

### Firewall write path

- **Every firewall write goes through `firewall_write.py`**, which calls the provider; an AST
  scan refuses any other caller
  (`test_firewall_write.py::test_no_module_writes_the_firewall_except_through_firewall_write`).
  No new write path.
- **`firewall_guard.before_write` refuses non-writable fields** and ledgers every write
  (`test_firewall_guard.py`). A field PathBrain never writes is never offered either
  (`test_no_unwritable_field_is_offered.py`; `flows` stays out: `test_shaper_fields.py`).
- **Writes snapshot and restore** (baseline persisted and reconciled on startup), or are
  explicitly armed (`crown_follower.py`).
- **Apply + benchmark sessions hold the `coordinator.py` lock** (`test_coordinator.py`);
  `runner.execute_run` re-reads the fingerprint after a run and fails it on drift.
- **A timed-out write is never reissued**
  (`test_firewall_guard.py::test_a_timed_out_write_that_took_is_verified_not_reissued`).
- **PRs that touch the firewall path need the `## Firewall interaction` section** of
  `.github/pull_request_template.md` (writes per session before/after, on a timeout, on a
  reboot), measured with `backend/tests/faults.py`'s `FaultyProvider`. CI asks for it
  (`.github/workflows/firewall-gate.yml`) and finds the files that write by itself
  (`scripts/firewall_files.py`, `test_firewall_gate.py`), so there is no list to keep up.

### Engines and config

- **User-triggered sessions go through `job_queue.submit()`**, never a 409 for a busy
  pipeline; return the standard placement block, register a starter in
  `job_queue.register_engines`, and drive it from the frontend with `useQueuedAction`
  (`test_universal_queue_contract.py`, `test_queue_durability.py`).
- **Frozen tools start nothing:** sweep, experiment, race, profile test, refresh, baseline test and
  Explore are gated by `frozen.py` (`frozen.refuse` in the engine, `frozen.guard` on the route; 423).
  Do not route around it (`test_frozen.py`).
- **A setting the extension needs is sent by PathBrain** with its work (`lab.pages`), so a changed
  number needs no new extension version (`test_lab_extension_contract.py`).
- **Config:** runtime config is DB-backed via `/api/config` (`config_store.py`); infra config
  (DB URL, OPNsense creds) is env-only (`config.py`).
- **Timestamps are stored UTC**; the frontend parses them with `parseApiDate`
  (`frontend/src/utils/format.ts`).
- **Log every action** with `logging_config.get_logger`.

### The old NAS engine, while it is still here

These keep its stored record honest. They are not where new work goes.

- **Raw is immutable; scores are new rows.** Plugins store raw in `BenchmarkResult.raw`, read only
  through `raw_access.py`; `interpret/` derives; a re-grade adds `Score` rows
  (`test_verify_derivation.py`, `test_regrade.py`).
- **Published methodologies are frozen.** Change scoring by adding a version to
  `METHODOLOGY_REGISTRY`, then re-grade (`test_methodology.py::test_v3_methodology_still_frozen`).
  Its scored views filter through `methodology.is_comparable()` and nothing else.
- **A NAS metric is one entry in `metrics.py`** (`test_metrics.py`), and code reads its scoring legs
  from the methodology, not by name (`test_crown_literal_guard.py`).
- **Plugins never raise for a failed measurement**; they return `success=False` (`plugins/base.py`).

### Automatic checks

- `node scripts/archguard.mjs` (CI: `.github/workflows/archguard.yml`) counts places that work out a
  winner for themselves or let data shapes go untyped. A count may go down (`--lower-baseline`),
  never up. Never raise `.archguard-baseline.json` to pass.
- If a check enforces something this file no longer says, fix the check in the PR that shows it, and
  say so. Don't bend the work to fit it.

### Testing

- `cd backend && python -m pytest` must pass before every PR; a change must not add failures.
- Extension changes also pass `node --test` in `extension/` (`test_extension_js.py` runs it).
- Frontend changes also pass `cd frontend && npm run build`.
- Pin a behaviour with an executable test, not a comment. Use `backend/tests/faults.py` for
  firewall fault cases and `providers/mock.py` instead of a real firewall.
- Never run anything against a real network device from a dev session or test.

### PR style

- Fill in `.github/pull_request_template.md`: what changed, what it removes, the numbers you picked,
  the evidence (measured, not asserted), follow-through, Firewall interaction when required, and
  the test that pins it.
- One focused change per PR. Narrative and rationale go in the PR body or `docs/history/`,
  not in this file.
