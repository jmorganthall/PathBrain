"""The test desktop's connection: who checked in, whose turn it is, and what it is doing.

The lab extension asks for a window every 30 seconds (`lab.current_window`). Each ask is a
check-in, kept here, so PathBrain can say whether the desktop is there, in use, or ready.

**The desktop gets its own turn in a run.** A run's window used to be open for exactly as long
as the NAS's own iterations took, so a short run could finish before the desktop had loaded
its pages (those loads were dropped), and both machines loaded pages over the line at once.
Now, when the NAS's iterations are done and a ready desktop has checked in,
:func:`give_turn` holds the run open, with its profile still applied, until the desktop has
posted its round. No desktop, or one somebody is using, costs a run nothing.

In memory only: a restart forgets the desktop until its next check-in, seconds later. One
process owns this, like the coordinator lock. Nothing here touches the firewall.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone

from . import extension_package
from .domain.lab import LabCheckIn, LabConfig, LabRound, LabStatus, LabTurn
from .logging_config import get_logger

log = get_logger("desktop")

#: A desktop not heard from for this long is not there (it asks every 30 s).
PRESENT_S = 90.0
#: How long a turn waits for the desktop to start: two of its asks, plus slack.
START_S = 75.0
#: How long a started round may take before the run goes on without it.
ROUND_S = 300.0
#: Free to measure: nobody is using it, or its owner pressed Run now and is stepping away.
FREE = ("idle", "locked", "run_now")
#: More clock difference than this and loads can fall outside the run that made them.
CLOCK_SKEW_WARN_S = 5.0


_lock = threading.Lock()
_checkin: LabCheckIn | None = None
_turn: LabTurn | None = None
_round: LabRound | None = None


def reset() -> None:
    """Forget everything (tests)."""
    global _checkin, _turn, _round
    with _lock:
        _checkin = _turn = _round = None


def check_in(*, device: str | None, idle: str | None, measuring: int | None,
             version: str | None, clock: datetime | None, now: datetime | None = None) -> None:
    """Record one ask from the desktop. ``measuring`` names the run it is starting a round for."""
    global _checkin
    now = now or datetime.now(timezone.utc)
    if clock is not None and clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    skew = round((clock - now).total_seconds(), 1) if clock else None
    with _lock:
        _checkin = LabCheckIn(at=now, device=device, idle=idle, version=version, clock_skew_s=skew)
        if measuring is not None and _turn is not None and _turn.run_id == measuring:
            _turn.started = True


def turn_run_id() -> int | None:
    """The run whose turn it is for the desktop to measure, or None."""
    with _lock:
        return _turn.run_id if _turn is not None and not _turn.done else None


def round_stored(run_id: int, loads: int, expected: int, device: str | None) -> None:
    """The desktop posted its round for ``run_id``: its turn is over."""
    global _round
    with _lock:
        _round = LabRound(at=datetime.now(timezone.utc), window_id=run_id, loads=loads,
                          expected=expected, device=device)
        if _turn is not None and _turn.run_id == run_id:
            _turn.done = True


def abandon_turn() -> None:
    """The desktop gave up on its turn (its owner came back): the run need not wait for it."""
    with _lock:
        if _turn is not None:
            _turn.abandoned = True


def _present(now: datetime) -> bool:
    return _checkin is not None and (now - _checkin.at).total_seconds() <= PRESENT_S


def ready(now: datetime | None = None) -> bool:
    """Has a desktop nobody is using checked in recently?"""
    with _lock:
        return _present(now or datetime.now(timezone.utc)) and _checkin.idle in FREE


def give_turn(run_id: int, cfg: LabConfig, *, stopped: Callable[[], bool] = lambda: False,
              beat: Callable[[], None] = lambda: None, poll_s: float = 0.5) -> str:
    """Hold ``run_id`` open while the desktop measures its profile. Returns how it ended:
    ``off``, ``not_ready``, ``measured``, ``not_started``, ``timed_out``, ``abandoned`` or
    ``stopped``."""
    global _turn
    if not cfg.enabled:
        return "off"
    if not ready():
        return "not_ready"
    with _lock:
        _turn = LabTurn(run_id=run_id)
    began = time.monotonic()
    started_at: float | None = None
    outcome = "stopped"
    try:
        while not stopped():
            with _lock:
                started, done, abandoned = _turn.started, _turn.done, _turn.abandoned
            if done:
                outcome = "measured"
                break
            if abandoned:
                outcome = "abandoned"
                break
            t = time.monotonic()
            if started and started_at is None:
                started_at = t
            if started_at is None and t - began > START_S:
                outcome = "not_started"
                break
            if started_at is not None and t - started_at > ROUND_S:
                outcome = "timed_out"
                break
            beat()  # waiting on the desktop is progress, not a stall
            time.sleep(poll_s)
    finally:
        with _lock:
            _turn = None
    log.info("Run %s: desktop turn ended '%s' after %.0f s", run_id, outcome, time.monotonic() - began)
    return outcome


def status(cfg: LabConfig, *, token_set: bool, now: datetime | None = None) -> LabStatus:
    """What the desktop is doing right now, for the dashboard."""
    now = now or datetime.now(timezone.utc)
    with _lock:
        present = _present(now)
        if not token_set:
            state = "no_token"
        elif not cfg.enabled:
            state = "off"
        elif _turn is not None and _turn.started and not _turn.done:
            state = "measuring"  # a round makes no check-ins, so this comes before presence
        elif _checkin is None:
            state = "never_seen"
        elif not present:
            state = "gone"
        elif _checkin.idle not in FREE:
            state = "in_use"
        else:
            state = "ready"
        skewed = (_checkin is not None and _checkin.clock_skew_s is not None
                  and abs(_checkin.clock_skew_s) > CLOCK_SKEW_WARN_S)
        return LabStatus(state=state, enabled=cfg.enabled, check_in=_checkin,
                         last_round=_round, clock_skewed=skewed,
                         decides_crown=cfg.decides_crown, sites=list(cfg.sites),
                         extension_version=extension_package.version())
