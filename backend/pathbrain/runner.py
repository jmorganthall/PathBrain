"""Benchmark run orchestration.

A *run* executes every benchmark plugin against the current config. To reduce
per-run variability, a run can repeat the whole suite ``iterations`` times and
average each metric (keeping mean/stdev/min/max per metric). The averaged
metrics are scored into the Seat of Pants Score. Runs execute in a background
thread so the API returns immediately with a run id the UI polls; the run's
``iterations_completed`` is updated after each iteration for live progress.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone
from statistics import mean, median, pstdev
from time import perf_counter

from sqlalchemy import exists, func, select

from . import coordinator, probes
from .config import get_settings
from .config_store import get_config
from .database import session_scope
from .interpret import DERIVATION_VERSION, derive
from .logging_config import get_logger
from .models import BenchmarkResult, Run, RunStatus, Score, ScoreResult
from .plugins import BenchmarkPlugin, PluginResult, iter_plugins
from .raw_access import browser_url_observations, stored_iterations
from .scoring import (
    COMPLETION_METRIC_SOURCES,
    METRIC_SOURCES,
    compute_completion,
    compute_score,
)

log = get_logger("runner")

MAX_ITERATIONS = 500

# Above this many iterations, a single logical request is split into a series of
# runs of at most ``CHUNK_ITERATIONS`` each, so an interrupted long series still
# persists every completed chunk instead of losing the whole thing. Runs of
# ``CHUNK_ITERATIONS`` or fewer execute as a single run (the historical behaviour).
CHUNK_ITERATIONS = 5

#: Fallback probe deadline when the config carries none (see ``probes``).
DEFAULT_PROBE_TIMEOUT_MINUTES = 10.0

#: Runs asked to stop between iterations, ``{run_id: reason}``. A cancel used to be a
#: status flipped on the row that ``execute_run`` never read back: the loop ran every
#: remaining iteration and then wrote COMPLETE over the FAILED the cancel had written, so
#: "cancel" was cosmetic for a running run and a session's cancel had to wait for a whole
#: leg (three iterations, or thirty minutes of probe deadlines when a browser wedges).
#: Now the loop asks before every iteration — this in-process request first (free), then
#: the row itself (so a FAILED written by another process or the watchdog is honoured too)
#: — and a cancelled run stops with what it has: the row is FAILED with the reason and
#: how far it got, and nothing from it is scored, exactly as a run cancelled while queued.
_STOP_REQUESTS: dict[int, str] = {}
_STOP_LOCK = threading.Lock()

#: Every cancel reason starts with this word — the one convention that lets a caller
#: (``run_cancelled``) tell a cancelled run from one that failed on its own.
CANCELLED_PREFIX = "Cancelled"


def request_stop(run_id: int, reason: str = "Cancelled by user.") -> None:
    """Ask a run to stop before its next iteration. Safe on any run id; a run that has
    already finished ignores it (the request is dropped when its loop ends)."""
    if not str(reason).startswith(CANCELLED_PREFIX):
        reason = f"{CANCELLED_PREFIX}: {reason}"
    with _STOP_LOCK:
        _STOP_REQUESTS[int(run_id)] = reason


def _stop_reason(run_id: int) -> str | None:
    with _STOP_LOCK:
        return _STOP_REQUESTS.get(int(run_id))


def _clear_stop(run_id: int) -> None:
    with _STOP_LOCK:
        _STOP_REQUESTS.pop(int(run_id), None)


def run_cancelled(run_id: int) -> bool:
    """Whether ``run_id`` ended because someone cancelled it (rather than failing on its
    own) — read off the row, so it answers the same after the loop has forgotten the
    request. A session that finds the leg it just ran was cancelled from the jobs feed
    treats that as its own cancel."""
    with session_scope() as session:
        row = session.execute(select(Run.status, Run.error).where(Run.id == int(run_id))).first()
    if row is None:
        return False
    return row[0] == RunStatus.FAILED and str(row[1] or "").startswith(CANCELLED_PREFIX)


def _probe_timeout_s(config: dict) -> float:
    """How long one plugin call may take before it is abandoned.

    Kept comfortably under the coordinator's stall threshold: a probe hitting its
    deadline must recover *before* the pipeline concludes its holder is dead, so the
    ordinary case is one failed measurement rather than an evicted session.
    """
    raw = (config.get("monitoring", {}) or {}).get(
        "probe_timeout_minutes", DEFAULT_PROBE_TIMEOUT_MINUTES
    )
    try:
        minutes = float(raw)
    except (TypeError, ValueError):
        minutes = DEFAULT_PROBE_TIMEOUT_MINUTES
    return max(minutes, 0.5) * 60.0


def measurement_scope(config: dict, definition: dict, plugin_names: list[str]) -> dict:
    """Which plugins a run should measure under ``config["measurement"]``.

    ``methodology_only`` (the default): a run measures **only the plugins whose metrics the
    methodology requires** (``methodology.required_plugins`` — the browser, under every
    version since the crown became browser-only — FCP × LCP × a byte-arrival shape leg) plus the ``always`` list
    (the ``portable`` plugin, the Away test's home reference, which is not a methodology
    metric but is wanted on every run). Everything else is skipped — the five probes, about
    half of every run's wall clock, none of it read by the crown. A required plugin's own
    per-plugin iteration cap is also lifted: the cap existed so the heavy browser sampled
    fewer rounds than the cheap probes, and with the probes gone every iteration should
    measure the crown, so ``iterations`` means what it says. ``always`` plugins keep their
    caps. Only plugins the **metric registry knows** (ones that supply catalog metrics) are
    ever skipped — the scope is a statement about the methodology's metrics, so a plugin
    that supplies none (a test double, an experiment) is none of its business and runs.
    Returns ``{"methodology_only", "required", "skipped", "uncapped", "kept"}``."""
    m = (config or {}).get("measurement") or {}
    if m.get("methodology_only", True) is False:
        return {"methodology_only": False, "required": [], "skipped": [], "uncapped": [], "kept": list(plugin_names)}
    from .methodology import required_plugins
    from .metrics import all_metric_sources

    catalog = {plugin for plugin, _key in all_metric_sources().values()}
    required = required_plugins(definition)
    always = {str(x) for x in (m.get("always") or [])}
    skipped = [n for n in plugin_names if n in catalog and n not in required and n not in always]
    return {
        "methodology_only": True,
        "required": sorted(required & set(plugin_names)),
        "skipped": skipped,
        "uncapped": [n for n in plugin_names if n in required],
        "kept": [n for n in plugin_names if n not in skipped],
    }


def apply_measurement_scope(config: dict, definition: dict, *, preserve_caps: set[str] | None = None) -> dict:
    """Bake :func:`measurement_scope` into a run's config: ``skip: True`` on the plugins left
    out, the iteration cap lifted on the required ones (except those in ``preserve_caps`` —
    a cap an engine set on purpose for this run, like the profile test's lift), and the
    decision recorded under ``config["measurement"]["applied"]`` so the run says what it
    measured. Returns the (new) config."""
    from .plugins import iter_plugins

    names = [p.name for p in iter_plugins()]
    scope = measurement_scope(config, definition, names)
    out = dict(config)
    if scope["methodology_only"]:
        for name in scope["skipped"]:
            out[name] = {**(out.get(name) or {}), "skip": True}
        for name in scope["uncapped"]:
            if name in (preserve_caps or set()):
                continue
            section = dict(out.get(name) or {})
            if section.get("iterations") is not None:
                section["iterations"] = None
            out[name] = section
    out["measurement"] = {**(out.get("measurement") or {}), "applied": scope}
    return out


def create_run(
    label: str | None = None,
    notes: str | None = None,
    iterations: int | None = None,
    *,
    job_group: str | None = None,
    job_group_total: int | None = None,
    config_overrides: dict | None = None,
) -> int:
    """Create a pending run row and return its id.

    ``job_group`` tags this run as one chunk of a broader operation (e.g.
    ``"run-series-12"``, ``"profile_test-5"``) so the jobs feed can group the chunks
    under one parent; ``job_group_total`` is that operation's total iteration count,
    used for the parent's aggregate progress. Both NULL for a standalone run.
    """
    from .methodology import apply_collection, ensure_current_methodology

    with session_scope() as session:
        config = get_config(session)
        # The URL lists come from the current methodology when it declares them (a site
        # publish), so the sites a run measures can never drift from the set comparability
        # will hold it to. Baked into `config_used` like every other setting the run ran
        # under, which is also what stamps the run's site set.
        definition = ensure_current_methodology(session, config).definition
        config = apply_collection(config, definition)
        if config_overrides:
            # Per-run tweaks over the DB config, section-merged and baked into the run's
            # ``config_used`` snapshot — so ``execute_run`` needs no extra channel and the
            # override is on the record like any other config the run ran under. Used by
            # the profile test to lift the browser's per-plugin iteration cap.
            config = dict(config)
            for key, value in config_overrides.items():
                if isinstance(value, dict):
                    config[key] = {**(config.get(key) or {}), **value}
                else:
                    config[key] = value
        # Measure only what the methodology requires (plus the always-on portable
        # reference), unless `measurement.methodology_only` is off. Applied after the
        # overrides so an engine's own `skip` (the duel's browser-only legs) still holds,
        # and baked into `config_used` so the run records what it left out.
        explicit_caps = {
            k for k, v in (config_overrides or {}).items() if isinstance(v, dict) and "iterations" in v
        }
        config = apply_measurement_scope(config, definition, preserve_caps=explicit_caps)
        iters = iterations if iterations else int(config.get("iterations", 1) or 1)
        iters = max(1, min(iters, MAX_ITERATIONS))
        run = Run(
            label=label,
            notes=notes,
            status=RunStatus.PENDING,
            config_used=config,
            iterations=iters,
            job_group=job_group,
            job_group_total=job_group_total,
        )
        session.add(run)
        session.flush()
        return run.id


def run_chunk(
    label: str | None,
    notes: str | None,
    iterations: int,
    *,
    teardown: bool = True,
    job_group: str | None = None,
    job_group_total: int | None = None,
    config_overrides: dict | None = None,
    on_created=None,
) -> tuple[int, bool, int]:
    """Create one run of ``iterations`` and execute it (blocking). Returns
    ``(run_id, ok, iterations_completed)`` where ``ok`` is True iff the run finished
    COMPLETE.

    ``on_created(run_id)``, when given, is called after the row exists and before it
    executes — so a caller that publishes live state (the duel ring) can say which run
    is measuring its current leg while the run is still in flight, rather than only once
    it has finished. Best-effort: a hook that raises is logged and never fails the run.

    The building block for a chunked series (manual large runs, the timed
    "test current" engine): the caller loops this under a held coordinator lock,
    so each chunk is persisted the moment it finishes. ``execute_run`` never
    raises — it records failures on the row — so ``ok`` is read back from status.

    Pass ``teardown=False`` to keep per-run plugin resources (the reused Chromium)
    **warm across chunks** — the caller then calls :func:`teardown_plugins` once when
    the whole series ends, so a long run pays the browser cold-start once instead of
    per chunk.
    """
    run_id = create_run(
        label=label,
        notes=notes,
        iterations=iterations,
        job_group=job_group,
        job_group_total=job_group_total,
        config_overrides=config_overrides,
    )
    if on_created is not None:
        try:
            on_created(run_id)
        except Exception:  # noqa: BLE001 — live-state bookkeeping must never fail a run
            log.debug("run_chunk: on_created hook failed for run %s", run_id, exc_info=True)
    execute_run(run_id, teardown=teardown)
    with session_scope() as session:
        run = session.get(Run, run_id)
        completed = int(run.iterations_completed or 0) if run else 0
        ok = bool(run and run.status == RunStatus.COMPLETE)
    return run_id, ok, completed


def teardown_plugins() -> None:
    """Release resources held by every registered plugin (the reused Chromium, etc.).

    Chunked series execute their chunks with ``teardown=False`` to keep the browser
    warm across chunks; they call this once when the series finishes (in a ``finally``)
    to close it. Plugins are process-wide singletons, so this tears down the same
    instances the runs used. Never raises.
    """
    for plugin in iter_plugins():
        # Routed through the probe worker, not called here: Playwright's sync objects
        # belong to the thread that created them, and since the plugin *ran* on the
        # worker, closing Chromium from this thread would silently fail and leak a
        # browser process per run. A wedged close gets the same deadline a wedged probe
        # does (see ``probes``).
        probes.teardown(plugin)


def _metric_stats(values: list[float]) -> dict:
    n = len(values)
    return {
        "median": round(median(values), 3),
        "mean": round(mean(values), 3),
        "stdev": round(pstdev(values), 3) if n > 1 else 0.0,
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "n": n,
    }


def _plugin_metrics_from_values(
    metric_values: dict[str, float],
    metric_sources: dict[str, tuple[str, str]] = METRIC_SOURCES,
) -> dict[str, dict]:
    """Map axis metric values back to a plugin->metrics dict for scoring."""
    out: dict[str, dict] = {}
    for metric, value in metric_values.items():
        src = metric_sources.get(metric)
        if src and value is not None:
            plugin, key = src
            out.setdefault(plugin, {})[key] = value
    return out


def _median_values(per_iteration_values: list[dict]) -> dict[str, float]:
    """Median of each metric across iterations (skipping missing samples)."""
    keys: set[str] = set()
    for mv in per_iteration_values:
        keys.update(mv.keys())
    out: dict[str, float] = {}
    for k in keys:
        vals = [mv[k] for mv in per_iteration_values if mv.get(k) is not None]
        if vals:
            out[k] = round(median(vals), 3)
    return out


def _aggregate(results: list[PluginResult]) -> dict:
    """Average a plugin's results across iterations.

    Returns a dict with ``success``, averaged ``metrics`` (mean per key),
    ``details`` (last successful iteration's details enriched with per-metric
    stats and per-iteration values), ``duration_ms`` (mean) and ``error``.
    """
    successes = [r for r in results if r.success]
    if not successes:
        error = next((r.error for r in results if r.error), "all iterations failed")
        return {
            "success": False,
            "metrics": {},
            "details": {"iterations": len(results), "samples": 0},
            "duration_ms": None,
            "error": error,
        }

    keys: set[str] = set()
    for r in successes:
        keys.update(r.metrics.keys())

    mean_metrics: dict[str, float | None] = {}
    metric_stats: dict[str, dict] = {}
    for key in sorted(keys):
        values = [
            float(r.metrics[key])
            for r in successes
            if r.metrics.get(key) is not None
        ]
        if values:
            stats = _metric_stats(values)
            metric_stats[key] = stats
            # Use the median as the central value (robust to outlier iterations).
            mean_metrics[key] = stats["median"]
        else:
            mean_metrics[key] = None

    durations = [r.duration_ms for r in successes if r.duration_ms is not None]

    # Start from the most recent successful iteration's details so plugin-specific
    # payloads (e.g. the browser engine's per-URL screenshots) remain available,
    # then layer the aggregation summary on top.
    details = dict(successes[-1].details or {})
    details["iterations"] = len(results)
    details["samples"] = len(successes)
    details["metric_stats"] = metric_stats
    details["iteration_metrics"] = [r.metrics for r in results]
    # A plugin that times its own phases (the browser: context / goto / idle / reads / close
    # per iteration) gets the median over iterations, like every other central value here.
    phase_rows = [d["phases"] for d in ((r.details or {}) for r in successes) if isinstance(d.get("phases"), dict)]
    if phase_rows:
        keys = sorted({k for row in phase_rows for k in row})
        details["phases"] = {
            k: round(median(float(row[k]) for row in phase_rows if row.get(k) is not None), 3)
            for k in keys
            if any(row.get(k) is not None for row in phase_rows)
        }

    return {
        "success": True,
        "metrics": mean_metrics,
        "details": details,
        "duration_ms": round(mean(durations), 3) if durations else None,
        "error": None,
    }


def _iteration_metrics(run) -> list[dict[str, dict]]:
    """Reconstruct per-iteration ``plugin -> metrics`` from stored raw results."""
    iters = 0
    for r in run.results:
        im = (r.details or {}).get("iteration_metrics") if r.details else None
        if im:
            iters = max(iters, len(im))
    out: list[dict[str, dict]] = []
    for i in range(iters):
        iter_metrics: dict[str, dict] = {}
        for r in run.results:
            im = (r.details or {}).get("iteration_metrics") if r.details else None
            if im and i < len(im) and im[i]:
                iter_metrics[r.plugin] = im[i]
        out.append(iter_metrics)
    return out


def rescore_run(
    run,
    weights: dict,
    thresholds: dict,
    rubric_version: str | None,
    completion_weights: dict | None = None,
    completion_thresholds: dict | None = None,
) -> bool:
    """Re-grade an existing run from its stored raw measurements.

    Recomputes the headline SOPS (perception-led) *and* the Completion score from
    the stored metric values, plus each axis's confidence band from the stored
    per-iteration metrics, using the given (current) rubric. Mutates ``run.score``
    in place; the caller commits. Keeps history comparable after a rubric change.

    The stored metric values are merged across both axes' slots before re-mapping,
    so runs from before the SOPS/Completion split (whose infra metrics live in the
    old SOPS ``metric_values``) still backfill both axes.
    """
    score = run.score
    if score is None:
        return False

    merged_values = {**(score.completion_metric_values or {}), **(score.metric_values or {})}
    breakdown = compute_score(
        _plugin_metrics_from_values(merged_values, METRIC_SOURCES), weights, thresholds
    )
    iter_metrics_list = _iteration_metrics(run)

    per_iter = [compute_score(m, weights, thresholds).sops for m in iter_metrics_list]
    if per_iter:
        score.sops_stdev = round(pstdev(per_iter), 2) if len(per_iter) > 1 else 0.0
        score.sops_min = round(min(per_iter), 2)
        score.sops_max = round(max(per_iter), 2)

    score.sops = breakdown.sops
    score.subscores = breakdown.subscores
    score.weights_used = breakdown.weights_used
    score.metric_values = breakdown.metric_values
    score.rubric_version = rubric_version

    # Completion axis. Recompute from the same stored values; leave NULL if none
    # of its metrics were captured.
    if completion_weights is not None and completion_thresholds is not None:
        cb = compute_completion(
            _plugin_metrics_from_values(merged_values, COMPLETION_METRIC_SOURCES),
            completion_weights,
            completion_thresholds,
        )
        if cb.subscores:
            c_iter = [
                compute_completion(m, completion_weights, completion_thresholds)
                for m in iter_metrics_list
            ]
            c_scores = [b.sops for b in c_iter if b.subscores]
            score.completion = cb.sops
            score.completion_subscores = cb.subscores
            score.completion_weights_used = cb.weights_used
            score.completion_metric_values = cb.metric_values
            if c_scores:
                score.completion_stdev = (
                    round(pstdev(c_scores), 2) if len(c_scores) > 1 else 0.0
                )
                score.completion_min = round(min(c_scores), 2)
                score.completion_max = round(max(c_scores), 2)
    return True


def rederive_run(
    run,
    weights: dict,
    thresholds: dict,
    rubric_version: str | None,
    completion_weights: dict | None = None,
    completion_thresholds: dict | None = None,
    artifact_base: str | None = None,
) -> bool:
    """Re-derive a run's metrics from its stored *raw* observations, then re-score.

    Unlike :func:`rescore_run` (which re-grades the cached metric scalars under a new
    rubric), this re-runs the whole interpretation: raw → derived metrics → score.
    Use it after a derivation formula changes or a new metric is added, so history
    reflects it without re-collecting. Runs whose raw lacks a signal (e.g. legacy
    runs with no filmstrip) simply don't gain that metric.
    """
    if run.score is None:
        return False

    derived_by_plugin: dict[str, list[dict]] = {}
    n_iters = 0
    for res in run.results:
        raws = stored_iterations(res.raw)
        per_iter = [derive(res.plugin, r or {}, artifact_base) for r in raws]
        derived_by_plugin[res.plugin] = per_iter
        n_iters = max(n_iters, len(per_iter))
        # Refresh the per-plugin cache + per-iteration metrics from the re-derivation.
        res.metrics = _median_values(per_iter) if per_iter else {}
        details = dict(res.details or {})
        details["iteration_metrics"] = per_iter
        res.details = details

    iter_metrics_list = [
        {p: pi[i] for p, pi in derived_by_plugin.items() if i < len(pi) and pi[i]}
        for i in range(n_iters)
    ]
    # Refresh the cached scalar metric values (median across iterations) on both
    # axes, then let rescore_run produce the headline + bands from them.
    if iter_metrics_list:
        run.score.metric_values = _median_values(
            [compute_score(im, weights, thresholds).metric_values for im in iter_metrics_list]
        )
        run.score.completion_metric_values = (
            _median_values(
                [
                    compute_completion(im, completion_weights or {}, completion_thresholds or {}).metric_values
                    for im in iter_metrics_list
                ]
            )
            or None
        )
    run.score.derivation_version = DERIVATION_VERSION
    return rescore_run(
        run, weights, thresholds, rubric_version, completion_weights, completion_thresholds
    )


def _derivation_matches(a, b, *, rel: float = 1e-4, absr: float = 1e-6) -> bool:
    """Do a stored and a freshly re-derived metric value agree? Both missing → yes; one
    missing → no; numbers compared with a tiny tolerance (rounding across store/reload),
    everything else by equality."""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= max(absr, rel * max(abs(float(a)), abs(float(b))))
    return a == b


def verify_run_derivation(run, artifact_base: str | None = None) -> dict:
    """**Read-only** integrity audit: re-derive every metric from the run's immutable raw and
    diff it against the value currently stored on the run's plugin results.

    This is the ground-truth test for "are we keeping the same data the same": a metric whose
    stored value doesn't reproduce from raw under the *current* derivation is a run carrying a
    **stale-formula value** — captured (or last derived) under an older ``DERIVATION_VERSION`` and
    never re-derived, so it's no longer like-for-like with fresh runs. Mutates nothing (unlike
    ``rederive_run``); it only reports. ``drift`` lists every metric that disagrees."""
    report: dict = {
        "run_id": run.id,
        "current_derivation": DERIVATION_VERSION,
        # The derivation the stored values were last produced under (None if never scored).
        "stored_derivation": getattr(run.score, "derivation_version", None) if run.score else None,
        "plugins": [],
        "drift": [],
        "checked": 0,
    }
    for res in run.results:
        raws = stored_iterations(res.raw)
        per_iter = [derive(res.plugin, r or {}, artifact_base) for r in raws]
        rederived = _median_values(per_iter) if per_iter else {}
        stored = res.metrics or {}
        rows = []
        for key in sorted(set(rederived) | set(stored)):
            sv, rv = stored.get(key), rederived.get(key)
            match = _derivation_matches(sv, rv)
            report["checked"] += 1
            delta = (
                round(float(rv) - float(sv), 4)
                if isinstance(sv, (int, float)) and isinstance(rv, (int, float))
                else None
            )
            row = {"key": key, "stored": sv, "rederived": rv, "match": match, "delta": delta}
            rows.append(row)
            if not match:
                report["drift"].append({"plugin": res.plugin, **row})
        report["plugins"].append({"plugin": res.plugin, "metrics": rows})
    report["consistent"] = not report["drift"]
    return report


def browser_collection_shape(runs: list) -> dict:
    """Summarize **what a cohort of runs actually collected** in their browser raw — the
    *ingredients*, not the derived metrics.

    The derivation audit proves the recipe (raw → metric) is unchanged; this exposes the thing it
    can't see: whether the *raw itself* is the same kind of measurement over time. Different URL
    set, LoAF added/dropped, or a shift in page composition (resource counts) all mean old and new
    runs aren't measuring the same thing — even when each one faithfully reproduces from its own
    raw. Returns the URL set, LoAF coverage + sources, and the median resource count per URL."""
    from collections import defaultdict

    url_runs: dict[str, int] = defaultdict(int)      # runs that loaded each URL
    url_resources: dict[str, list] = defaultdict(list)  # per-observation resource counts by URL
    obs_total = 0
    loaf_present = 0
    loaf_sources: set[str] = set()
    for run in runs:
        seen_urls: set[str] = set()
        for res in getattr(run, "results", None) or []:
            if res.plugin != "browser":
                continue
            for _i, url, obs in browser_url_observations(res.raw):
                obs_total += 1
                seen_urls.add(url)
                url_resources[url].append(len(obs.get("resources") or []))
                loaf = obs.get("loaf")
                src = loaf.get("source") if isinstance(loaf, dict) else None
                if src:
                    loaf_present += 1
                    loaf_sources.add(str(src))
        for u in seen_urls:
            url_runs[u] += 1
    return {
        "runs": len(runs),
        "urls": sorted(url_runs),
        "loaf_present_frac": round(loaf_present / obs_total, 3) if obs_total else 0.0,
        "loaf_sources": sorted(loaf_sources),
        "median_resources": {u: round(median(v), 1) for u, v in url_resources.items() if v},
    }


def compare_collection_shapes(old: dict, new: dict) -> dict:
    """Diff two cohorts' collection shapes into a plain verdict: which URLs appeared/disappeared,
    whether LoAF coverage flipped, and any URL whose page composition (median resource count)
    shifted materially. ``changed`` is the headline — did the raw ingredients drift old→new?"""
    old_urls, new_urls = set(old.get("urls") or []), set(new.get("urls") or [])
    added = sorted(new_urls - old_urls)
    removed = sorted(old_urls - new_urls)
    # LoAF coverage: a material flip (e.g. old runs predate LoAF capture) or a different source set.
    lo, ln = old.get("loaf_present_frac", 0.0), new.get("loaf_present_frac", 0.0)
    loaf_changed = abs(lo - ln) >= 0.25 or set(old.get("loaf_sources") or []) != set(new.get("loaf_sources") or [])
    # Page composition: for URLs in both cohorts, flag a >20% (and ≥2-resource) shift in the median.
    om, nm = old.get("median_resources") or {}, new.get("median_resources") or {}
    resource_shift = {}
    for u in sorted(old_urls & new_urls):
        a, b = om.get(u), nm.get(u)
        if a is None or b is None:
            continue
        if abs(a - b) >= 2 and abs(a - b) / max(a, b, 1) > 0.2:
            resource_shift[u] = {"old": a, "new": b}
    changed = bool(added or removed or loaf_changed or resource_shift)
    return {
        "urls_added": added,
        "urls_removed": removed,
        "loaf_changed": loaf_changed,
        "loaf_present": {"old": lo, "new": ln},
        "resource_shift": resource_shift,
        "changed": changed,
    }


def _iteration_plugin_metrics_from_raw(run, artifact_base: str | None) -> list[dict[str, dict]]:
    """Re-derive each iteration's ``plugin -> metrics`` from the run's stored raw."""
    by_plugin: dict[str, list[dict]] = {}
    n_iters = 0
    for res in run.results:
        raws = stored_iterations(res.raw)
        per_iter = [derive(res.plugin, r or {}, artifact_base) for r in raws]
        by_plugin[res.plugin] = per_iter
        n_iters = max(n_iters, len(per_iter))
    return [
        {p: pi[i] for p, pi in by_plugin.items() if i < len(pi) and pi[i]}
        for i in range(n_iters)
    ]


def missing_pages(config: dict | None, browser_raw: dict | None) -> list[str]:
    """The configured browser pages that failed to load in at least one iteration.

    Every browser metric is a mean over the pages that loaded (`_derive_browser` skips a
    URL entry with no navigation timing), so a run where a declared page failed is a mean
    over a *different set* than a run where every page loaded — the same measurement of
    a different thing, and the comparability gate would otherwise pool the two, since
    the site-set stamp is the *configured* list and it matched. Reported per page so the
    quarantine names what did not load. ``[]`` when there is no browser result at all
    (then the crown metrics are missing and the run is quarantined for that instead)."""
    from .raw_access import stored_iterations

    urls = [str(u) for u in ((config or {}).get("browser") or {}).get("urls") or []]
    iterations = stored_iterations(browser_raw)
    if not urls or not iterations:
        return []
    missing: set[str] = set()
    for it in iterations:
        observed = it.get("urls") if isinstance(it.get("urls"), dict) else {}
        for url in urls:
            obs = observed.get(url)
            if not (isinstance(obs, dict) and obs.get("nav")):
                missing.add(url)
    return sorted(missing)


def score_metrics_under(
    session, run_id, run_methodology_version, methodology, iter_metrics, site_set=None,
    client_set=None, pages_missing=None, run=None, regrade=False,
):
    """Score per-iteration ``{plugin: metrics}`` under a methodology's frozen rubric,
    across every axis it defines, and upsert the (run × methodology) Score.

    Generic multi-axis: each axis is scored with ``compute_score`` over its own
    metric sources/weights/thresholds, so Speed/Smoothness/Stability/Completion (or
    any future axes) all fall out of the definition. ``is_at_measure`` is set when the
    methodology matches the run's capture-time version and this is the capture, not a
    re-grade (``regrade=True`` always writes the at-present row). ``site_set`` is the run's stamp
    (`methodology.site_set_from_config` over its ``config_used``), which comparability
    holds against the version's declared sites. Returns the Score, or ``None`` when
    nothing was scorable. Caller commits.

    ``run`` (when given) is assessed for **instrument health** — was the machine itself
    healthy while it measured? — and a degraded run is quarantined by the same gate. The
    assessment is stamped back onto the run, so a re-grade both heals history and records
    why, without anything being re-measured (:mod:`instrument_health`).
    """
    from statistics import pstdev as _pstdev

    from .methodology import (
        axis_rubric,
        comparability,
        overall_from_definition,
        scored_axes,
        upsert_score,
    )

    definition = methodology.definition or {}
    axes = scored_axes(definition)
    if not axes or not iter_metrics:
        return None

    axis_scores: dict[str, float] = {}
    bands: dict[str, dict] = {}
    subscores: dict[str, float] = {}
    weights_used: dict[str, float] = {}
    metric_values: dict[str, float] = {}

    for axis in axes:
        sources, weights, thresholds = axis_rubric(definition, axis["key"])
        per_iter = [compute_score(im, weights, thresholds, sources) for im in iter_metrics]
        head = compute_score(
            _plugin_metrics_from_values(
                _median_values([b.metric_values for b in per_iter]), sources
            ),
            weights,
            thresholds,
            sources,
        )
        metric_values.update(head.metric_values)
        if not head.subscores:
            continue  # this axis captured none of its metrics on this run
        axis_scores[axis["key"]] = head.sops
        subscores.update(head.subscores)
        weights_used.update(head.weights_used)
        scores = [b.sops for b in per_iter if b.subscores]
        if scores:
            bands[axis["key"]] = {
                "stdev": round(_pstdev(scores), 2) if len(scores) > 1 else 0.0,
                "min": round(min(scores), 2),
                "max": round(max(scores), 2),
            }

    # First-class Overall: the methodology's headline roll-up (corner over the feel-trinity
    # subscores), computed once here so capture *and* re-grade persist it identically and
    # the settings/crown layer never has to recompute it. Stored alongside the axis scores
    # (it's a derived headline, not a scored axis, so it carries no rubric of its own).
    overall = overall_from_definition(definition, subscores)
    if overall is not None:
        axis_scores["overall"] = overall

    from . import instrument_health as _health
    from .config_store import get_config as _get_config

    health = None
    if run is not None:
        try:
            health = _health.assess_run(session, run, _get_config(session))
        except Exception:  # noqa: BLE001 — never let a machine verdict fail a scoring pass
            log.debug("Run %s: instrument health unavailable", run_id, exc_info=True)
    from .background_load import condition_of as _condition_of

    comp_tag, missing = comparability(
        definition, metric_values, site_set=site_set, client_set=client_set,
        pages_missing=pages_missing,
        instrument=(health or {}).get("verdict"),
        condition=_condition_of(getattr(run, "background_load", None)),
    )
    return upsert_score(
        session,
        run_id,
        methodology.version,
        # Capture writes the at-measure row (once); a re-grade always writes the at-present
        # row, even under the run's own version, so the capture record is never rewritten.
        is_at_measure=(not regrade and run_methodology_version == methodology.version),
        axis_scores=axis_scores,
        subscores=subscores,
        weights_used=weights_used,
        metric_values=metric_values,
        bands=bands,
        comparability=comp_tag,
        missing_metrics=missing or None,
    )


def _cached_iteration_metrics(session, run_id: int) -> list[dict[str, dict]] | None:
    """Per-iteration ``{plugin: metrics}`` from the cached ``details['iteration_metrics']``,
    read **without loading the large ``raw`` column** — the fast path for re-grade.

    Every run persists its per-iteration derived metrics in ``details`` (at collection and
    on every re-derive), so when a run's metrics are already current there's no need to
    re-derive from raw *or* pay the cost of deserializing the raw blobs. Returns ``None``
    if any result is missing the cache, so the caller falls back to a raw re-derivation."""
    rows = session.execute(
        select(BenchmarkResult.plugin, BenchmarkResult.details).where(
            BenchmarkResult.run_id == run_id
        )
    ).all()
    if not rows:
        return None
    by_plugin: dict[str, list[dict]] = {}
    n_iters = 0
    for plugin, details in rows:
        per_iter = (details or {}).get("iteration_metrics")
        if per_iter is None:
            return None  # incomplete cache → re-derive from raw instead
        by_plugin[plugin] = per_iter
        n_iters = max(n_iters, len(per_iter))
    return [
        {p: pi[i] for p, pi in by_plugin.items() if i < len(pi) and pi[i]}
        for i in range(n_iters)
    ]


def score_run_under(session, run, methodology, artifact_base: str | None = None):
    """Score a run from its preserved raw under a methodology, writing a Score row
    (the at-present record). Never mutates an at-measure row, this version's included.

    Scores every axis the methodology defines (Speed/Smoothness/…). **Fast path:** when the
    run's cached metrics were already derived under the current derivation, they're reused
    straight from ``details['iteration_metrics']`` — no ``derive()`` calls and no raw-blob
    load. This is the case right after a re-derive, and for any threshold-only (re-anchor)
    re-grade, where the derivation is unchanged. Only stale/never-derived runs pay the full
    raw re-derivation. Returns the Score, or ``None`` when the methodology has no recorded
    definition or the run has no derivable metrics."""
    if not (methodology.definition or {}).get("metrics"):
        return None  # pre-foundation methodology — definition not recorded
    iter_metrics: list[dict] | None = None
    # Reuse the cache only when it reflects the *current* derivation (so a metric added by a
    # newer derive-vN isn't silently missing). ``run.score`` is the legacy ScoreResult, whose
    # derivation_version a re-derive stamps to DERIVATION_VERSION; loading it touches no raw.
    if run.score is not None and run.score.derivation_version == DERIVATION_VERSION:
        iter_metrics = _cached_iteration_metrics(session, run.id)
    if not iter_metrics:
        iter_metrics = _iteration_plugin_metrics_from_raw(run, artifact_base)  # slow fallback
    if not iter_metrics:
        return None  # no metrics to interpret
    from .methodology import client_set_from_config, site_set_from_config

    browser_raw = next((res.raw for res in run.results if res.plugin == "browser"), None)
    return score_metrics_under(
        session, run.id, run.methodology_version, methodology, iter_metrics,
        site_set=site_set_from_config(run.config_used),
        client_set=client_set_from_config(run.config_used),
        pages_missing=missing_pages(run.config_used, browser_raw),
        run=run,
        regrade=True,
    )



# A same-scale re-grade copies the sibling's Score once this many freshly scored runs have
# matched their sibling row exactly; a single mismatch turns the copy off for the pass.
SAME_SCALE_PROOF_RUNS = 20

_CARRIED_FIELDS = ("comparability", "missing_metrics", "axis_scores", "subscores",
                   "weights_used", "metric_values", "bands")


class SameScaleCarry:
    """Re-grade a same-scale version (v19 over v17) by copying, once copying is proven safe.

    Two versions on one scale grade every run alike (`methodology.same_scale`), so a run's
    Score under the new label is its Score under the old one. A same-scale publish still
    re-scored every run from cached metrics or raw, which on ~40k runs took hours while the
    crown and the ring read a half-graded version. Now the first ``SAME_SCALE_PROOF_RUNS``
    runs that have a sibling row are scored the usual way and compared with it, field by
    field. If every one matches, the rest are copied from the sibling (no metric work, no raw
    read). If any differs (the sibling was graded under an older derivation, say), the copy
    is off for the rest of the pass and every run is scored as before. Measured, not assumed.
    """

    def __init__(self, session, version: str, run_ids: list[int]) -> None:
        from .methodology import METHODOLOGY_REGISTRY, latest_score, same_scale

        self.version = version
        self.siblings = [v for v in METHODOLOGY_REGISTRY if v != version and same_scale(v, version)]
        self.rows: dict[int, Score] = {}
        self.proven = 0
        self.off_reason: str | None = None if self.siblings else "no same-scale version"
        if self.siblings:
            wanted = set(run_ids)
            for row in session.scalars(
                select(Score).where(Score.methodology_version.in_(self.siblings), latest_score())
                .order_by(Score.computed_at)
            ):
                if row.run_id in wanted:
                    self.rows[row.run_id] = row  # newest sibling row wins
            if not self.rows:
                self.off_reason = "no run has a same-scale score"

    @property
    def copying(self) -> bool:
        return self.off_reason is None and self.proven >= SAME_SCALE_PROOF_RUNS

    def can_copy(self, run_id: int) -> bool:
        return self.copying and run_id in self.rows

    def check(self, run_id: int, fresh) -> None:
        """Compare a freshly scored run with its sibling row (while still proving)."""
        if self.off_reason is not None or self.copying or run_id not in self.rows:
            return
        sib = self.rows[run_id]
        for field in _CARRIED_FIELDS:
            if not _same_value(getattr(fresh, field), getattr(sib, field)):
                self.off_reason = (f"run {run_id}: {field} under {self.version} differs from "
                                   f"{sib.methodology_version}")
                log.info("Re-grade under %s: copying off (%s)", self.version, self.off_reason)
                return
        self.proven += 1

    def copy(self, session, run_id: int):
        from .methodology import upsert_score

        sib = self.rows[run_id]
        return upsert_score(session, run_id, self.version, is_at_measure=False,
                            **{f: _copied(getattr(sib, f)) for f in _CARRIED_FIELDS})

    def summary(self) -> dict:
        return {"siblings": self.siblings, "proven": self.proven,
                "copying": self.copying, "off_reason": self.off_reason}


def _copied(value):
    import copy

    return copy.deepcopy(value)


def _same_value(a, b, tol: float = 1e-6) -> bool:
    """Equal JSON values, numbers within ``tol`` (a re-grade's floats are recomputed)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= tol
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same_value(a[k], b[k], tol) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same_value(x, y, tol) for x, y in zip(a, b))
    if not a and not b:
        return True  # None, {} and [] all mean "nothing here"
    return a == b


# Commit the re-grade in batches of this many runs (each run is savepoint-isolated), so a
# long pass isn't bottlenecked on a per-run fsync while staying resumable.
_REGRADE_COMMIT_EVERY = 100


def regrade_order(session, min_iterations: int | None = None) -> tuple[list[int], dict]:
    """The runs a re-grade should visit, **best-first**, and the ones it need not visit.

    A pass walked every completed run oldest first, which is close to the worst order for
    the one thing a re-grade is for — a crown under the new rubric. The oldest runs are the
    ones with no re-gradeable raw (the first minutes of a 40,000-run pass produced nothing
    actionable: *"scored 108/40430 · 7%"*), and the profiles whose numbers decide the crown
    are the ones the **prior** version ranked highest, since a publish keeps most of the
    crown and the previous top is where the new crown almost certainly lives.

    So: **(1)** the prior version's **confident** profiles, best first (`refresh.prior_field`,
    the same standings the seed uses — a prior for *ordering*, never a score); **(2)** its
    thin profiles, best first; **(3)** everything else — profiles the prior version never
    ranked, and runs with no fingerprint — newest first. Within a profile, newest runs
    first, so the recent comparable evidence lands before the stale tail. **(4)** A run
    with no benchmark result rows at all is left out up front rather than visited: it has
    no cached metrics and no raw, so `score_run_under` can only ever skip it, and counting
    it in the total made the progress bar read 7% at 108 runs scored. Returns the ordered
    run ids and ``{ordered_by, prior_profiles, unscorable}``. The ORDER is the whole of
    this: every run that can score still scores, in one pass."""
    has_result = exists().where(BenchmarkResult.run_id == Run.id)
    from .settings_overrides import effective_fingerprint

    rows = session.execute(
        select(Run.id, effective_fingerprint())
        .where(Run.status == RunStatus.COMPLETE, has_result)
    ).all()
    unscorable = int(session.scalar(
        select(func.count(Run.id)).where(Run.status == RunStatus.COMPLETE, ~has_result)
    ) or 0)
    prior = None
    try:
        from .refresh import prior_field

        prior = prior_field(session, min_iterations)
    except Exception:  # noqa: BLE001 — no prior standings is newest-first, never a failed pass
        log.debug("Re-grade order: the prior field could not be read", exc_info=True)
    overall = (prior or {}).get("overall") or {}
    iters = (prior or {}).get("iterations") or {}
    need = int(min_iterations or 0)

    def _key(row) -> tuple:
        rid, fp = row
        if fp in overall:
            return (0 if iters.get(fp, 0) >= need else 1, -float(overall[fp]), -int(rid))
        return (2, 0.0, -int(rid))

    ordered = [int(rid) for rid, _fp in sorted(rows, key=_key)]
    return ordered, {
        "ordered_by": (
            f"the prior version's standings ({prior['version']}), confident profiles best "
            "first, then the rest newest first"
            if overall else "newest first (no prior version has standings)"
        ),
        "prior_profiles": len(overall),
        "unscorable": unscorable,
    }


def score_history_under_current(session, progress=None) -> dict:
    """Score every completed run from raw under the current methodology (Phase 3
    re-grade). Writes new/refreshed Score rows; leaves other versions' at-measure
    rows untouched. Returns a comparability summary.

    The runs are visited in `regrade_order`: the prior version's best profiles first, so
    the numbers that decide the new crown land in the first minutes rather than the last,
    and runs that cannot score are not visited at all.

    Each run is committed as it's scored (not one all-or-nothing commit at the end)
    and wrapped in its own try/except, so the pass is **resumable and robust**: a
    slow run, a client/proxy timeout, or one run with malformed raw can't discard
    the progress already made — re-running simply continues. ``skipped`` counts runs
    whose raw can't be re-derived (e.g. captured before raw storage, or no browser
    raw for the required metric); ``errors`` counts runs that raised.

    ``progress`` is an optional ``callable(current, total, message)`` invoked after
    each run, so a background job can report live progress to the jobs feed.
    """
    from .config_store import get_config
    from .methodology import ensure_current_methodology

    cfg = get_config(session)
    methodology = ensure_current_methodology(session, cfg)
    session.commit()  # persist the methodology row before the (possibly long) loop
    artifact_base = os.path.abspath(get_settings().artifact_dir)
    min_iterations = int((cfg.get("correlation") or {}).get("min_iterations") or 0)
    run_ids, order = regrade_order(session, min_iterations)
    total = len(run_ids)
    log.info("Re-grade under %s: %d run(s) to visit, %d unscorable left out; ordered by %s",
             methodology.version, total, order["unscorable"], order["ordered_by"])
    counts = {"exact": 0, "partial": 0, "incomparable": 0, "scored": 0, "skipped": 0, "errors": 0,
              "copied": 0, "unscorable": order["unscorable"], "ordered_by": order["ordered_by"]}
    carry = SameScaleCarry(session, methodology.version, run_ids)
    # Commit in batches instead of once per run: a per-run commit fsyncs on every one of
    # (potentially thousands of) runs, which dominated the wall-clock. Each run is wrapped in
    # a SAVEPOINT so a single malformed run rolls back only itself, not the whole batch — so
    # the pass stays resumable/robust while committing ~N× less often.
    for i, run_id in enumerate(run_ids):
        try:
            with session.begin_nested():  # per-run savepoint
                if carry.can_copy(run_id):
                    score = carry.copy(session, run_id)
                    counts["copied"] += 1
                else:
                    run = session.get(Run, run_id)
                    score = score_run_under(session, run, methodology, artifact_base)
                    if score is not None:
                        carry.check(run_id, score)
                if score is None:
                    counts["skipped"] += 1
                else:
                    counts["scored"] += 1
                    counts[score.comparability] = counts.get(score.comparability, 0) + 1
        except Exception:  # noqa: BLE001 — isolate a bad run; never abort the whole pass
            log.exception("Re-grade failed for run %s; skipping", run_id)
            counts["errors"] += 1
        if (i + 1) % _REGRADE_COMMIT_EVERY == 0:
            session.commit()
        if progress is not None:
            progress(i + 1, total, f"scored {counts['scored']}/{total}")
    session.commit()  # flush the final partial batch
    log.info("Re-graded %s run(s) under %s: %s", counts["scored"], methodology.version, counts)
    # A re-grade can re-rank the whole field without any run completing — wake the crown
    # follower for a fresh full check (covers regrade, re-anchor, and set-current jobs).
    try:
        from . import crown_follower
        from .api.routes_settings import invalidate_profiles_cache

        # A re-grade that rewrote existing Score rows in place leaves the row counts and
        # max ids untouched, so say so explicitly rather than trusting the cache stamp to
        # notice a mutation that changed no identity.
        invalidate_profiles_cache()
        crown_follower.poke()
    except Exception:  # noqa: BLE001 — a nudge must never fail the re-grade
        log.debug("Crown follower poke failed", exc_info=True)
    return {"methodology": methodology.version, "total": total, **counts, "same_scale": carry.summary()}


def reconcile_interrupted_runs(*, now: datetime | None = None) -> int:
    """Mark runs left RUNNING by a previous process as failed, and decide what happens to
    the ones left PENDING.

    A RUNNING run's executing thread is gone (the container was restarted), so it can never
    complete. A PENDING run never started measuring — it was queued behind the coordinator
    lock — so it is not failed: one younger than ``job_queue.RESUME_WINDOW_HOURS`` is kept
    for ``routes_run.resume_pending_runs`` to re-dispatch once every engine has restored the
    firewall, an older one is failed with the reason. Called once at startup. Returns the
    number of runs failed.
    """
    from .job_queue import RESUME_WINDOW_HOURS

    now = now or datetime.now(timezone.utc)
    failed = kept = 0
    with session_scope() as session:
        runs = session.scalars(
            select(Run).where(Run.status.in_([RunStatus.RUNNING, RunStatus.PENDING]))
        ).all()
        for run in runs:
            if run.status == RunStatus.PENDING:
                created = run.created_at if run.created_at is None or run.created_at.tzinfo else run.created_at.replace(tzinfo=timezone.utc)
                age_h = (now - created).total_seconds() / 3600.0 if created else float("inf")
                if age_h <= RESUME_WINDOW_HOURS:
                    kept += 1
                    continue
                run.error = (
                    f"Not started — queued {age_h:.0f} h ago, before a restart; older than the "
                    f"{RESUME_WINDOW_HOURS:g} h resume window."
                )
            else:
                run.error = "Interrupted — service restarted while the run was in progress."
            run.status = RunStatus.FAILED
            run.finished_at = now
            failed += 1
        if failed:
            log.warning("Reconciled %s interrupted run(s) to FAILED", failed)
        if kept:
            log.warning("%s queued run(s) kept pending across the restart", kept)
        return failed


def fail_stale_runs(timeout_minutes: float) -> int:
    """Fail runs that have been RUNNING/PENDING longer than ``timeout_minutes``.

    A watchdog for hung or orphaned jobs. Compares against ``started_at`` (or
    ``created_at`` for never-started runs), normalizing to naive UTC since SQLite
    drops tzinfo.
    """
    cutoff_s = max(timeout_minutes, 1.0) * 60.0
    now = datetime.utcnow()
    failed = 0
    with session_scope() as session:
        runs = session.scalars(
            select(Run).where(Run.status.in_([RunStatus.RUNNING, RunStatus.PENDING]))
        ).all()
        for run in runs:
            ref = run.started_at or run.created_at
            if ref is None:
                continue
            ref = ref.replace(tzinfo=None) if ref.tzinfo else ref
            if (now - ref).total_seconds() > cutoff_s:
                run.status = RunStatus.FAILED
                run.error = f"Timed out — exceeded {timeout_minutes:.0f} min watchdog limit."
                run.finished_at = datetime.now(timezone.utc)
                failed += 1
        if failed:
            log.warning("Watchdog failed %s stale run(s)", failed)
    return failed


def execute_run(run_id: int, *, teardown: bool = True) -> None:
    """Execute all plugins for ``run_id`` across iterations, store + score.

    Designed to be safe to call from a background task: it manages its own
    session and never raises out (failures are recorded on the run).

    ``teardown`` controls whether per-run plugin resources (the reused Chromium)
    are released when this run ends. A chunked series passes ``teardown=False`` to
    keep the browser warm across chunks, then calls :func:`teardown_plugins` once at
    the end; a standalone run leaves it ``True`` so nothing leaks between runs.
    """
    log.info("Run %s starting", run_id)
    plugins: list[BenchmarkPlugin] = []
    load = None  # the background load (`background_load`), stopped in ``finally`` too
    try:
        with session_scope() as session:
            run = session.get(Run, run_id)
            if run is None:
                log.error("Run %s not found", run_id)
                return
            # A run can be cancelled while it's still queued behind the coordination
            # lock (status flipped to FAILED by /runs/{id}/cancel). Don't execute it —
            # otherwise a "cancelled" run would still run and write results (dirty data).
            if run.status != RunStatus.PENDING:
                log.info("Run %s no longer pending (%s) — skipping execution", run_id, run.status)
                return
            run.status = RunStatus.RUNNING
            run.started_at = datetime.now(timezone.utc)
            config = run.config_used or get_config(session)
            iterations = run.iterations or 1

            # Capture the firewall/SQM settings in effect, so this run's score is
            # attributable to a configuration profile. Best-effort: never fail the
            # run if discovery is unavailable.
            try:
                from .providers import get_provider
                from .settings_profile import fingerprint, normalize

                normalized = normalize(get_provider().discover())
                run.settings = normalized
                run.settings_fingerprint = fingerprint(normalized)
            except Exception:  # noqa: BLE001
                log.warning("Run %s: could not capture firewall settings", run_id, exc_info=True)
            session.commit()

            # How loaded the NAS is, read now and again when the iterations finish, so the
            # run carries the kernel's account of its own window (`host_pressure`).
            from . import host_pressure as _host_pressure

            pressure_start = _host_pressure.snapshot()

            plugins = iter_plugins()
            per_plugin: dict[str, list[PluginResult]] = {p.name: [] for p in plugins}
            # Per-plugin iteration count: a plugin's config section may cap how many of the
            # run's iterations it actually runs (e.g. browser.iterations < the cheap probes),
            # so the heavy browser samples fewer times. Headline metric medians use every
            # captured sample (skip-missing) so a capped plugin stays unbiased; only the
            # legacy SOPS confidence band is restricted to full-suite rounds (below).
            def _plugin_count(name: str) -> int:
                section = config.get(name, {}) or {}
                # A run may leave a plugin out entirely (`{"icmp": {"skip": True}}` via
                # config_overrides): the duel's browser-only legs, where every crown
                # metric is browser-derived and the probes are a share of each leg spent
                # measuring nothing the verdict reads. Skipped means no result rows, so
                # the metrics are simply absent — never fabricated.
                if section.get("skip") or section.get("enabled") is False:
                    return 0
                cap = section.get("iterations")
                if cap is None:
                    return iterations
                try:
                    return max(1, min(iterations, int(cap)))
                except (TypeError, ValueError):
                    return iterations

            plugin_counts = {p.name: _plugin_count(p.name) for p in plugins}
            probe_timeout_s = _probe_timeout_s(config)
            artifact_base = os.path.abspath(get_settings().artifact_dir)
            iteration_durations: list[float] = []
            weights = config.get("weights", {})
            thresholds = config.get("thresholds", {})
            completion_weights = config.get("completion_weights", {})
            completion_thresholds = config.get("completion_thresholds", {})

            # Score every iteration independently so we can report a robust
            # central value and a confidence band, instead of a single noisy
            # value — for both the SOPS (human-feel) and Completion axes.
            iteration_scores: list[float] = []
            iteration_metric_values: list[dict] = []
            completion_scores: list[float] = []
            completion_metric_values: list[dict] = []
            # Per-iteration {plugin: metrics}, fed to the methodology-aware scorer for
            # the at-measure Score row (the new (run × methodology) record).
            iteration_plugin_metrics: list[dict] = []

            # The background household mix, when enabled, runs across every iteration so
            # each profile is measured with the same flows sharing the line
            # (`background_load`). Off by default; it never fails a run.
            from . import background_load as _background_load

            # Every config from `get_config` carries the section (DEFAULT_CONFIG); a config
            # without it is idle, the same as ``enabled: False``.
            load_section = config["background_load"] if "background_load" in config else None
            load = _background_load.BackgroundLoad(load_section).start()

            for i in range(iterations):
                # Cancelled? The in-process request first (a session's own cancel, or the
                # cancel route in this process), then the row — re-read, since this session
                # does not expire on commit — for a FAILED written by anyone else. Asked
                # before every iteration so a cancel costs at most the iteration in flight.
                stop = _stop_reason(run_id)
                if stop is None and i > 0:
                    session.refresh(run, attribute_names=["status", "error"])
                    if run.status == RunStatus.FAILED:
                        stop = run.error or f"{CANCELLED_PREFIX}."
                if stop is not None:
                    run.status = RunStatus.FAILED
                    run.error = (
                        f"{stop.rstrip('.')}. Stopped after {i} of {iterations} iteration(s); "
                        "nothing from this run was scored."
                    )
                    run.finished_at = datetime.now(timezone.utc)
                    session.commit()
                    log.info("Run %s stopped before iteration %s/%s: %s", run_id, i + 1, iterations, stop)
                    return
                it_start = perf_counter()
                log.info("Run %s: iteration %s/%s", run_id, i + 1, iterations)
                iter_metrics: dict[str, dict] = {}
                ran_full_suite = True
                for plugin in plugins:
                    if i >= plugin_counts[plugin.name]:
                        ran_full_suite = False  # this plugin opted out of this round
                        continue
                    # The plugin's section plus WHICH iteration this is: a plugin that does
                    # something expensive once per run (the browser's repeat-visit load)
                    # needs to know it is on the first round, and the config is the only
                    # thing that crosses into the probe worker.
                    section = {
                        **config.get(plugin.name, {}),
                        "_iteration": i,
                        "_iteration_count": iterations,
                    }
                    # A probe is the one call that hands control to something we do not
                    # own; bounded so a wedged socket or browser can never park the
                    # pipeline (``probes``). A timeout comes back as an ordinary failed
                    # measurement, so nothing downstream needs to know.
                    result = probes.run_plugin(plugin, section, timeout_s=probe_timeout_s)
                    per_plugin[plugin.name].append(result)
                    # The coordination lock's holder is alive and making progress. Said
                    # here rather than once per run because a run is the long thing: the
                    # stall watchdog reads the gap between beats, so it has to be stamped
                    # at the granularity work actually happens at.
                    coordinator.beat()
                    if result.success:
                        # Interpret raw → scoreable metrics (the cache); raw is kept
                        # as the source of truth so this can be re-derived later.
                        result.metrics = derive(plugin.name, result.raw, artifact_base)
                        iter_metrics[plugin.name] = result.metrics
                    else:
                        log.warning(
                            "Run %s iter %s: plugin '%s' failed: %s",
                            run_id, i + 1, plugin.name, result.error,
                        )
                iteration_plugin_metrics.append(iter_metrics)
                b = compute_score(iter_metrics, weights=weights, thresholds=thresholds)
                # Only full-suite rounds feed the SOPS confidence band — a plugin running
                # fewer iterations would otherwise make the band heterogeneous (its metrics
                # still land in the headline median via skip-missing).
                if ran_full_suite:
                    iteration_scores.append(b.sops)
                iteration_metric_values.append(b.metric_values)
                cb = compute_completion(iter_metrics, completion_weights, completion_thresholds)
                if cb.subscores:  # only when completion metrics were captured
                    completion_scores.append(cb.sops)
                completion_metric_values.append(cb.metric_values)
                iteration_durations.append((perf_counter() - it_start) * 1000.0)
                run.iterations_completed = i + 1
                session.commit()  # surface progress to pollers

            # The test desktop's turn (`desktop`): with the NAS done, a ready desktop measures
            # the same profile while this run still holds it. Nothing is pending on this
            # session here, so the desktop's upload is never blocked by it.
            from . import desktop as _desktop
            from .lab import lab_config as _lab_config

            turn = _desktop.give_turn(run_id, _lab_config(config),
                                      stopped=lambda: _stop_reason(run_id) is not None,
                                      beat=coordinator.beat)
            if turn == "stopped":
                run.status = RunStatus.FAILED
                run.error = (f"{(_stop_reason(run_id) or CANCELLED_PREFIX).rstrip('.')}. Stopped while "
                             "the test desktop was measuring; nothing from this run was scored.")
                run.finished_at = datetime.now(timezone.utc)
                session.commit()
                return

            # Per-plugin display aggregation (median central value + per-metric stats).
            # Store the raw observations per iteration as the immutable source of truth.
            for plugin in plugins:
                results = per_plugin[plugin.name]
                if not results and plugin_counts[plugin.name] == 0:
                    # Skipped for this run (see `_plugin_count`): no row at all, so the
                    # run's record says the plugin was not measured rather than that it
                    # failed, and nothing downstream reads an empty result as a value.
                    continue
                agg = _aggregate(results)
                session.add(
                    BenchmarkResult(
                        run_id=run_id,
                        plugin=plugin.name,
                        success=agg["success"],
                        error=agg["error"],
                        duration_ms=agg["duration_ms"],
                        metrics=agg["metrics"],
                        details=agg["details"],
                        raw={"iterations": [r.raw for r in results]},
                    )
                )

            # The portable plugin's reading is also filed as a home sample for the Away
            # test's "vs home" (its own table; never a score input). Best-effort.
            if per_plugin.get("portable"):
                try:
                    from . import portable as _portable

                    _portable.record_server_run(session, run, per_plugin["portable"])
                except Exception:  # noqa: BLE001 — a reference row must never fail a run
                    log.warning("Run %s: could not file the portable home sample", run_id, exc_info=True)

            # Robust headline: score the median of each metric across iterations.
            breakdown = compute_score(
                _plugin_metrics_from_values(_median_values(iteration_metric_values)),
                weights=weights,
                thresholds=thresholds,
            )
            sops_stdev = round(pstdev(iteration_scores), 2) if len(iteration_scores) > 1 else 0.0
            sops_min = round(min(iteration_scores), 2) if iteration_scores else None
            sops_max = round(max(iteration_scores), 2) if iteration_scores else None

            # Completion headline — separate axis. NULL when no completion metrics
            # were captured this run.
            c_breakdown = compute_completion(
                _plugin_metrics_from_values(
                    _median_values(completion_metric_values), COMPLETION_METRIC_SOURCES
                ),
                completion_weights,
                completion_thresholds,
            )
            has_completion = bool(c_breakdown.subscores)
            comp_stdev = (
                round(pstdev(completion_scores), 2) if len(completion_scores) > 1 else 0.0
            ) if completion_scores else None

            score_result = ScoreResult(
                    run_id=run_id,
                    sops=breakdown.sops,
                    sops_stdev=sops_stdev,
                    sops_min=sops_min,
                    sops_max=sops_max,
                    subscores=breakdown.subscores,
                    weights_used=breakdown.weights_used,
                    metric_values=breakdown.metric_values,
                    rubric_version=config.get("rubric_version"),
                    derivation_version=DERIVATION_VERSION,
                    completion=c_breakdown.sops if has_completion else None,
                    completion_stdev=comp_stdev if has_completion else None,
                    completion_min=(
                        round(min(completion_scores), 2) if completion_scores else None
                    ),
                    completion_max=(
                        round(max(completion_scores), 2) if completion_scores else None
                    ),
                    completion_subscores=c_breakdown.subscores if has_completion else None,
                    completion_weights_used=c_breakdown.weights_used if has_completion else None,
                    completion_metric_values=c_breakdown.metric_values if has_completion else None,
            )
            session.add(score_result)

            run.background_load = load.stop() if load.enabled else None
            try:
                run.host_pressure = _host_pressure.summarize(pressure_start, _host_pressure.snapshot())
            except Exception:  # noqa: BLE001 — a host reading must never fail a run
                log.debug("Run %s: host pressure unavailable", run_id, exc_info=True)

            # Record the at-measure score in the (run × methodology) table under the
            # current methodology, scored across all its axes (Speed/Smoothness/…),
            # and stamp the run with the methodology it was interpreted under.
            from .methodology import ensure_current_methodology

            methodology = ensure_current_methodology(session, config)
            run.methodology_version = methodology.version
            from .methodology import client_set_from_config, site_set_from_config

            browser_results = per_plugin.get("browser") or []
            # The result rows were added above but not yet flushed, and the instrument-health
            # assessment reads them off `run.results` (autoflush is off on this session). One
            # flush, so a run is graded against the readings it just produced rather than
            # against whatever the relationship last loaded.
            session.flush()
            score_metrics_under(
                session, run_id, methodology.version, methodology, iteration_plugin_metrics,
                site_set=site_set_from_config(config),
                client_set=client_set_from_config(config),
                pages_missing=missing_pages(
                    config, {"iterations": [r.raw for r in browser_results]} if browser_results else None
                ),
                run=run,
            )


            run.per_iteration_ms = (
                round(mean(iteration_durations), 3) if iteration_durations else None
            )

            # Read-after integrity check: confirm the firewall settings under test
            # never changed mid-run. The start fingerprint was captured above; if a
            # re-read now yields a *different* one, something (another tuner, or a
            # direct OPNsense edit) moved the config while we were measuring, so what
            # we tested isn't what we thought — discard the run. Best-effort: only a
            # confirmed mismatch fails it (a failed re-read can't prove drift).
            start_fp = run.settings_fingerprint
            end_fp = None
            try:
                from .providers import get_provider
                from .settings_profile import fingerprint, normalize

                end_fp = fingerprint(normalize(get_provider().discover()))
            except Exception:  # noqa: BLE001 — can't prove drift; don't punish the run
                log.warning("Run %s: post-run settings re-read failed", run_id, exc_info=True)

            if start_fp and end_fp and start_fp != end_fp:
                run.status = RunStatus.FAILED
                run.error = (
                    f"Firewall settings changed mid-run ({start_fp} → {end_fp}); "
                    "measurement discarded."
                )
                run.finished_at = datetime.now(timezone.utc)
                session.commit()
                log.warning(
                    "Run %s failed integrity check: settings drifted %s → %s",
                    run_id, start_fp, end_fp,
                )
                return

            run.status = RunStatus.COMPLETE
            run.finished_at = datetime.now(timezone.utc)
            session.commit()
            log.info(
                "Run %s complete: SOPS=%.2f ±%.2f (%s iteration(s))",
                run_id, breakdown.sops, sops_stdev, iterations,
            )
            # Nudge the crown follower: this run's data may have moved the crown. A pure
            # in-memory queue append, evaluated cheaply on the next scheduler tick.
            try:
                from . import crown_follower

                crown_follower.notify_run_complete(run.settings_fingerprint)
            except Exception:  # noqa: BLE001 — a notify must never affect the run
                log.debug("Crown follower notify failed", exc_info=True)
    except Exception as exc:  # noqa: BLE001 — never let a background task crash silently
        log.exception("Run %s failed", run_id)
        with session_scope() as session:
            run = session.get(Run, run_id)
            if run is not None:
                run.status = RunStatus.FAILED
                run.error = f"{type(exc).__name__}: {exc}"
                run.finished_at = datetime.now(timezone.utc)
                session.commit()
    finally:
        # Release per-run plugin resources (e.g. the reused Chromium) so nothing leaks
        # between runs — unless the caller is running a chunked series and asked to keep
        # them warm across chunks (teardown=False), in which case it calls
        # teardown_plugins() itself once the series ends. Never raises.
        #
        # This MUST go through :func:`teardown_plugins`, which routes the close onto the
        # probe worker. Calling ``plugin.teardown()`` here — on the runner's own thread —
        # is the bug that ate the host: Playwright's sync objects are bound to the thread
        # that created them, and the plugin ran on the probe worker, so ``browser.close()``
        # from this thread raises a cross-thread greenlet error, gets swallowed by the
        # plugin's best-effort handler, and drops the handles **without closing anything**.
        # The result was one orphaned node driver + Chromium tree per standalone run —
        # every scheduled monitoring run, every challenger-race iteration, every refresh
        # and sweep variant — accumulating until the host OOMed. ``teardown_plugins`` has
        # always done this correctly; the two paths had simply drifted apart.
        _clear_stop(run_id)
        if load is not None:
            load.stop()  # idempotent; stops the flows on a cancel or a crash too
        if teardown:
            teardown_plugins()



def apply_warmup_report(session) -> dict:
    """Read-only diagnostic: do the first chunks after a firewall apply read low?

    Every explore quick test is 5 iterations measured immediately after a ``setPipe`` +
    reconfigure, compared against profiles whose pooled medians were mostly collected while
    they sat live and warm. If a freshly-applied profile's first chunk carries a penalty,
    that asymmetry contaminates every quick verdict and the recommendation ledger's whole
    calibration table — and it is a measurement bug, not a modelling one. The duel already
    guards against it (``duel.settle_seconds`` + interleaving); the profile test does not.

    Method: group profile-test chunks by ``job_group``, order each group's chunks by run id
    (creation order), center every chunk's persisted Overall (``Score.axis_scores['overall']``
    under the current methodology) on its OWN group's median — removing profile identity —
    and aggregate the centered deltas by chunk position. ``current_test`` chunks, which
    never write the firewall, get the same treatment as the CONTROL: their first-chunk
    effect is session-start cost (browser cold start and the like), so
    ``apply_effect = profile_test chunk-1 delta − current_test chunk-1 delta`` isolates
    what the apply itself costs. Diagnosis only — no score is changed.
    """
    from .config_store import get_config
    from .methodology import ensure_current_methodology, latest_score

    methodology = ensure_current_methodology(session, get_config(session))
    rows = session.execute(
        select(Run.job_group, Run.id, Score.axis_scores, Score.comparability)
        .join(Score, Score.run_id == Run.id)
        .where(
            Run.status == RunStatus.COMPLETE,
            Run.job_group.isnot(None),
            Score.methodology_version == methodology.version,
            latest_score(),
        )
        .order_by(Run.id)
    ).all()

    groups: dict[str, list[float]] = {}
    for job_group, _run_id, axis_scores, comparability in rows:
        if comparability == "incomparable":
            continue
        overall = (axis_scores or {}).get("overall")
        if overall is None:
            continue
        if job_group.startswith(("profile_test-", "current_test-")):
            groups.setdefault(job_group, []).append(float(overall))

    def _series(prefix: str) -> dict:
        by_index: dict[int, list[float]] = {}
        used = 0
        for job_group, overalls in groups.items():
            # One-chunk groups carry no within-group contrast — centering them yields 0 by
            # construction and would dilute every bucket toward "no effect".
            if not job_group.startswith(prefix) or len(overalls) < 2:
                continue
            used += 1
            center = median(overalls)
            for idx, overall in enumerate(overalls, start=1):
                by_index.setdefault(idx, []).append(overall - center)
        chunks = [
            {
                "chunk": idx,
                "groups": len(deltas),
                "median_delta": round(median(deltas), 2),
                "mean_delta": round(mean(deltas), 2),
            }
            for idx, deltas in sorted(by_index.items())
        ]
        first = [d for idx, ds in by_index.items() if idx == 1 for d in ds]
        later = [d for idx, ds in by_index.items() if idx >= 2 for d in ds]
        return {
            "groups": used,
            "chunks": chunks,
            "first_chunk_delta": round(median(first), 2) if first else None,
            "later_chunks_delta": round(median(later), 2) if later else None,
        }

    tested = _series("profile_test-")
    control = _series("current_test-")
    apply_effect = None
    if tested["first_chunk_delta"] is not None and control["first_chunk_delta"] is not None:
        apply_effect = round(tested["first_chunk_delta"] - control["first_chunk_delta"], 2)
    return {
        "methodology_version": methodology.version,
        # Chunks measured right after a firewall apply (profile tests)…
        "after_apply": tested,
        # …vs chunks with no apply at all (current tests) — the control.
        "no_apply_control": control,
        # First-chunk penalty net of session-start cost. Negative = the apply itself
        # depresses the first chunk; near zero = no settle problem, the noise is elsewhere.
        "apply_effect": apply_effect,
        "note": (
            "Deltas are each chunk's Overall minus its own test's median, aggregated by "
            "chunk position — a persistent negative first chunk after applies (and not in "
            "the control) means freshly-applied profiles measure low and quick tests are "
            "biased against every candidate."
        ),
    }
