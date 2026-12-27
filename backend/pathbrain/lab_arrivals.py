"""The newest page loads from the test PC, as they arrive.

`lab_loads` shows how loads spread; this shows that they are coming in: each one with what it
measured and whether it counts, by the same rule every lab result uses (`lab.why_not_counted`).
Cheap enough to ask every few seconds: it reads only the newest rows.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import desktop, lab, lab_loads, profile_names, results_table
from .background_load import condition_of
from .config_store import get_config
from .domain.lab import LabArrival, LabArrivals, LabConfig
from .domain.results import RunningNow
from .models import LabSample, Run, RunStatus
from .settings_overrides import effective_fingerprint
from .settings_profile import is_sqm_off_profile


#: Why a trial device's loads aren't counted, in words.
ON_TRIAL = "its device is on trial"


def latest(session: Session, *, token_set: bool, limit: int = 45) -> LabArrivals:
    cfg = lab.lab_config(get_config(session))
    smooth = cfg.smoothness_metric
    rows = session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id)
        .order_by(LabSample.id.desc()).limit(limit)
    ).all()
    names = profile_names.names_for(session, {fp for _s, _r, fp in rows if fp}) if rows else {}
    out, unstamped = [], lab.sites_before_stamps(session)
    for sample, run, fp in rows:
        rec = sample.record
        waiting = run.status == RunStatus.RUNNING
        reason = None if waiting else ON_TRIAL if sample.trial else lab.why_not_counted(rec, run, fp)
        out.append(LabArrival(
            id=sample.id, at=lab._parse(rec.recorded_at) or lab.as_utc(sample.received_at),
            device=sample.device, run_id=run.id, site=lab._site_of(rec.host, sample.sites or unstamped),
            fingerprint=fp, profile=names[fp] if fp in names else fp,
            sqm_off=bool(fp) and is_sqm_off_profile(fp),
            first_paint=rec.fcp_ms, largest_paint=rec.lcp_ms,
            smoothness=lab._FROM_RECORD[smooth](rec) if smooth else None,
            state="waiting" if waiting else "left_out" if reason else "counted", reason=reason,
            forced=run.status == RunStatus.FORCED, any_time=sample.any_time,
            under_load=condition_of(run.background_load) is not None))
    now_testing, going = results_table.running(session), desktop.live()
    out = [*_live(cfg, rows[0][0].id if rows else 0, now_testing), *out][:limit]
    since = datetime.now(timezone.utc) - timedelta(days=1)
    return LabArrivals(
        status=desktop.status(cfg, token_set=token_set),
        testing=now_testing is not None, testing_profile=now_testing.name if now_testing else None,
        round_loads=going.expected if going is not None else len(cfg.sites) * cfg.loads_per_site,
        loads_today=session.scalar(select(func.count(LabSample.id)).where(LabSample.received_at >= since, LabSample.trial.is_(False))) or 0,
        smoothness_metric=smooth, smoothness_unit=results_table.lab_unit(smooth), arrivals=out)


def _live(cfg: LabConfig, last_id: int, testing: RunningNow | None) -> list[LabArrival]:
    """The loads of the round in progress, newest first. Each takes the id its row will get when
    the round is stored, so the page shows the same load once, not twice."""
    going = desktop.live()
    if going is None or testing is None or testing.run_id != going.run_id:
        return []
    fp, smooth = testing.fingerprint, cfg.smoothness_metric
    return [LabArrival(
        id=last_id + i, at=lab._parse(rec.recorded_at) or datetime.now(timezone.utc), device=going.device,
        run_id=going.run_id, site=lab._site_of(rec.host, cfg.sites), fingerprint=fp, profile=testing.name,
        sqm_off=bool(fp) and is_sqm_off_profile(fp), first_paint=rec.fcp_ms, largest_paint=rec.lcp_ms,
        smoothness=lab._FROM_RECORD[smooth](rec) if smooth else None, state="waiting", live=True, any_time=desktop.was_any_time(going.run_id))
        for i, rec in reversed(list(enumerate(going.records, 1)))]


__all__ = ["latest"]
