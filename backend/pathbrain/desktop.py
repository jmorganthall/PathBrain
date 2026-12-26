"""The test PCs' connections: who checked in, whose turn it is, and what each is doing.

The lab extension asks for a window every 30 seconds (`lab.current_window`). Each ask is a
check-in, kept here, so PathBrain can say whether the desktop is there, in use, or ready.

**The desktop gets its own turn in a run.** A run's window used to be open for exactly as long
as the NAS's own iterations took, so a short run could finish before the desktop had loaded
its pages (those loads were dropped), and both machines loaded pages over the line at once.
Now, when the NAS's iterations are done and a ready desktop has checked in,
:func:`give_turn` holds the run open, with its profile still applied, until the desktop has
posted its round. No desktop, or one somebody is using, costs a run nothing.

**More than one PC can connect**, each known by the device name set in its extension. A run's
turn goes to exactly one of them (:func:`_pick`): two machines loading pages at once would
share the line, and one median over both would describe neither.

In memory only: a restart forgets the desktops until their next check-in, seconds later. One
process owns this, like the coordinator lock. Nothing here touches the firewall.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone

from . import extension_package
from .domain.devices import PcState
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
#: The latest check-in and the latest round of each PC, by device name (None: unnamed).
_checkins: dict[str | None, LabCheckIn] = {}
_rounds: dict[str | None, LabRound] = {}
_turn: LabTurn | None = None


def reset() -> None:
    """Forget everything (tests)."""
    global _turn
    with _lock:
        _turn = None
        _checkins.clear()
        _rounds.clear()


def check_in(*, device: str | None, idle: str | None, measuring: int | None,
             version: str | None, clock: datetime | None, can_force: bool = False, page: int = 0,
             pages: int = 0, now: datetime | None = None) -> None:
    """Record one ask from the desktop. ``measuring`` names the run it is measuring for;
    ``page`` of ``pages`` is how far a forced round has got."""
    now = now or datetime.now(timezone.utc)
    if clock is not None and clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    skew = round((clock - now).total_seconds(), 1) if clock else None
    with _lock:
        _checkins[device] = LabCheckIn(at=now, device=device, idle=idle, version=version,
                                       clock_skew_s=skew, can_force=can_force)
        if (measuring is not None and _turn is not None and _turn.run_id == measuring
                and _turn.device == device):
            _turn.started = True
            _turn.page, _turn.pages = page, pages


def turn_run_id() -> int | None:
    """The run whose turn it is for the desktop to measure, or None."""
    with _lock:
        return _turn.run_id if _turn is not None and not _turn.done else None


def turn() -> LabTurn | None:
    """The turn in progress, or None."""
    with _lock:
        return _turn.model_copy() if _turn is not None else None


def seen(device: str | None, now: datetime | None = None) -> LabCheckIn | None:
    """This PC's check-in, or None when it isn't connected right now."""
    with _lock:
        got = _checkins[device] if device in _checkins else None
        return got if got is not None and _present(got, now or datetime.now(timezone.utc)) else None


def round_stored(run_id: int, loads: int, expected: int, device: str | None) -> None:
    """The desktop posted its round for ``run_id``: its turn is over."""
    with _lock:
        _rounds[device] = LabRound(at=datetime.now(timezone.utc), window_id=run_id, loads=loads,
                                    expected=expected, device=device)
        if _turn is not None and _turn.run_id == run_id and _turn.device == device:
            _turn.done = True


def abandon_turn() -> None:
    """The desktop in Run now gave up on its turn (its owner came back): the run need not wait
    for it. Another PC's turn goes on."""
    with _lock:
        if _turn is not None and _checkins[_turn.device].idle == "run_now":
            _turn.abandoned = True


def _present(seen: LabCheckIn, now: datetime) -> bool:
    return (now - seen.at).total_seconds() <= PRESENT_S


def _pick(chosen: str | None, now: datetime) -> LabCheckIn | None:
    """The PC that gets the next turn, or None when none is free.

    One whose owner pressed Run now comes first. Otherwise only the ``chosen`` PC may measure,
    or, with none chosen, the one that measured last, so results keep coming from one machine."""
    free = [c for c in _checkins.values() if _present(c, now) and c.idle in FREE]
    asked = [c for c in free if c.idle == "run_now"]
    able = asked or [c for c in free if chosen is None or c.device == chosen]

    def last_round(c: LabCheckIn) -> float:
        return _rounds[c.device].at.timestamp() if c.device in _rounds else 0.0

    return min(able, key=lambda c: (-last_round(c), c.device or ""), default=None)


def next_up(chosen: str | None = None, now: datetime | None = None) -> LabCheckIn | None:
    """The PC that would measure if a run reached its turn now."""
    with _lock:
        return _pick(chosen, now or datetime.now(timezone.utc))


def ready(now: datetime | None = None, chosen: str | None = None) -> bool:
    """Has a desktop nobody is using checked in recently?"""
    return next_up(chosen, now) is not None


def give_turn(run_id: int, cfg: LabConfig, *, forced: LabCheckIn | None = None,
              stopped: Callable[[], bool] = lambda: False, beat: Callable[[], None] = lambda: None,
              poll_s: float = 0.5) -> str:
    """Hold ``run_id`` open while the desktop measures its profile. ``forced`` gives the turn to
    that PC even while someone is using it. Returns how it ended:
    ``off``, ``not_ready``, ``measured``, ``not_started``, ``timed_out``, ``abandoned`` or
    ``stopped``."""
    global _turn
    if not cfg.enabled:
        return "off"
    with _lock:
        picked = forced or _pick(cfg.device, datetime.now(timezone.utc))
        if picked is None:
            return "not_ready"
        _turn = LabTurn(run_id=run_id, device=picked.device, forced=forced is not None)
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


def _pc_state(seen: LabCheckIn, now: datetime) -> PcState:
    if _turn is not None and _turn.device == seen.device and _turn.started and not _turn.done:
        return "measuring"  # a round makes no check-ins, so this comes before presence
    if not _present(seen, now):
        return "gone"
    return "ready" if seen.idle in FREE else "in_use"


def _skewed(seen: LabCheckIn) -> bool:
    return seen.clock_skew_s is not None and abs(seen.clock_skew_s) > CLOCK_SKEW_WARN_S


def connected(now: datetime | None = None) -> list[tuple[LabCheckIn, PcState, LabRound | None, bool]]:
    """Every PC heard from since PathBrain started: its check-in, what it is doing, its latest
    round (None: none yet) and whether its clock is too far off."""
    now = now or datetime.now(timezone.utc)
    with _lock:
        return [(c, _pc_state(c, now), _rounds[d] if d in _rounds else None, _skewed(c))
                for d, c in _checkins.items()]


def status(cfg: LabConfig, *, token_set: bool, now: datetime | None = None) -> LabStatus:
    """What the desktop is doing right now, for the dashboard. With several connected, this is
    the one measuring, else the one that would measure next, else the last one heard from."""
    now = now or datetime.now(timezone.utc)
    with _lock:
        seen = (_checkins[_turn.device] if _turn is not None and _turn.started and not _turn.done
                else _pick(cfg.device, now)
                or max(_checkins.values(), key=lambda c: (c.device == cfg.device, c.at), default=None))
        if not token_set:
            state = "no_token"
        elif not cfg.enabled:
            state = "off"
        elif seen is None:
            state = "never_seen"
        else:
            state = _pc_state(seen, now)
        return LabStatus(state=state, enabled=cfg.enabled, check_in=seen,
                         last_round=max(_rounds.values(), key=lambda r: r.at, default=None),
                         clock_skewed=seen is not None and _skewed(seen),
                         decides_crown=cfg.decides_crown, sites=list(cfg.sites),
                         extension_version=extension_package.version())
