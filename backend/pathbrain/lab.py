"""The desktop lab: real page loads measured on a powerful machine outside the NAS.

The NAS's headless Chromium is a weak instrument: a busy NAS moved scores about 30 times
more than the profiles did. The lab moves the measuring to a wired desktop. The field
recorder extension, in lab mode, asks PathBrain every 30 seconds whether a profile is live for
testing (:func:`current_window`). PathBrain answers with the run in progress once
it is the desktop's turn in it (`desktop.give_turn`), because a run is exactly the stretch of
time where one profile is applied and checked: the runner reads the firewall's fingerprint
at the start and fails the run if it moved by the end. The
desktop loads the lab sites in a window of its own, then posts what each load measured
(:func:`store_batch`).

So PathBrain only switches settings and keeps the books; the desktop does the measuring.
A sample counts only if its run completed and the sample was recorded inside the run's
window (:func:`summary`). Raw samples are append-only and never rewritten.

Off by default (``config["lab"]["enabled"]``). Nothing here touches the firewall.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import desktop
from .background_load import condition_of
from .domain.lab import (
    DEFAULT_RULE,
    LAB_METRICS,
    PAINT_INTERSECTION,
    RULE_STEPS,
    Standing,
    Standings,
    HeadToHead,
    LabBatch,
    LabConfig,
    LabStored,
    LabSummary,
    LabSummaryRow,
    LabWindow,
    MetricTally,
    PairResult,
    WindowReading,
)
from .logging_config import get_logger
from .models import LabSample, Run, RunStatus
from .settings_overrides import effective_fingerprint

log = get_logger("lab")



class BatchRefused(ValueError):
    """The batch names a run PathBrain doesn't have."""


def lab_config(config: dict) -> LabConfig:
    """The ``lab`` section over its defaults (a config without one is a lab that is off)."""
    return LabConfig.model_validate(config["lab"]) if "lab" in config else LabConfig()


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def current_window(session: Session, config: dict, *, now: datetime | None = None) -> LabWindow:
    """The run in progress, if the lab is on and it is the desktop's turn in that run."""
    cfg = lab_config(config)
    if not cfg.enabled:
        return LabWindow(open=False, reason="lab_off")
    now = now or datetime.now(timezone.utc)
    row = session.execute(
        select(Run, effective_fingerprint().label("fp")).where(Run.status == RunStatus.RUNNING)
        .order_by(Run.started_at.desc()).limit(1)
    ).first()
    run, fp = (row[0], row[1]) if row is not None else (None, None)
    if run is None or run.started_at is None:
        return LabWindow(open=False, reason="no_run")
    if desktop.turn_run_id() != run.id:
        return LabWindow(open=False, reason="nas_measuring")
    if now - _as_utc(run.started_at) > timedelta(minutes=cfg.max_window_minutes):
        return LabWindow(open=False, reason="run_too_old")
    if not fp:
        return LabWindow(open=False, reason="profile_unknown")
    return LabWindow(open=True, window_id=run.id, fingerprint=fp,
                     sites=list(cfg.sites), loads_per_site=cfg.loads_per_site,
                     reason="run_in_progress")


def store_batch(session: Session, batch: LabBatch) -> LabStored:
    """Append the round's page loads, unchanged, against the run they measured."""
    known = session.execute(select(Run.id).where(Run.id == batch.window_id)).scalar_one_or_none()
    if known is None:
        raise BatchRefused(f"no run {batch.window_id}")
    now = datetime.now(timezone.utc)
    for seq, rec in enumerate(batch.records):
        session.add(LabSample(received_at=now, run_id=batch.window_id, device=batch.device,
                              seq=seq, record=rec))
    session.commit()
    log.info("Lab: stored %d load(s) for run %s from %s", len(batch.records), batch.window_id,
             batch.device or "an unnamed device")
    return LabStored(stored=len(batch.records), window_id=batch.window_id)


def _parse(ts: str) -> datetime | None:
    try:
        return _as_utc(datetime.fromisoformat(ts.replace("Z", "+00:00")))
    except ValueError:
        return None


def summary(session: Session, *, days: int = 7, now: datetime | None = None) -> LabSummary:
    """Median FCP and LCP per (profile, load condition) over the last ``days``.

    A sample counts only if its run completed (so the profile held for the whole run) and
    it was recorded between the run's start and finish, and only if the page painted while
    visible (``hidden_before_paint`` loads are dropped)."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id)
        .where(Run.status == RunStatus.COMPLETE, LabSample.received_at >= since)
    ).all()
    groups: dict[tuple[str, str | None], dict] = {}
    for sample, run, fp in rows:
        rec = sample.record
        at = _parse(rec.recorded_at)
        start, end = _as_utc(run.started_at), _as_utc(run.finished_at)
        if not fp or at is None or start is None or end is None:
            continue
        if not (start <= at <= end) or rec.hidden_before_paint:
            continue
        key = (fp, condition_of(run.background_load))
        g = groups.setdefault(key, {"runs": set(), "first": [], "largest": [], "loads": 0})
        g["runs"].add(run.id)
        g["loads"] += 1
        # The extension's record fields, as measured; not a crown choice.
        if rec.fcp_ms is not None:
            g["first"].append(rec.fcp_ms)
        if rec.lcp_ms is not None:
            g["largest"].append(rec.lcp_ms)
    out = [
        LabSummaryRow(
            fingerprint=fp, condition=cond, windows=len(g["runs"]), loads=g["loads"],
            fcp_ms_median=round(median(g["first"]), 1) if g["first"] else None,
            lcp_ms_median=round(median(g["largest"]), 1) if g["largest"] else None,
        )
        for (fp, cond), g in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""))
    ]
    return LabSummary(days=days, rows=out)


#: Back-to-back means the second window started within this long of the first one ending.
PAIR_GAP_MINUTES = 30


#: How each lab metric is read from one page load (the extension's record, raw).
_FROM_RECORD = {
    "largest_paint": lambda r: r.lcp_ms,
    "first_paint": lambda r: r.fcp_ms,
    "time_to_first_byte": lambda r: r.ttfb_ms,
    "layout_shift": lambda r: r.cls,
    "blocking_time": lambda r: r.long_tasks.blocking_ms if r.long_tasks else None,
    "long_task_time": lambda r: r.long_tasks.total_ms if r.long_tasks else None,
    "long_task_count": lambda r: r.long_tasks.count if r.long_tasks else None,
}


def window_readings(session: Session, fingerprints: set[str] | None, *, days: int = 7,
                    now: datetime | None = None) -> list[WindowReading]:
    """Each completed run's median for every lab metric, oldest first. Only loads that count
    (`summary`'s rules) go into a median. Read from raw every time, so nothing derived is
    stored that a later change could make stale."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id)
        .where(Run.status == RunStatus.COMPLETE, LabSample.received_at >= since)
    ).all()
    per_run: dict[int, tuple] = {}
    for sample, run, fp in rows:
        if not fp or (fingerprints is not None and fp not in fingerprints):
            continue
        rec = sample.record
        at = _parse(rec.recorded_at)
        start, end = _as_utc(run.started_at), _as_utc(run.finished_at)
        if at is None or start is None or end is None or not (start <= at <= end):
            continue
        if rec.hidden_before_paint:
            continue
        _run, _fp, values = per_run.setdefault(run.id, (run, fp, {m: [] for m in _FROM_RECORD}))
        for m, read in _FROM_RECORD.items():
            v = read(rec)
            if v is not None:
                values[m].append(float(v))
    out: list[WindowReading] = []
    for run, fp, values in per_run.values():
        medians = {m: round(median(v), 3) for m, v in values.items() if v}
        probe = [ms for _t, ms in run.background_load.probe_ms] if run.background_load else []
        if probe:
            medians["latency_under_load"] = round(median(probe), 2)
        out.append(WindowReading(window_id=run.id, fingerprint=fp,
                                 started_at=_as_utc(run.started_at).isoformat(), metrics=medians))
    return sorted(out, key=lambda w: w.started_at)


class RuleRefused(ValueError):
    """The rule names a metric the lab doesn't measure."""


def head_to_head(session: Session, a: str, b: str, *, days: int = 7,
                 rule: tuple[str, ...] = DEFAULT_RULE, now: datetime | None = None) -> HeadToHead:
    """Pair back-to-back windows of profiles a and b, and count who wins each metric.

    Two windows pair when they belong to different profiles and the second started within
    ``PAIR_GAP_MINUTES`` of the first; each window pairs once. A lower median wins; equal is
    a tie; a metric either side didn't measure is left out of that pair. The pair goes to
    the first metric in ``rule`` that someone won (default: largest paint, first paint,
    latency under load). Every metric is won and kept separately whatever the rule says."""
    unknown = [m for m in rule if m not in RULE_STEPS]
    if unknown or not rule:
        raise RuleRefused(f"unknown metric(s) in rule: {unknown}" if unknown else "empty rule")
    readings = window_readings(session, {a, b}, days=days, now=now)
    pairs: list[tuple[WindowReading, WindowReading]] = []
    i = 0
    while i < len(readings) - 1:
        x, y = readings[i], readings[i + 1]
        gap = datetime.fromisoformat(y.started_at) - datetime.fromisoformat(x.started_at)
        if x.fingerprint != y.fingerprint and gap <= timedelta(minutes=PAIR_GAP_MINUTES):
            pairs.append((x, y) if x.fingerprint == a else (y, x))
            i += 2
        else:
            i += 1
    tallies = {m: MetricTally(metric=m) for m in LAB_METRICS}
    gaps: dict[str, list[float]] = {m: [] for m in LAB_METRICS}
    results: list[PairResult] = []
    for wa, wb in pairs:
        winners: dict[str, str] = {}
        for m in LAB_METRICS:
            if m not in wa.metrics or m not in wb.metrics:
                continue
            va, vb = wa.metrics[m], wb.metrics[m]
            gaps[m].append(vb - va)
            t = tallies[m]
            if va < vb:
                t.a_wins += 1
                winners[m] = "a"
            elif vb < va:
                t.b_wins += 1
                winners[m] = "b"
            else:
                t.ties += 1
                winners[m] = "tie"
        decided, winners_call = None, "tie"
        for step in rule:
            if step == PAINT_INTERSECTION:
                call = _intersection_call(wa, wb)
            else:
                call = winners[step] if step in winners else None
            if call in ("a", "b"):
                decided = step
                winners_call = call
                break
        results.append(PairResult(
            a_window=wa.window_id, b_window=wb.window_id, a_metrics=wa.metrics, b_metrics=wb.metrics,
            metric_winners=winners, winner=winners_call if decided else "tie", decided_by=decided))
    for m, t in tallies.items():
        t.median_gap = round(median(gaps[m]), 3) if gaps[m] else None
    return HeadToHead(
        a=a, b=b, days=days, rule=list(rule), pairs=len(results),
        a_wins=sum(r.winner == "a" for r in results), b_wins=sum(r.winner == "b" for r in results),
        ties=sum(r.winner == "tie" for r in results),
        metrics=[tallies[m] for m in LAB_METRICS], results=results,
    )


_PAINTS = ("largest_paint", "first_paint")


def _gap_pct(value: float, best: float) -> float:
    return (value - best) / best * 100 if best > 0 else 0.0


def _intersection_call(wa: WindowReading, wb: WindowReading) -> str | None:
    """Who sits closer to the faster largest paint and the faster first paint of the two?
    ``None`` when either side is missing a paint."""
    if any(m not in wa.metrics or m not in wb.metrics for m in _PAINTS):
        return None
    best = {m: min(wa.metrics[m], wb.metrics[m]) for m in _PAINTS}
    da = sum(_gap_pct(wa.metrics[m], best[m]) ** 2 for m in _PAINTS) ** 0.5
    db = sum(_gap_pct(wb.metrics[m], best[m]) ** 2 for m in _PAINTS) ** 0.5
    return "a" if da < db else "b" if db < da else "tie"


def standings(session: Session, *, days: int = 7, now: datetime | None = None) -> Standings:
    """Every profile the lab measured, nearest first to the best-of-both point: the fastest
    profile's largest paint together with the fastest profile's first paint. Each profile's
    paints are the median of its windows' medians."""
    per_fp: dict[str, list[WindowReading]] = {}
    for w in window_readings(session, None, days=days, now=now):
        if all(m in w.metrics for m in _PAINTS):
            per_fp.setdefault(w.fingerprint, []).append(w)
    if not per_fp:
        return Standings(days=days)
    med = {fp: {m: median(w.metrics[m] for w in ws) for m in _PAINTS} for fp, ws in per_fp.items()}
    best = {m: min(v[m] for v in med.values()) for m in _PAINTS}
    rows = []
    for fp, v in med.items():
        gl, gf = _gap_pct(v["largest_paint"], best["largest_paint"]), _gap_pct(v["first_paint"], best["first_paint"])
        rows.append(Standing(
            fingerprint=fp, windows=len(per_fp[fp]),
            largest_paint_ms=round(v["largest_paint"], 1), first_paint_ms=round(v["first_paint"], 1),
            largest_paint_gap_pct=round(gl, 2), first_paint_gap_pct=round(gf, 2),
            distance_pct=round((gl ** 2 + gf ** 2) ** 0.5, 2)))
    rows.sort(key=lambda r: r.distance_pct)
    return Standings(days=days, best_largest_paint_ms=round(best["largest_paint"], 1),
                     best_first_paint_ms=round(best["first_paint"], 1), profiles=rows)
