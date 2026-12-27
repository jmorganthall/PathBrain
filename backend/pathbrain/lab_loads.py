"""Every page load behind the desktop lab's results, per site and profile.

The lab's judge (`lab.head_to_head`) works from medians, which say nothing about how much a
profile varies and can hide an odd load. This shows what the medians came from: each load as
stored, its spread, the outliers marked, and the loads that were left out with the reason.
It judges nothing. An outlier is marked and still counted, because a load that is merely slow
is a real result. Read from raw every time, so it covers all past testing.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection
from datetime import datetime, timedelta, timezone
from statistics import median, quantiles
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import lab, profile_names
from .domain.lab import LabLoad, LabLoads, LeftOut, ProfileLoads, RawLoad, RawLoads, SiteSpread
from .models import LabSample, Run, RunStatus
from .settings_overrides import effective_fingerprint

#: Fewer loads than this have no middle half worth naming, so nothing is called an outlier.
MIN_FOR_SPREAD = 8
#: An outlier lies more than this many middle-half widths beyond the middle half (Tukey's rule).
OUTLIER_WIDTHS = 1.5

_UNITS: dict[str, Literal["score", "count"]] = {"layout_shift": "score", "long_task_count": "count"}


#: Each load with its run and the profile that was live (None: never read).
StoredLoads = list[tuple[LabSample, Run, str | None]]


class MetricRefused(ValueError):
    """The metric asked for is not one the lab reads from a page load."""


def _spread(site: str, fingerprint: str, name: str, loads: list[LabLoad], unmeasured: int,
            left_out: Counter[str]) -> SiteSpread:
    row = SiteSpread(site=site, fingerprint=fingerprint, name=name, unmeasured=unmeasured,
                     loads=sorted(loads, key=lambda x: x.at),
                     left_out=[LeftOut(reason=r, loads=n) for r, n in sorted(left_out.items())])
    values = [x.value for x in loads]
    if not values:
        return row
    row.median, row.fastest, row.slowest = median(values), min(values), max(values)
    if len(values) >= MIN_FOR_SPREAD:
        low, _mid, high = quantiles(values, n=4, method="inclusive")
        reach = OUTLIER_WIDTHS * (high - low)
        for load in row.loads:
            load.outlier = not (low - reach <= load.value <= high + reach)
        row.quarter, row.three_quarters = low, high
        row.outliers = sum(x.outlier for x in row.loads)
    return row


def _by_profile(stored: Counter[str], left_out: dict[tuple[str, str], Counter[str]],
                names: dict[str, str]) -> list[ProfileLoads]:
    """How many of each profile's loads didn't count, and why, over all sites."""
    why: dict[str, Counter[str]] = defaultdict(Counter)
    for (_site, fp), reasons in left_out.items():
        why[fp] += reasons
    rows = [ProfileLoads(fingerprint=fp, name=names[fp] if fp in names else fp, loads=n,
                         left_out=[LeftOut(reason=r, loads=k) for r, k in why[fp].most_common()])
            for fp, n in stored.items()]
    return sorted(rows, key=lambda p: -sum(x.loads for x in p.left_out) / p.loads)


def stored(session: Session, *, days: int, now: datetime | None = None) -> StoredLoads:
    """The last ``days`` of loads as stored, for reading more than one metric from them."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    return [(sample, run, fp) for sample, run, fp in session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id)
        .where(LabSample.received_at >= since, LabSample.trial.is_(False))
        .order_by(LabSample.id)
    )]


def raw(session: Session, *, after: int, limit: int, run_id: int | None = None) -> RawLoads:
    """Stored loads as sent, with nothing left out or worked out, for questions no page answers."""
    ask = select(LabSample).where(LabSample.id > after).order_by(LabSample.id).limit(limit + 1)
    if run_id is not None:
        ask = ask.where(LabSample.run_id == run_id)
    found = session.scalars(ask).all()
    return RawLoads(
        loads=[RawLoad(id=s.id, run_id=s.run_id, seq=s.seq, device=s.device, link=s.link, trial=s.trial,
                       extension_version=s.extension_version, browser=s.browser, record=s.record)
               for s in found[:limit]],
        more_after=found[limit - 1].id if len(found) > limit else None)


def every_load(session: Session, metric: str, *, days: int = 7, condition: str | None = None,
               fingerprints: Collection[str] | None = None, now: datetime | None = None,
               rows: StoredLoads | None = None) -> LabLoads:
    """Every load of the last ``days`` under one load ``condition`` (None: an ordinary link).
    ``rows`` are those days' loads when the caller has them (`stored`)."""
    readers = lab._FROM_RECORD
    if metric not in readers:
        raise MetricRefused(f"the lab reads no {metric!r} from a page load; it reads {', '.join(readers)}")
    unstamped = lab.sites_before_stamps(session)
    rows = stored(session, days=days, now=now) if rows is None else rows
    loads: dict[tuple[str, str], list[LabLoad]] = defaultdict(list)
    unmeasured: Counter[tuple[str, str]] = Counter()
    seen: Counter[str] = Counter()
    left_out: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for sample, run, fp in lab.once(rows):
        if not fp or (fingerprints and fp not in fingerprints) or lab.load_condition(run, sample) != condition:
            continue
        rec = sample.record
        key = (lab._site_of(rec.host, sample.sites or unstamped), fp)
        seen[fp] += 1
        reason = lab.why_not_counted(rec, run, fp)
        value = readers[metric](rec)
        if reason:
            left_out[key][reason] += 1
        elif value is None:
            unmeasured[key] += 1
        else:
            loads[key].append(LabLoad(run_id=run.id, at=rec.recorded_at, value=float(value),
                                      device=sample.device, link=sample.link, any_time=sample.any_time,
                                      forced=run.status == RunStatus.FORCED))
    keys = sorted({*loads, *unmeasured, *left_out})
    names = profile_names.names_for(session, {fp for _site, fp in keys}) if keys else {}
    return LabLoads(
        days=days, metric=metric, unit=_UNITS[metric] if metric in _UNITS else "ms", metrics=list(readers),
        condition=condition, profiles=_by_profile(seen, left_out, names),
        rows=[_spread(site, fp, names[fp] if fp in names else fp, loads[(site, fp)],
                      unmeasured[(site, fp)], left_out[(site, fp)]) for site, fp in keys])


__all__ = ["MIN_FOR_SPREAD", "OUTLIER_WIDTHS", "MetricRefused", "every_load", "raw", "stored"]
