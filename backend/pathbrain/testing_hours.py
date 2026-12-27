"""The hours each test PC may measure in, and whether it must be idle, set on the Devices page.

One rule for every test PathBrain starts by itself: the nightly race's turns and
all-day testing (`allday`) both pick their PC through `desktop._pick`, which asks here. A PC nobody set
hours for measures whenever it is idle, as before. A test a person starts on a PC (Force test
now, Run now) is that person's say-so and ignores the hours.

A window that doesn't need the PC idle lets it measure behind somebody's own work. Those loads
are marked (``LabSample.any_time``) and judged apart (`lab.load_condition`): they are never
paired with idle ones and never pick the winner.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import desktop
from .domain.testing_hours import DAY, WEEK, TestingHours, TestingWindow
from .logging_config import get_logger
from .models import TestingHoursSetting
from .timezones import schedule_zone, validate_timezone

log = get_logger("testing_hours")


class HoursRefused(ValueError):
    """These hours can't be saved; the message says why."""


def open_window(hours: TestingHours, now: datetime, *, for_minutes: int = 0) -> TestingWindow | None:
    """The window open at ``now`` that stays open ``for_minutes`` more, or None."""
    local = now.astimezone(schedule_zone({"timezone": hours.timezone}))
    at = local.weekday() * DAY + local.hour * 60 + local.minute
    return next((w for w in hours.windows for start, length in w.spans()
                 if (at - start) % WEEK + for_minutes < length), None)


def next_open(hours: TestingHours, now: datetime) -> datetime | None:
    """When the next window opens. None: there are no windows."""
    local = now.astimezone(schedule_zone({"timezone": hours.timezone}))
    at = local.weekday() * DAY + local.hour * 60 + local.minute
    waits = [(start - at) % WEEK or WEEK for w in hours.windows for start, _length in w.spans()]
    return local.replace(second=0, microsecond=0) + timedelta(minutes=min(waits)) if waits else None


def current(session: Session) -> Mapping[str | None, TestingHours]:
    """Each PC's hours. A PC with none is absent."""
    latest = select(func.max(TestingHoursSetting.id)).group_by(TestingHoursSetting.device)
    return {r.device: r.hours for r in session.scalars(
        select(TestingHoursSetting).where(TestingHoursSetting.id.in_(latest))) if r.hours.windows}


def load(session: Session) -> None:
    """Hand the hours to `desktop`, which picks the PC for each turn."""
    desktop.set_hours(current(session))


def choose(session: Session, device: str | None, hours: TestingHours) -> None:
    """Set a PC's hours from now on. No windows means any time it is idle."""
    try:
        validate_timezone(hours.timezone)
    except ValueError as exc:
        raise HoursRefused(str(exc)) from exc
    spans = [(i, s) for i, w in enumerate(hours.windows) for s in w.spans()]
    for i, (start, length) in spans:
        if any(i != j and (other - start) % WEEK < length for j, (other, _n) in spans):
            raise HoursRefused("Two of these times overlap. Change one so each hour is in only one of them.")
    session.add(TestingHoursSetting(device=device, hours=hours))
    session.commit()
    load(session)
    log.info("%s: testing hours set, %d window(s)", device or "The unnamed PC", len(hours.windows))
