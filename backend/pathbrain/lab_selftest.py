"""The self-test: how different does one profile look from itself?

A gap between two profiles means something only if it is bigger than the gap between two
rounds of the same profile. This module measures that second gap, per metric and in the
metric's own unit (milliseconds for the paints), and sets it beside the spread between
profiles.

It needs no session of its own. Two runs of one profile, close together in time, are
already on record from two places: "Test current
profile" (the same profile over and over, no firewall write), and the ring, whose reference
profile recurs every few legs. So this only reads.

The spread between profiles has a rival explanation: profiles are measured on different days,
and a site that got slower in December makes every profile measured in December look slow. So
the spread is also computed with the profile names shuffled among each day's runs. Only a
spread wider than that belongs to the profiles.

Two instruments are read separately and never mixed: the NAS browser (what the profile
scatter shows) and the desktop lab.

Only runs measured without background load count here: the question is how profiles compare
under ordinary page loading.

The arithmetic. ``p95`` is the size 19 of 20 same-profile gaps stay under. ``p95 / 1.96`` is
the noise of one round, taken from the tail so that occasional bad rounds are paid for. The
median of k rounds carries that noise times ``1.2533 / sqrt(k)`` (never less than a normal
median does). A match's gap is called when it passes 1.96 of those (one false call in 20),
and is *reliably detected* when the true gap is 1.2816 more than that (9 times in 10).
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from . import lab
from .config_store import get_config
from .domain.lab import PAIR_GAP_MINUTES
from .domain.lab_selftest import (
    DroppedLoads,
    Match,
    MatchMetric,
    MetricNoise,
    RoundsNeeded,
    SelfTest,
)
from .logging_config import get_logger
from .methodology import ensure_current_methodology, latest_score, overall_metrics
from .metrics import METRICS
from .models import LabSample, Run, RunStatus, Score
from .settings_overrides import effective_fingerprint

log = get_logger("lab_selftest")

#: Fewer same-profile pairs than this and the 95% figure is just the largest gap seen.
MIN_PAIRS = 20
#: A profile's median joins the spread only with this many runs, so one odd run isn't a corner.
MIN_PROFILE_RUNS = 10
#: A profile's median for one day needs this many runs.
MIN_DAY_RUNS = 3
#: Shuffles behind ``chance_spread_p95``.
SHUFFLES = 100
ROUND_COUNTS = (1, 3, 5, 10, 20, 40)

_Z_FALSE_CALL = 1.96
_Z_POWER = 1.2816
_MEDIAN_FACTOR = 1.2533

#: The desktop metrics worth a verdict: the paints, then the lab's stand-ins for smoothness.
_DESKTOP = {
    "first_paint": ("First Contentful Paint", "ms"),
    "largest_paint": ("Largest Contentful Paint", "ms"),
    "wait_after_first_paint": ("Wait after first paint", "ms"),
    "longest_freeze": ("Longest freeze", "ms"),
    "layout_shift": ("Layout shift", ""),
    "blocking_time": ("Blocking time", "ms"),
}


class _Reading:
    """One run as one instrument saw it. ``sites`` holds each metric's value per site
    (``{metric: {site: value}}``; the NAS has one value over all its pages, under ""), and
    two runs are only ever compared site by site (:func:`_gap`). A desktop's site is named with
    the PC that loaded it, so one PC is never compared with another. ``values`` is one number per
    metric for ranking profiles (:func:`_level`)."""

    __slots__ = ("run_id", "fp", "at", "sites", "device", "values")

    def __init__(self, run_id: int, fp: str, at: datetime, sites: dict[str, dict[str, float]],
                 device: str | None = None):
        self.run_id, self.fp, self.at, self.sites, self.device = run_id, fp, at, sites, device
        self.values: dict[str, float] = {}


def _level(readings: list[_Reading]) -> list[_Reading]:
    """Fill in ``values``: how far the run's sites sat from each site's usual value (the
    median over sites), put back on the metric's own scale. A run that missed a slow site
    then isn't mistaken for a fast one."""
    usual: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in readings:
        for metric, by_site in r.sites.items():
            for site, v in by_site.items():
                usual[metric][site].append(v)
    typical = {m: {s: median(v) for s, v in by_site.items()} for m, by_site in usual.items()}
    for r in readings:
        r.values = {
            m: median(v - typical[m][s] for s, v in by_site.items()) + median(typical[m].values())
            for m, by_site in r.sites.items() if by_site
        }
    return readings


def _gap(x: _Reading, y: _Reading, metric: str) -> float | None:
    """x minus y: each site against itself, then the median over the sites both loaded, by
    the lab's own rule for a pair (`lab._over_sites`)."""
    if metric not in x.sites or metric not in y.sites:
        return None
    a, b = x.sites[metric], y.sites[metric]
    return lab._over_sites([a[s] - b[s] for s in a if s in b])


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _nas_readings(session: Session, since: datetime, version: str,
                  keys: tuple[str, ...]) -> list[_Reading]:
    rows = session.execute(
        select(Run.id, effective_fingerprint(), Run.started_at,
               *[Score.metric_values[k].as_float() for k in keys])
        .join(Score, Score.run_id == Run.id)
        .where(Run.status == RunStatus.COMPLETE, Run.started_at >= since,
               Score.methodology_version == version,
               Score.comparability != "incomparable", latest_score())
        .order_by(Run.started_at, Run.id)
    ).all()
    return _level([
        _Reading(rid, fp, _utc(at), {k: {"": float(v)} for k, v in zip(keys, values) if v is not None})
        for rid, fp, at, *values in rows if fp
    ])


def _machine(w: lab.WindowReading) -> str:
    """The PC, how it was connected and how it loaded its pages: a laptop on a cable and on Wi-Fi
    is never one machine."""
    return f"{w.device or ''}|{w.link or ''}|{w.way or ''}"


def _desktop_readings(session: Session, days: int, now: datetime) -> list[_Reading]:
    return _level([
        _Reading(w.window_id, w.fingerprint, w.started_at,
                 {m: {f"{_machine(w)}|{site}": got[m] for site, got in w.sites.items() if m in got}
                  for m in _DESKTOP}, _machine(w))
        for w in lab.window_readings(session, None, days=days, now=now)
        if w.condition == lab.CROWN_CONDITION
    ])


def _loaded_runs(session: Session, since: datetime) -> set[int]:
    """Runs measured with background load on. They are left out of every figure."""
    rows = session.execute(
        select(Run.id, Run.background_load)
        .where(Run.started_at >= since, Run.background_load.is_not(None))
    ).all()
    return {rid for rid, load in rows if load is not None and load.enabled}


def _close(x: _Reading, y: _Reading) -> bool:
    return y.at - x.at <= timedelta(minutes=PAIR_GAP_MINUTES)


def _same_profile_gaps(readings: list[_Reading], metric: str) -> list[float]:
    """|gap| between each run and the same profile's next run on the same machine, when that
    came soon after."""
    last: dict[tuple[str, str | None], _Reading] = {}
    out: list[float] = []
    for r in readings:
        if metric not in r.values:
            continue
        key = (r.fp, r.device)
        prev = last[key] if key in last else None
        if prev is not None and _close(prev, r):
            gap = _gap(r, prev, metric)
            if gap is not None:
                out.append(abs(gap))
        last[key] = r
    return out


def _day_gaps(readings: list[_Reading], metric: str) -> list[float]:
    """|gap| between one profile's median on a day and its median on the next day it ran."""
    by_day: dict[str, dict[object, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in readings:
        if metric in r.values:
            by_day[r.fp][r.at.date()].append(r.values[metric])
    out: list[float] = []
    for days in by_day.values():
        meds = [median(v) for _d, v in sorted(days.items()) if len(v) >= MIN_DAY_RUNS]
        out += [abs(b - a) for a, b in zip(meds, meds[1:])]
    return out


def _p95(gaps: list[float]) -> float:
    ordered = sorted(gaps)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


def _median_noise(p95: float, rounds: int) -> float:
    """The noise on the median gap of ``rounds`` rounds."""
    return p95 / _Z_FALSE_CALL * (_MEDIAN_FACTOR if rounds > 1 else 1.0) / math.sqrt(rounds)


def needed_gap(p95: float, rounds: int) -> float:
    """The median gap a match must show before it is called: past chance 19 times in 20."""
    return _Z_FALSE_CALL * _median_noise(p95, rounds)


def detectable_gap(p95: float, rounds: int) -> float:
    """The true gap a match of ``rounds`` rounds calls 9 times in 10."""
    return (_Z_FALSE_CALL + _Z_POWER) * _median_noise(p95, rounds)


def _profile_medians(names: list[str], values: list[float]) -> list[tuple[float, str]]:
    """Each profile's median, best first (every metric here is better lower)."""
    by_fp: dict[str, list[float]] = defaultdict(list)
    for fp, value in zip(names, values):
        by_fp[fp].append(value)
    return sorted((median(v), fp) for fp, v in by_fp.items() if len(v) >= MIN_PROFILE_RUNS)


def _chance_spread(readings: list[_Reading], metric: str) -> float:
    """The spread days and luck make on their own, 19 times in 20: the same runs with the
    profile names shuffled within each day. Seeded, so the same runs give the same answer."""
    have = [r for r in readings if metric in r.values]
    values = [r.values[metric] for r in have]
    days: dict[object, list[int]] = defaultdict(list)
    for i, r in enumerate(have):
        days[r.at.date()].append(i)
    rng = random.Random(0)
    names = [r.fp for r in have]
    spreads: list[float] = []
    for _ in range(SHUFFLES):
        for where in days.values():
            dealt = [names[i] for i in where]
            rng.shuffle(dealt)
            for i, fp in zip(where, dealt):
                names[i] = fp
        medians = _profile_medians(names, values)
        spreads.append(medians[-1][0] - medians[0][0])
    return _p95(spreads)


def _noise(instrument: str, metric: str, label: str, unit: str,
           readings: list[_Reading]) -> MetricNoise:
    have = [r for r in readings if metric in r.values]
    values = [r.values[metric] for r in have]
    gaps = _same_profile_gaps(readings, metric)
    day_gaps = _day_gaps(readings, metric)
    profiles = _profile_medians([r.fp for r in have], values)
    digits = 1 if unit == "ms" else 4
    out = MetricNoise(instrument=instrument, metric=metric, label=label, unit=unit,
                      pairs=len(gaps), status="thin", profiles=len(profiles))
    if values:
        out.typical = round(median(values), digits)
    if gaps:
        out.same_profile_gap_median = round(median(gaps), digits)
    if day_gaps:
        out.day_to_day_p95 = round(_p95(day_gaps), digits)
    if len(profiles) >= 2:
        (best, out.best_fingerprint), (worst, out.worst_fingerprint) = profiles[0], profiles[-1]
        spread = worst - best
        out.spread = round(spread, digits)
        chance = _chance_spread(readings, metric)
        out.chance_spread_p95 = round(chance, digits)
        out.spread_is_real = spread > chance
    if len(gaps) < MIN_PAIRS:
        return out
    p95 = _p95(gaps)
    out.same_profile_gap_p95 = round(p95, digits)
    if p95 <= 0:
        out.status = "no_variation"
        return out
    out.status = "ok"
    out.detectable = [RoundsNeeded(rounds=k, detectable=round(detectable_gap(p95, k), digits))
                      for k in ROUND_COUNTS]
    return out


def _match_metric(noise: MetricNoise, a: str, b: str, readings: list[_Reading]) -> MatchMetric:
    metric = noise.metric
    sides = [r for r in readings if r.fp in (a, b) and metric in r.values]
    gaps: list[float] = []
    i = 0
    while i < len(sides) - 1:
        x, y = sides[i], sides[i + 1]
        gap = _gap(x, y, metric) if x.fp != y.fp and _close(x, y) else None
        if gap is not None:
            gaps.append(gap if x.fp == a else -gap)
            i += 2
        else:
            i += 1
    digits = 1 if noise.unit == "ms" else 4
    out = MatchMetric(instrument=noise.instrument, metric=metric, label=noise.label,
                      unit=noise.unit, pairs=len(gaps),
                      a_wins=sum(g < 0 for g in gaps), b_wins=sum(g > 0 for g in gaps))
    va = [r.values[metric] for r in sides if r.fp == a]
    vb = [r.values[metric] for r in sides if r.fp == b]
    if va and vb:
        out.unpaired_gap = round(median(va) - median(vb), digits)
    if not gaps:
        return out
    gap = median(gaps)
    out.paired_gap = round(gap, digits)
    if noise.status != "ok" or noise.same_profile_gap_p95 is None:
        return out
    need = needed_gap(noise.same_profile_gap_p95, len(gaps))
    out.needed_gap = round(need, digits)
    out.call = "within_noise" if abs(gap) <= need else "a" if gap < 0 else "b"
    return out


def dropped_loads(session: Session, *, since: datetime) -> DroppedLoads:
    """Where every planned page load went, over the runs the lab offered as windows.

    `lab.why_not_counted` decides whether a load counts; one that doesn't is filed here under
    the first reason that ruled it out. A load that never reached PathBrain leaves no row, so
    it shows only as the shortfall against the plan (sites times loads per site, from the
    settings the run started with). A run the desktop sent nothing for has no plan: PathBrain
    gives no turn to a desktop that is away or in use, and doesn't record which it was."""
    runs = session.execute(
        select(Run, Run.config_used["lab"], effective_fingerprint())
        .options(load_only(Run.id, Run.status, Run.started_at, Run.finished_at))
        .where(Run.started_at >= since, Run.finished_at.is_not(None), Run.status != RunStatus.FORCED)
    ).all()
    by_run: dict[int, list[LabSample]] = defaultdict(list)
    for s in session.scalars(select(LabSample).join(Run, LabSample.run_id == Run.id)
                             .where(Run.started_at >= since)):
        by_run[s.run_id].append(s)
    out = DroppedLoads()
    full: list[float] = []
    short: list[float] = []
    for run, section, fp in runs:
        cfg = lab.lab_config({"lab": section} if section else {})
        samples = by_run[run.id] if run.id in by_run else []
        if not cfg.enabled and not samples:
            continue
        out.windows += 1
        if not samples:
            out.windows_with_no_loads += 1
            continue
        planned = len(cfg.sites) * cfg.loads_per_site if cfg.enabled else len(samples)
        out.planned += planned
        out.never_arrived += max(0, planned - len(samples))
        start, end = _utc(run.started_at), _utc(run.finished_at)
        counted = 0
        for s in samples:
            rec = s.record
            at = lab._parse(rec.recorded_at)
            if lab.why_not_counted(rec, run, fp) is None:
                counted += 1
                if rec.fcp_ms is None or rec.lcp_ms is None:
                    out.counted_without_a_paint += 1
            elif run.status not in lab.JUDGED:
                out.run_did_not_complete += 1
            elif not fp:
                out.profile_unknown += 1
            elif at is None:
                out.unreadable_time += 1
            elif at < start:
                out.before_run_started += 1
            elif at > end:
                out.after_run_ended += 1
            elif rec.hidden_before_paint:
                out.hidden_before_paint += 1
            else:
                out.another_reason += 1
        out.counted += counted
        minutes = (end - start).total_seconds() / 60
        if counted < planned:
            out.windows_short += 1
            short.append(minutes)
        else:
            full.append(minutes)
    out.full_window_minutes = round(median(full), 1) if full else None
    out.short_window_minutes = round(median(short), 1) if short else None
    return out


def _default_match(metrics: list[MetricNoise], keys: tuple[str, ...]) -> tuple[str, str] | None:
    """The fastest profile on the first paint leg against the fastest on the other: the two
    corners of the scatter."""
    best = [m.best_fingerprint for k in keys for m in metrics
            if m.instrument == "nas" and m.metric == k and m.best_fingerprint]
    return (best[0], best[1]) if len(best) >= 2 and best[0] != best[1] else None


def report(session: Session, *, days: int = 30, a: str | None = None, b: str | None = None,
           now: datetime | None = None) -> SelfTest:
    """Same-profile noise beside the profile spread, one match, and the dropped loads.

    ``a`` and ``b`` pick the match; left out, it is the fastest first paint profile against
    the fastest largest paint profile."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    loaded = _loaded_runs(session, since)
    methodology = ensure_current_methodology(session, get_config(session))
    keys = tuple(overall_metrics(methodology.definition)[0])
    registry = {m.key: m for m in METRICS}
    readings = {
        "nas": [r for r in _nas_readings(session, since, methodology.version, keys) if r.run_id not in loaded],
        "desktop": [r for r in _desktop_readings(session, days, now) if r.run_id not in loaded],
    }
    metrics = [_noise("nas", k, registry[k].label, registry[k].unit, readings["nas"]) for k in keys]
    metrics += [_noise("desktop", k, label, unit, readings["desktop"])
                for k, (label, unit) in _DESKTOP.items()]
    chosen = (a, b) if a and b else _default_match(
        metrics, tuple(k for k in keys if registry[k].unit == "ms"))
    match = None
    if chosen is not None and chosen[0] != chosen[1]:
        match = Match(a=chosen[0], b=chosen[1], metrics=[
            _match_metric(m, chosen[0], chosen[1], readings[m.instrument]) for m in metrics])
    log.info("Self-test over %d day(s): %d NAS and %d desktop reading(s)", days,
             len(readings["nas"]), len(readings["desktop"]))
    return SelfTest(days=days, methodology_version=methodology.version, metrics=metrics,
                    dropped=dropped_loads(session, since=since), match=match)
