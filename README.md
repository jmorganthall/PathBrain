<h1 align="center">PathBrain</h1>

<p align="center">
  <b>Finds the firewall settings that make real web pages load best at home.</b><br>
  Two settings profiles, back to back, on a real PC. Every page load kept.<br>
  Built for OPNsense traffic shaping (FQ-CoDel / SQM).
</p>

<p align="center">
  <img alt="OPNsense" src="https://img.shields.io/badge/firewall-OPNsense-D94F00?logo=opnsense&logoColor=white">
  <img alt="SQM" src="https://img.shields.io/badge/SQM-FQ--CoDel-blueviolet">
  <img alt="Python" src="https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/UI-React%20%2B%20MUI-61DAFB?logo=react&logoColor=black">
  <img alt="Docker" src="https://img.shields.io/badge/deploy-Docker-2496ED?logo=docker&logoColor=white">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green">
</p>

---

## What is PathBrain?

PathBrain answers one question: **which firewall settings make real web pages load best in your
home?** It tests two settings profiles back to back on a real PC, keeps every page load, and works
out the winner from those pairs.

It looks at how pages feel on an ordinary connection:

- **First paint (FCP)**: when something first appears.
- **Largest paint (LCP)**: when the main content is there.
- **Smoothness**: how steadily the page fills in, in milliseconds: the wait after first paint and the
  longest freeze. Both are shown. Layout shift still decides until you choose one of them.

It is not a ping, throughput or bufferbloat test. How the line behaves when it is overloaded is out
of scope.

The first-class integration is **[OPNsense](https://opnsense.org/)** traffic shaping (FQ-CoDel /
SQM). The provider layer is pluggable.

> **Philosophy:** Empirical. Never assume. Never rely on folklore. Measure two things under the same
> conditions, keep the raw data, and don't call a winner before the data does.

### How a winner is found

1. **PathBrain switches the settings. A PC does the measuring.** A small extension in Microsoft Edge
   ([`extension/`](extension/README.md)) loads a list of real sites and sends PathBrain what each
   load measured.
2. **Every page load is kept as it was sent.** A load that can't be used, such as one while the PC
   was busy or behind a sign-in page, is left out with the reason shown. A slow load is a result, so
   it always counts.
3. **Two profiles measured one right after the other on the same PC make a pair.** Each site is
   compared only with itself, so a slow day for one site doesn't count against a profile.
4. **Wins are worked out from the stored pairs, under a rule.** Today first paint, largest paint and
   smoothness are judged separately. A profile wins when it is clearly better on one and clearly
   worse on none. If the two paints split, the profile clearly nearer both bests can still win.
   Because the pairs are raw, changing the measure or the rule re-judges all of them with nothing
   retested. **Profile standings** ranks profiles by any measure, or several multiplied, and lets you
   make that rule the one that decides, after showing you who would win.
5. **No winner is named before the pairs settle it.** Too few pairs, ties and trade-offs are shown as
   that, and the settings in use stay.

The answer is `GET /api/verdict`, and every page reads it. **Auto-apply**, off until you turn it on,
keeps the firewall on that answer. Every other test puts your settings back.

PC testing is off by default (`lab.enabled`), and so is letting it pick the winner
(`lab.decides_crown`). While `decides_crown` is off, the winner comes from the older engine below.

### The kinds of PC test

| Test | What it is for | Can it pick the winner? |
| --- | --- | --- |
| Night race | Head-to-heads in the hours you set, untried profiles first when all-day testing is on | Yes |
| All-day testing | The profiles that look best on the PC against each other, whenever a PC is free in its hours | Yes, from idle hours |
| First look | One quick test each for many profiles, to see where to look next | No |
| Force test now | The settings that are live, on one PC, right away | No, but its loads count for the profile |

All of them are on the **Devices** and **Duels** pages. Results land on **Profile standings**.

### The older engine on the NAS

PathBrain began by measuring with a headless browser on the machine it runs on, and scoring runs as
Responsiveness, Smoothness, Speed and Overall. That engine is still here. While a PC decides, its
scores are retired: they stay readable, and only suggest which profile the PC tests first. NAS and PC
loads are never mixed in one number. How it scores is in [`docs/methodology.md`](docs/methodology.md),
and its full feature list is in [`docs/history/readme-nas-engine.md`](docs/history/readme-nas-engine.md).

### Frozen tools

Seven tools measured profiles some other way than head to head, so they ship **frozen**: they
start no new session by hand, on a schedule, from the queue, or from another tool. Past
results stay readable, no stored data is touched, and a session interrupted before the freeze
is still restored at startup.

| Tool | `frozen_tools` key |
| --- | --- |
| Shotgun sweep (and its "Apply winner") | `sweep` |
| Experiments | `experiment` |
| Challenger race | `race` |
| Profile test | `profile_test` |
| Profile refresh (including the one a methodology publish used to queue) | `refresh` |
| No-shaper baseline (including its nightly schedule) | `baseline_test` |
| Explore (including its share of each duel window) | `explore`, and needs `profile_test` |

Turn one back on under **Frozen tools** on the Configuration page, or with `PUT /api/config`
`{"frozen_tools": {"sweep": false}}`. A frozen start answers `423` with the reason.

Ten pages moved to a **Frozen** group at the bottom of the menu, each with a line through its
name: Best profile, Trends, Compare runs, Weather, Lever duels, Explore, Shotgun sweep,
Experiments, AI suggestions and No-shaper baseline. The duels still race SQM off on their own
schedule (`duel.sqm_off_every_nights`), using its stored runs. While Explore and profile tests are frozen, a new profile
enters the field by setting it on the firewall and running **Test what's on the firewall now**.

---

## What else works today

- **Devices:** every machine that can test, with its own allowed hours, whether it must be idle, and a
  time left estimated from its own past runs. With several PCs, PathBrain picks the best free one.
- **One guarded path to the firewall:** every write is recorded, a write that timed out is never sent
  again, and `flows`, the one setting found to take the line down, is never written.
- **One queue:** pressing a button while something runs always queues it, and the queue survives a
  restart. One lock keeps two tests from overlapping.
- **Settings put back:** after every test, after an error, and at the next start if PathBrain was
  interrupted.
- **Away test:** a phone or laptop anywhere, compared with home.
- **Updates:** shows when a newer build can be pulled, and installs it through Watchtower without
  cutting off a test unasked.
- **Data export:** the measured record, for analysis elsewhere.

---

## Quick start (Docker)

The whole stack runs as a **single container** — the API serves the built UI.

### Option A — pull the pre-built image (recommended)

A GitHub Action publishes a ready-to-run image to the **GitHub Container
Registry** on every push. No source checkout, no build:

```bash
# Grab just the compose file
curl -O https://raw.githubusercontent.com/jmorganthall/pathbrain/main/docker-compose.ghcr.yml

docker compose -f docker-compose.ghcr.yml up -d
```

Update later with `docker compose -f docker-compose.ghcr.yml pull && docker compose -f docker-compose.ghcr.yml up -d`.
Pin a release by changing `:latest` to a tag like `:v0.1.0`.

> If the GHCR package is **private**, log in once first:
> `docker login ghcr.io -u <you> -p <token-with-read:packages>`.

### Option B — build from source

```bash
git clone https://github.com/jmorganthall/pathbrain.git
cd pathbrain
docker compose up --build
```

Then open **http://localhost:8000**. To test on a PC, open **Devices** in Microsoft Edge on that PC
and press **Connect this browser**.

Persistent state (SQLite DB, snapshots, browser artifacts) lives in the
`pathbrain-data` Docker volume, so it survives restarts and image rebuilds.

### `docker-compose.yml`

The bundled compose file (excerpt) — point it at your firewall by setting the
`PATHBRAIN_*` variables (see [Configuration](#configuration)):

```yaml
services:
  pathbrain:
    build: .                       # or: image: pathbrain:latest
    container_name: pathbrain
    restart: unless-stopped
    ports:
      - "8000:8000"
    environment:
      PATHBRAIN_DATABASE_URL: "sqlite:////data/pathbrain.db"
      PATHBRAIN_LOG_LEVEL: "INFO"
      PATHBRAIN_CONFIG_PROVIDER: "${PATHBRAIN_CONFIG_PROVIDER:-mock}"
      PATHBRAIN_OPNSENSE_URL: "${PATHBRAIN_OPNSENSE_URL:-}"
      PATHBRAIN_OPNSENSE_API_KEY: "${PATHBRAIN_OPNSENSE_API_KEY:-}"
      PATHBRAIN_OPNSENSE_API_SECRET: "${PATHBRAIN_OPNSENSE_API_SECRET:-}"
      PATHBRAIN_OPNSENSE_VERIFY_TLS: "${PATHBRAIN_OPNSENSE_VERIFY_TLS:-false}"
    volumes:
      - pathbrain-data:/data

volumes:
  pathbrain-data:
```

> **Unraid:** the simplest path is the **Docker Compose Manager** plugin —
> create a stack from [`docker-compose.ghcr.yml`](docker-compose.ghcr.yml) and
> drop a `.env` file (copied from [`.env.example`](.env.example)) next to it;
> Compose auto-loads it. Publish port `8000` and keep the single `/data` volume.
> Because PathBrain measures *your* path to the Internet, run it on the network
> you want to tune.
>
> **Resource guardrails.** The compose files set `init: true`, `mem_limit: 4g` and
> `pids_limit: 2048` so a runaway browser is contained inside PathBrain instead of
> taking the host with it. If you run the image some other way (an Unraid template,
> plain `docker run`), pass the equivalents yourself:
> `--init --memory=4g --pids-limit=2048`. The image ships `tini` as PID 1 regardless,
> so zombie reaping never depends on the flags. `GET /api/health/pipeline` reports the
> live process counts (`processes.drivers` should read 0 between measurements).

---

## Configuration

PathBrain separates **infrastructure** config (env-only) from **runtime**
benchmark config (DB-backed, editable live).

### Infrastructure (environment variables)

Copy [`.env.example`](.env.example) to `.env` and edit. Most are prefixed
`PATHBRAIN_` (plus the standard `TZ`).

| Variable | Default | Purpose |
| --- | --- | --- |
| `PATHBRAIN_DATABASE_URL` | `sqlite:///./data/pathbrain.db` | SQLAlchemy DB URL (Postgres later) |
| `PATHBRAIN_ARTIFACT_DIR` | `./data/artifacts` | Browser screenshots / HAR files |
| `PATHBRAIN_HOST` / `PATHBRAIN_PORT` | `0.0.0.0` / `8000` | Bind address / port |
| `PATHBRAIN_LOG_LEVEL` | `INFO` | Log verbosity |
| `TZ` | `UTC` | Local timezone for the experiment **window** hours (and logs) |
| `PATHBRAIN_CONFIG_PROVIDER` | `mock` | `mock` or `opnsense` |
| `PATHBRAIN_OPNSENSE_URL` | — | OPNsense base URL, e.g. `https://192.168.1.1` |
| `PATHBRAIN_OPNSENSE_API_KEY` | — | OPNsense API key |
| `PATHBRAIN_OPNSENSE_API_SECRET` | — | OPNsense API secret |
| `PATHBRAIN_OPNSENSE_VERIFY_TLS` | `false` | Verify the firewall's TLS cert |
| `PATHBRAIN_OPNSENSE_TIMEOUT_S` | `30` | Per-call HTTP timeout (one attempt; calls are retried) |
| `PATHBRAIN_UPDATE_CHECK` | `true` | Check whether a newer build is pullable |
| `PATHBRAIN_GIT_SHA` | — | Build commit, stamped into the image by CI |
| `PATHBRAIN_FIELD_INGEST_ORIGINS` | the field recorder's pinned ID | Origins allowed to call `/api/field/records` cross-origin, comma-separated (that endpoint only) |
| `PATHBRAIN_FIELD_INGEST_TOKEN` | empty | Not needed: PCs get their own key with Connect this browser on the Devices page. A shared token here also lets the extension in, if entered in it by hand. Secret: keep it in `.env` |
| `WATCHTOWER_URL` / `WATCHTOWER_TOKEN` | — | Watchtower HTTP API, for the "Update now" button (deliberately **unprefixed**) |

**Example `.env`:**

```dotenv
# Storage
PATHBRAIN_DATABASE_URL=sqlite:///./data/pathbrain.db
PATHBRAIN_LOG_LEVEL=INFO

# Use the live firewall instead of the mock provider
PATHBRAIN_CONFIG_PROVIDER=opnsense
PATHBRAIN_OPNSENSE_URL=https://192.168.1.1
PATHBRAIN_OPNSENSE_API_KEY=your_api_key_here
PATHBRAIN_OPNSENSE_API_SECRET=your_api_secret_here
PATHBRAIN_OPNSENSE_VERIFY_TLS=false
```

> **OPNsense permissions.** Create the API key/secret under **System → Access →
> Users → (your user) → API keys**. The user needs **traffic-shaper read** access
> (page privilege **"Firewall: Shaper"**, and/or **"System: Settings: Traffic
> Shaper"**), or use an admin account — without it discovery returns 403. Everything
> that measures a *different* profile than the one you're on additionally **writes** to
> the shaper (`setPipe` + `reconfigure`): profile tests, the challenger race, the duel
> ladder, lever sessions, profile re-runs, the Shotgun Sweep, the experiment engine, the
> config write-test, and the baseline test (which toggles the pipes off and back on).
> Each snapshots the baseline and restores it — always, including on startup after an
> interrupted session — and the experiment engine is disarmed + dry-run by default. The
> only deliberately one-way writes are the supervised "Apply this profile" and, once you
> arm it, **Auto-apply**: being on the winning profile *is* the intended steady state, so there's
> nothing to restore.

### Runtime (DB-backed, edit on the Config page or `PUT /api/config`)

All of this is stored in the database and deep-merged over defaults, so the first
run needs no setup:

- **Benchmark targets** — ICMP/DNS/TCP/TLS/HTTP/browser hosts & URLs. While a published
  methodology owns the site list and browser client, the corresponding editors go read-only
  and point at the Methodology page — changing what you measure is a **publish**, not a config
  edit.
- **`iterations`** — suite repeats per run; each headline metric is the **median**.
- **`measurement`** — `methodology_only` (default on): skip every plugin the current
  methodology doesn't require, and lift the browser's per-plugin cap so every iteration
  measures the crown.
- **`monitoring`** — `enabled`, `interval_minutes`, `run_timeout_minutes` (watchdog),
  `probe_timeout_minutes` (the deadline after which a wedged probe is abandoned).
- **`correlation`** — `significant_change_pct`, `min_iterations` (default 15; the
  total-iterations bar a profile must clear to count as confident), `crown_tie_sigma` and
  `crown_tie_min_margin` (when a lead is a real lead rather than a photo finish),
  `crown_window_iterations` (the "Overall (recent)" drift lens).
- **`instrument`** — the instrument-health gate: `enabled`, `strained_ratio`,
  `degraded_ratio`, `min_quantities`, `baseline_runs`. Price a threshold with
  `GET /api/methodologies/instrument-health` before moving it.
- **`browser`** — the client (`headless_mode`, `user_agent`, `viewport`, `locale`,
  `timezone_id`, `hide_automation`), `iterations`, `networkidle_timeout_s`, `warm_loads`
  (the repeat-visit load), and recycling (`recycle_after_pages` / `recycle_after_minutes`).
- **`duel`** — the night race: schedule (`enabled`/`hour`/`minute`/`timezone`/`duration_minutes`,
  or `continuous` + `continuous_gap_minutes`), the ring (`seats`, `belt_every`,
  `iterations_per_round`, `settle_seconds`, `browser_only`), and the stopping rule — pick a
  **preset** (snap / quick / balanced / strict, each labelled with its *measured* behaviour)
  rather than hand-editing `p1`/`alpha`/`min_pairs`/`max_pairs`, since "when is someone the
  winner?" is one question that had been spread across six interacting fields nobody could
  reason about together.
- **`frozen_tools`** — one switch per [frozen tool](#frozen-tools); `true` means it may not
  start a session.
- **`crown_follow`** — `enabled` (arm Auto-apply's firewall write), `ranking` (display order of
  the standings), `interval_minutes` (the backstop full check). A stored `policy` is ignored.
- **`lab`** — testing on PCs: `enabled`, `sites`, `loads_per_site`, `decides_crown` (off by default),
  `smoothness_metric`, `rule` (how a match is won) and `pages` (how a PC loads pages). How far back
  pairs count is part of the rule picked on Profile standings.
- **`baseline_test`** — the nightly SQM-off test: `enabled`, `hour`, `minute`, `iterations`,
  `settle_seconds`.
- **`portable`** — the Away test's recipe, `min_home_runs`, `home_ip`/`home_ipv6_prefix`
  overrides, and `enabled`/`iterations` for the in-suite `portable` plugin.
- **`trends`** — `lookback_days`, `window_hours`, `min_samples` (historical baselines).
- **`rubric_version` / `methodology_version` / `weights` / `thresholds`** — the scoring
  rubric. After editing, **re-grade history** to keep the timeline comparable.
- **`experiment`** — `enabled`, `dry_run`, `auto_promote`, `param`, `candidates`,
  `window` (days/hours, container `TZ`), `dwell_minutes`, `min_trials_per_value`,
  `improve_pct`. Disarmed + dry-run by default.

Run results show per-metric **median ± stdev** and a confidence band; an ETA is estimated
from the *recent* per-iteration cost (recent-first, iteration-weighted median), because after
anything changes what a run does, a run from ninety minutes ago describes a different job.

---

## API reference

Interactive docs are served at `/docs` (Swagger) and `/redoc`. Base path: `/api`.

Grouped by area; this is the useful subset, not the full surface. In paths, "crown" is the older word
for the profile that wins now.

**Testing on PCs**

| Method & path | Description |
| --- | --- |
| `GET /api/verdict` | Who wins now, why, and its history |
| `GET /api/lab/matchups` · `…/head-to-head` | Every two profiles that met back to back, judged / one match |
| `GET /api/lab/loads` · `…/arrivals` | Every page load with what was left out and why / newest first |
| `GET /api/lab/ranking` · `GET /api/lab/grade-rule` · `POST` | Rank by any measure / the rule that decides, and choosing it |
| `GET /api/results-table` | One row per profile, opening to its sites |
| `GET /api/devices` · `POST /api/devices/force` | The machines that can test / test one now |
| `GET /api/allday` · `PUT` | All-day testing |
| `GET /api/first-look` · `POST` | The first look |

**Runs, scoring & the methodology (the older engine)**

| Method & path | Description |
| --- | --- |
| `POST /api/run` | Trigger a benchmark suite (body: optional `iterations`) |
| `POST /api/runs/{id}/cancel` | Cancel a run — takes effect before the next iteration |
| `GET /api/runs/estimate` | Per-iteration cost from recent runs (ETA), with the tier it used |
| `GET /api/results/latest` / `…/{id}` | Latest / specific run detail (poll while running) |
| `GET /api/history` / `…/count` / `…/series` | Paginated runs / total / time-series for charts |
| `GET /api/history/dump` | Consolidated JSON of the last `limit` runs incl. raw observations |
| `GET /api/score/{id}` / `…/rolling` / `…/weights` | Run score / windowed median + IQR / weights |
| `POST /api/score/regrade` | Re-score history under the current methodology (background job) |
| `POST /api/score/rescore` · `…/rederive` | Re-grade from cached scalars / re-derive from raw |
| `GET /api/methodologies` / `…/{version}` / `…/current` | Published versions and their frozen definitions |
| `POST /api/methodologies/set-current` | Pin / adopt / clear the active methodology version |
| `POST /api/methodologies/sites` | Publish the site list + browser client (forks a version) |
| `POST /api/methodologies/reanchor` | Fork the current version with one threshold tightened, then re-grade |
| `GET /api/methodologies/instrument-health` | Price the instrument-health gate: baseline, spread, runs each threshold would quarantine |
| `GET /api/methodologies/instrument-drift` | Did the *measurement* get slower, and does it move a graded number? |
| `GET /api/methodologies/warm-agreement` | Cold vs warm (repeat-visit) crown: do they rank the field the same? |
| `GET /api/methodologies/idle-audit` | The smallest post-load settle that would still have caught every late LCP |
| `GET /api/runs/{id}/verify-derivation` | Read-only audit: re-derive from raw and diff against what's stored |

**Profiles and the old standings**

| Method & path | Description |
| --- | --- |
| `GET /api/settings/profiles` | Per-profile scores, crown metrics, heirs, ties, weather, outliers |
| `GET /api/settings/impact` | Significance of the latest settings change |
| `GET /api/settings/crowns` | The Verdict with the other judges beside it as evidence |
| `GET /api/settings/crown-follow` · `POST` · `…/sync` | Auto-apply state + churn ledger / arm it / check now |
| `GET /api/settings/profiles/{fp}/why` | Where a win lives: by crown leg, navigation phase and site |
| `PUT /api/settings/profiles/{fp}/name` | Rename a profile's call sign |
| `GET /api/settings/weather-sensitivity` | Covariate × crown-metric correlations + the variance decomposition |
| `GET /api/trends/heatmap` / `…/relative` | Day-of-week × hour-of-day baselines / "vs typical" |
| `GET /api/settings/export/optimizer` | Profile-centric export + the server-computed settings→outcome map |

**Sessions that touch the firewall** (all queue; all snapshot and restore; the sweep, experiment, race,
profile-test, refresh and baseline starts answer `423` while [frozen](#frozen-tools))

| Method & path | Description |
| --- | --- |
| `GET /api/queue` · `POST /api/queue/{id}/cancel` | The one "can I start?" read / drop a queued ticket |
| `GET /api/schedule` | What is scheduled to run next, across every engine |
| `POST /api/settings/test-profile` · `…/queue` · `…/{id}/cancel` | Test a profile (top-up or exact) / who's waiting / cancel |
| `POST /api/settings/test-settings` · `…/apply-settings` | Test arbitrary settings (restores) / apply them (one-way) |
| `POST /api/settings/apply-profile` | Write a stored profile to the firewall (`preview` for a dry diff) |
| `POST /api/settings/race` · `GET` · `…/cancel` | Challenger Race: adaptive time-boxed elimination |
| `POST /api/settings/refresh` · `…/preview` · `…/cancel` | Re-run profiles (winner-first top-N, or a named set) |
| `POST /api/current/test` · `…/cancel` | Test whatever profile is live, for X minutes (never writes) |
| `POST /api/baseline/test` · `GET /api/baseline/config` | Test the unshaped link / the nightly SQM-off schedule |
| `POST /api/sweep` · `…/preview` · `…/{id}/cancel` · `…/apply-best` | Shotgun Sweep over the sweepable fields |
| `GET /api/experiments` · `POST /api/experiments/abort` | Experiment status / abort and restore |
| `POST /api/config/test-apply` | Reversible write-path test (nudge quantum +1, then restore) |

**The night race & lever campaigns**

| Method & path | Description |
| --- | --- |
| `POST /api/duel/start` · `…/cancel` · `GET /api/duel/status` | Start / cancel / poll a session (live ring board) |
| `GET /api/duel/standings` | The league table: Bradley–Terry rating, proven floor, W–L–D, ties |
| `GET /api/duel/card` | Who would fight, in order, and why — built by the engine's own queue |
| `GET /api/duel/history` · `…/profile/{fp}` | The bout tape / one profile's slice of the ladder |
| `GET /api/duel/config` · `PUT` | The window and the stopping rule (presets + advanced) |
| `GET /api/duel/weather-distance` | Does weather shift more between legs further apart? (priced from history) |
| `GET /api/levers/campaigns` · `POST` · `…/{id}` · `…/close` | Lever campaigns pinned to one base |
| `GET /api/explore/levers` | The lever ledger: per-transition evidence vs its mechanism prediction |

**Explore & the recommendation ledger**

| Method & path | Description |
| --- | --- |
| `GET /api/explore/landscape` | Response curves, matched pairs, basins, gaps, interactions, candidates |
| `POST /api/explore/test` | Measure one candidate (5 iterations, or top up to confidence) |
| `POST /api/explore/test-batch` | Queue the top N **bets** (ranked pessimistically, calibrated) |
| `GET /api/explore/recommendations` | "Was the data right?" — every claim graded by evidence class |

**Away test (portable)**

| Method & path | Description |
| --- | --- |
| `GET /api/portable/recipe` | The recipe (CDN resources, stream, RTT probe) + `instrument_version` |
| `GET /api/portable/home` | Home detection: the device's egress vs PathBrain's own, both families |
| `POST /api/portable/runs` · `GET` · `DELETE …/{id}` | Upload a run (derived + compared server-side) / history / delete |
| `GET /api/portable/standings` | What your phone measured, per profile — and whether it agrees with the crown |

**Config, ops & health**

| Method & path | Description |
| --- | --- |
| `GET /api/config` / `PUT` / `POST …/reset` | Read / update / reset runtime benchmark config |
| `GET /api/config/frozen` | The frozen tools and why each is frozen |
| `GET /api/config/provider` · `POST …/discover` · `GET …/snapshots` | Provider health / discover + snapshot / stored snapshots |
| `GET /api/jobs` | Active + recently-finished jobs (powers the status dropdown) |
| `GET /api/health` · `GET /api/health/pipeline` | Liveness / lock owner, stall, queue, probes, processes, pressure, pool |
| `GET /api/monitoring` · `GET /api/plugins` · `GET /api/metrics` | Scheduler status / registered plugins / the metric catalog |
| `GET /api/version` · `POST …/refresh` | Build commit + "newer build available" (cached; force a re-check) |
| `POST /api/update/trigger` (`mode=now\|when_idle\|force`) · `DELETE …/waiting` · `GET …/changes` · `GET …/deployment` · `GET …/log` · `POST …/test` | Self-update via Watchtower / call off a waiting one / what is in the build / missing compose lines / the attempt ledger / probe reachability |
| `GET /api/ai/config` · `PUT` · `POST /api/ai/suggest` | The optional LLM optimizer (key stored in its own isolated row) |

---

## Running from source

**Backend** (FastAPI):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn pathbrain.main:app --reload --host 0.0.0.0 --port 8000
```

**Frontend** (Vite dev server, proxies `/api` → `:8000`):

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173
```

**Tests:**

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

---

## Project structure

```
backend/pathbrain/
  main.py            FastAPI app (serves UI; startup reconcile + resume; /artifacts)
  config.py          Env-driven infrastructure settings
  database.py        SQLAlchemy engine/session + additive SQLite migrations; pool sizing
  models.py          ORM: Run, BenchmarkResult (+raw), Score, Methodology, ConfigSnapshot,
                     AppConfig, Experiment, Sweep, ProfileTest, ChallengerRace, Duel,
                     LeverCampaign, ProfileRefresh, BaselineTest, CurrentTest, PortableRun,
                     ProfileAggregate, ProfileName, CrownEvent, ExploreRecommendation,
                     QueuedJob, UpdateAttempt

  — testing on PCs —
  lab.py             Store page loads, say which count, pair them, judge, decide
  desktop.py         Which PCs are there and whose turn it is
  devices.py · testing_hours.py · pc_rank.py · pc_links.py · pc_keys.py
                     The PCs: list, allowed hours, speed, connection, keys
  allday.py          All-day head-to-heads · first_look.py: one quick test each
  forced_test.py     Force test now · pc_leg.py: a night race turn on the PC alone
  head_to_head_rank.py · grade_rule.py   Rank by any measure, and the rule that decides
  edge_container.py  Edge and the extension on the NAS, on trial
  pc_order.py · known_good.py   Who is tested next, and who may be tested by day
  results_table.py · lab_loads.py · lab_arrivals.py   What the pages show

  — measurement on the NAS (the older engine) —
  runner.py          Run orchestration; median aggregation; read-before/after integrity;
                     reconcile/watchdog/rescore/rederive; cancel between iterations
  plugins/           Benchmark plugins + registry (base.py) — pure sensors (raw only)
  interpret/         Raw observations → metric values (derive.py, smoothness, waterfall,
                     portable), versioned
  probes.py          Bounded probe execution — no measurement may park the pipeline
  metrics.py         Single source of truth for metrics + the W/N/C/S/O role ledger
  methodology.py     The published, versioned, append-only rubric + comparability gate
  scoring/           The generic score primitive (perception-calibrated log curve)

  — the NAS record —
  settings_profile.py  Normalize/fingerprint/summarize profiles; the pooled crown
  profile_aggregates.py  Per-profile rollup: the layer between the run and the profile
  profile_names.py   Deterministic, persisted call signs for profiles
  instrument_health.py  Was the machine well when this run was measured?
  instrument_drift.py   Did the measurement get slower, and does it move a graded number?
  weather.py         Measured-weather severity + cohort residuals ("wins above the weather")
  trends.py          Day/hour historical baselines + time-adjusted "vs typical"
  drift.py           Is a metric time-stationary enough to rank raw?

  — deciding —
  duel.py            The duel ladder: ring, seats, belt, paired adjudication
  rating.py          Bradley–Terry fit over the head-to-head ledger
  levers.py          Lever duels + campaigns + the lever ledger
  explore.py         The exploration landscape: curves, pairs, basins, candidates, bets
  explore_tracker.py The recommendation ledger — was the data right?
  why.py             Where a win lives (crown leg × navigation phase × site)
  verdict.py         The one answer to "which profile wins now" that every reader asks
  crowning.py        How the night race on the NAS decides when no PC does
  frozen.py          Which overlapping tools may not start a session
  crown_follower.py  Auto-apply: keeps the firewall on the verdict, once turned on
  warm_agreement.py  Should the crown read the repeat visit? (read-only)

  — sessions that write the firewall —
  coordinator.py     Process-wide lease: serializes apply-firewall + benchmark sessions
  job_queue.py       The universal "add a job" contract; survives a restart
  session_runtime.py What every session shares: firewall retries, failure prose, streaks
  scheduler.py       Daemon thread: watchdog → nightly windows → experiment → monitoring
  schedule.py        What is scheduled to run next, across every source
  profile_test.py    "Test to minimum" / test a profile exactly N times, then restore
  current_test.py    Test whatever is live for X minutes (never writes)
  baseline_test.py   Test the unshaped link (SQM off), then restore every pipe
  challenger.py      "Race challengers": adaptive 1-iteration-at-a-time elimination
  refresh.py         Re-run profiles (winner-first top-N); seeds the field after a publish
  sweep.py           Shotgun Sweep: on-demand grid sweep, applies + restores baseline
  experiment.py      Window-gated autonomous shaper sweep

  — the host —
  resource_guard.py  Reads the cgroup's own limits; reaps, recycles and defers under pressure
  browser_procs.py   Process-tree accounting + orphan reaping
  jobs.py            In-process job registry (progress + ETA) for the /api/jobs feed
  iteration_cost.py  What an iteration costs, read recent-first
  updates.py         Version awareness, Watchtower self-update, and the attempt ledger
  update_gate.py     When an update may happen: never over a measurement unasked
  deploy_check.py    Compose lines this install is missing

  api/               REST routers (one module per resource)
  providers/         Config discovery + apply (opnsense.py, mock.py)
  shaper_fields.py   Single source of truth for the SQM field model
  portable.py        The Away test: recipe, home detection, "vs home", burst fairness
  ai.py              Optional LLM optimizer over the server-computed relationship map
extension/           The Microsoft Edge extension that measures on a PC
frontend/            React + TS + Vite + MUI dashboard (dark mode, code-split routes)
Dockerfile           Playwright base image; tini as PID 1; build UI, serve from API
docker-compose*.yml  Build (.yml) and pull-from-GHCR (.ghcr.yml) deploys
.github/workflows/   docker-publish.yml → ghcr.io/jmorganthall/pathbrain:latest
```

### Extending PathBrain

- **New measure on the PC:** read it from the load's record in `lab._FROM_RECORD` and name it in
  `domain/lab.py`. Every past pair is judged with it too.
- **New NAS benchmark (older engine):** drop a module in `plugins/`, subclass `BenchmarkPlugin`,
  decorate with `@register`, and return a `PluginResult` with **raw observations
  only** (`raw=…`) — derive the scoreable metrics in `interpret/derive.py`. Plugins
  must never raise for measurement failures — return `success=False` with an `error`.
- **New firewall:** subclass `ConfigProvider` in `providers/` and implement
  `discover()` / `snapshot()` (and `apply()` to support the experiment engine).

---

## Where it is heading

- Write each pair down when it is run, instead of working pairs out from timestamps.
- Stamp each load with the browser and extension version that measured it.
- Let the NAS measure as one more device, running Edge with the same extension, and retire the headless
  browser. It is on trial now ([how to add it](docs/edge-container.md)) and its loads don't count yet.

[`ROADMAP.md`](ROADMAP.md) holds older ideas for the NAS engine.

---

## License

[MIT](LICENSE) © 2026 jmorganthall
