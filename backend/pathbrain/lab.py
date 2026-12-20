"""The desktop lab: real page loads measured on a powerful machine outside the NAS.

The NAS's headless Chromium is a weak instrument: a busy NAS moved scores about 30 times
more than the profiles did. The lab moves the measuring to a wired desktop. The field
recorder extension, in lab mode, asks PathBrain every minute whether a profile is live for
testing (:func:`current_window`). PathBrain answers with the run in progress, because a run
is exactly the stretch of time where one profile is applied and checked: the runner reads
the firewall's fingerprint at the start and fails the run if it moved by the end. The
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

from .background_load import condition_of
from .domain.lab import (
    HEAD_TO_HEAD_ORDER,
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
    """The run in progress, if the lab is on and a run is measuring a known profile."""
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


def window_readings(session: Session, fingerprints: set[str], *, days: int = 7,
                    now: datetime | None = None) -> list[WindowReading]:
    """Each completed run's medians for the given profiles, oldest first. Only loads that
    count (`summary`'s rules) go into a median."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id)
        .where(Run.status == RunStatus.COMPLETE, LabSample.received_at >= since)
    ).all()
    per_run: dict[int, dict] = {}
    for sample, run, fp in rows:
        if fp not in fingerprints:
            continue
        rec = sample.record
        at = _parse(rec.recorded_at)
        start, end = _as_utc(run.started_at), _as_utc(run.finished_at)
        if at is None or start is None or end is None or not (start <= at <= end):
            continue
        if rec.hidden_before_paint:
            continue
        g = per_run.setdefault(run.id, {"run": run, "fp": fp, "largest": [], "first": []})
        if rec.lcp_ms is not None:
            g["largest"].append(rec.lcp_ms)
        if rec.fcp_ms is not None:
            g["first"].append(rec.fcp_ms)
    out: list[WindowReading] = []
    for g in per_run.values():
        run = g["run"]
        probe = [ms for _t, ms in run.background_load.probe_ms] if run.background_load else []
        out.append(WindowReading(
            window_id=run.id, fingerprint=g["fp"], started_at=_as_utc(run.started_at).isoformat(),
            largest_paint_ms=round(median(g["largest"]), 1) if g["largest"] else None,
            first_paint_ms=round(median(g["first"]), 1) if g["first"] else None,
            latency_under_load_ms=round(median(probe), 2) if probe else None,
        ))
    return sorted(out, key=lambda w: w.started_at)


def _value(w: WindowReading, metric: str) -> float | None:
    return getattr(w, f"{metric}_ms")


def head_to_head(session: Session, a: str, b: str, *, days: int = 7,
                 now: datetime | None = None) -> HeadToHead:
    """Pair back-to-back windows of profiles a and b, and count who wins each metric.

    Two windows pair when they belong to different profiles and the second started within
    ``PAIR_GAP_MINUTES`` of the first; each window pairs once. A lower median wins; equal is
    a tie; a metric either side didn't measure is left out of that pair. The pair goes to
    whoever won largest paint, else first paint, else latency under load."""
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
    tallies = {m: MetricTally(metric=m) for m in HEAD_TO_HEAD_ORDER}
    gaps: dict[str, list[float]] = {m: [] for m in HEAD_TO_HEAD_ORDER}
    results: list[PairResult] = []
    for wa, wb in pairs:
        winners: dict[str, str] = {}
        for m in HEAD_TO_HEAD_ORDER:
            va, vb = _value(wa, m), _value(wb, m)
            if va is None or vb is None:
                continue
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
        decided = next((m for m in HEAD_TO_HEAD_ORDER if m in winners and winners[m] != "tie"), None)
        results.append(PairResult(a_window=wa.window_id, b_window=wb.window_id,
                                  winner=winners[decided] if decided else "tie", decided_by=decided))
    for m, t in tallies.items():
        t.median_gap_ms = round(median(gaps[m]), 1) if gaps[m] else None
    return HeadToHead(
        a=a, b=b, days=days, pairs=len(results),
        a_wins=sum(r.winner == "a" for r in results), b_wins=sum(r.winner == "b" for r in results),
        ties=sum(r.winner == "tie" for r in results),
        metrics=[tallies[m] for m in HEAD_TO_HEAD_ORDER], results=results,
    )
