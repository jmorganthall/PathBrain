"""**Run now**: a head-to-head session started from the test desktop's extension.

It submits an ordinary duel session through the job queue, marked ``trigger="pc"``, so who
races whom, every firewall write and the restore at the end are the ring's own. This module
adds only when such a session begins and ends:

- A session already running is joined, never replaced, and Stop never ends it.
- It ends before the nightly session is due: the scheduler does not start one duel while
  another runs, so an afternoon press must not cost the night.
- It ends when the desktop stops asking (`watch`, every scheduler tick). A closed browser must
  not leave profiles switching for hours with nobody measuring.

Nothing here touches the firewall.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from . import desktop, duel, job_queue
from .database import session_scope
from .domain.lab import LabRunNow
from .logging_config import get_logger
from .models import Duel
from .schedule import next_daily

log = get_logger("run_now")

TRIGGER = "pc"
#: The longest a press runs if nobody stops it.
MAX_MINUTES = 240
#: Below this a session could barely finish one pair.
MIN_MINUTES = 20
#: Kept clear before the nightly session, for the leg in flight and the restore.
NIGHT_MARGIN_MINUTES = 10
#: Longer than the longest round (`desktop.ROUND_S`), which makes no asks while it loads pages.
SILENT_S = desktop.ROUND_S + 60

_lock = threading.Lock()
_ticket_id: int | None = None
_last_ask: datetime | None = None
_end_by: datetime | None = None


def reset() -> None:
    """Forget everything (tests)."""
    global _ticket_id, _last_ask, _end_by
    with _lock:
        _ticket_id = _last_ask = _end_by = None


def _active_trigger() -> str | None:
    """What started the running duel, or None when none is running."""
    if not duel.active():
        return None
    with session_scope() as session:
        return session.scalar(select(Duel.trigger).where(Duel.id == duel._state["id"])) or "manual"


def _queued() -> bool:
    return _ticket_id is not None and any(t["ticket_id"] == _ticket_id for t in job_queue.pending())


def minutes_to_nightly(config: dict, now: datetime) -> int | None:
    """Minutes until the nightly session starts, or None when none is scheduled."""
    d = config["duel"]
    if not d["enabled"] or d["continuous"]:
        return None
    night = next_daily(int(d["hour"]), int(d["minute"]), d)
    return None if night is None else int((night - now).total_seconds() // 60)


def _minutes_available(config: dict, now: datetime) -> int:
    left = minutes_to_nightly(config, now)
    return MAX_MINUTES if left is None else min(MAX_MINUTES, left - NIGHT_MARGIN_MINUTES)


def asked(now: datetime | None = None) -> None:
    """The desktop is still in Run now."""
    global _last_ask
    with _lock:
        _last_ask = now or datetime.now(timezone.utc)


def start(config: dict, *, now: datetime | None = None) -> LabRunNow:
    global _ticket_id, _end_by
    now = now or datetime.now(timezone.utc)
    if not config["lab"]["enabled"]:
        return LabRunNow(state="refused", message="Turn on Measure on the PC on PathBrain's dashboard first.")
    trigger = _active_trigger()
    if trigger is not None and not duel.cancel_requested():
        asked(now)
        if trigger == TRIGGER:
            return LabRunNow(state="running", message="Already running.")
        return LabRunNow(state="joined", message="Joined the head-to-head session already running.")
    if _queued():
        asked(now)
        return LabRunNow(state="queued", message="Already waiting for its turn.")
    minutes = _minutes_available(config, now)
    if minutes < MIN_MINUTES:
        return LabRunNow(state="refused", message="Tonight's session starts soon. Leave the PC idle with "
                                                  "Lab mode on, and it measures then.")
    asked(now)
    sub = job_queue.submit("duel", "Head to head, started from the PC",
                           spec={"duration_minutes": minutes, "trigger": TRIGGER})
    with _lock:
        _ticket_id = sub.ticket.id if sub.ticket else None
        _end_by = now + timedelta(minutes=minutes)
    log.info("Run now: %s, up to %d min", "started" if sub.started else "queued", minutes)
    if sub.started:
        return LabRunNow(state="running", message="Started.", **sub.placement())
    return LabRunNow(state="queued", message=f"Waiting for {sub.blocked_by or 'other work'} to finish.",
                     **sub.placement())


def stop(reason: str = "Stopped from the PC") -> LabRunNow:
    """End what Run now started. A session it only joined goes on without the desktop."""
    global _ticket_id, _last_ask, _end_by
    with _lock:
        ticket, _ticket_id, _last_ask, _end_by = _ticket_id, None, None, None
    desktop.abandon_turn()
    if ticket is not None:
        job_queue.cancel(ticket)
    if _active_trigger() == TRIGGER:
        duel.cancel()
        log.info("Run now: %s", reason)
        return LabRunNow(state="ended", message="PathBrain puts your settings back after the iteration "
                                                "in flight.")
    return LabRunNow(state="ended",
                     message="The session it joined goes on without this PC." if duel.active() else "")


def phase() -> str:
    """For the desktop: is there still a session for it to measure?"""
    if duel.active() and not duel.cancel_requested():
        return "running"
    return "queued" if _queued() else "ended"


def watch(now: datetime | None = None) -> bool:
    """End a Run now session whose desktop went silent or whose time is up. True if it did."""
    now = now or datetime.now(timezone.utc)
    ours = _active_trigger() == TRIGGER
    if not (ours or _queued()) or duel.cancel_requested():
        return False
    if _last_ask is None:  # a session resumed after a restart: give the desktop time to ask
        asked(now)
        return False
    if (now - _last_ask).total_seconds() > SILENT_S:
        stop("the desktop stopped asking")
        return True
    if _end_by is not None and now >= _end_by:
        stop("its time is up")
        return True
    return False
