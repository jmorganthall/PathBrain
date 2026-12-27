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
share the line, and one median over both would describe neither. The best free PC gets it
(`pc_rank`), one on Wi-Fi only when no other is free (`pc_links`), only in the hours set for it
(`testing_hours`), and a PC that has measured half of a back-to-back pair keeps the next turn, since
two profiles measured on two machines can't be compared.

In memory only: a restart forgets the desktops until their next check-in, seconds later. One
process owns this, like the coordinator lock. Nothing here touches the firewall.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone

from . import extension_package
from .domain.devices import PcState
from .domain.lab import (PAIR_GAP_MINUTES, LabCheckIn, LabConfig, LabRecord, LabRound, LabStatus, LabTurn,
                         LiveRound, PcLink, SelfUpdate)
from .domain.testing_hours import TestingHours, TestingWindow
from .logging_config import get_logger

log = get_logger("desktop")

#: A desktop not heard from for this long is not there (it asks every 30 s).
PRESENT_S = 90.0
#: How long a turn waits for the desktop to start: two of its asks, plus slack.
START_S = 75.0
#: While a session is testing, the PC whose turn is next asks this often, so its round starts within a
#: second of the firewall being ready. This interval never runs during a round: the timer for the next
#: ask starts when the round has ended. What a PC says during one (from 0.8.2, before each page, with a
#: blank one open) comes at its own pace.
ASK_SOON_MS = 1000
#: The longest a PC in its lock test says nothing: it waits for the lock, then for the display to
#: turn off (`domain.lab.PageSettings`).
LOCK_TEST_S = 300.0
#: How long a started round may take before the run goes on without it.
ROUND_S = 300.0
#: How long a PC that says how far its round is may then say nothing. It speaks before every page,
#: and the slowest page allowed takes about 45 s. Extensions before 0.8.2 only have ``ROUND_S``.
SILENT_S = 75.0
#: Free to measure: nobody is using it, or its owner pressed Run now and is stepping away.
FREE = ("idle", "locked", "run_now")
#: More clock difference than this and loads can fall outside the run that made them.
CLOCK_SKEW_WARN_S = 5.0
#: A PC this close to the best score counts as good as the best, so two alike PCs don't trade places.
AS_GOOD = 0.9
#: After this long, half a pair can't be completed (`lab_pairs.record`).
HALF_PAIR_S = PAIR_GAP_MINUTES * 60.0


_lock = threading.Lock()
#: Set when the turn in progress has been answered, so its run ends at once.
_answered = threading.Event()
#: The latest check-in and the latest round of each PC, by device name (None: unnamed).
_checkins: dict[str | None, LabCheckIn] = {}
_rounds: dict[str | None, LabRound] = {}
_turn: LabTurn | None = None
#: Each PC's score (`pc_rank`); a PC that has not reported is absent.
_scores: dict[str | None, float] = {}
#: How each PC is connected (`pc_links`); one nobody has set is absent.
_links: dict[str | None, PcLink] = {}
#: When each PC may measure (`testing_hours`); one nobody has set is absent: any time it is idle.
_hours: dict[str | None, TestingHours] = {}
#: Runs measured in hours that allow a PC in use, so their loads are marked as they are stored.
_any_time: set[int] = set()
#: When each PC running Test while locked last said so (monotonic).
_lock_tests: dict[str | None, float] = {}
#: The round that still needs its other half from the same PC, or None.
_half: LabRound | None = None
_live: LiveRound | None = None
#: When a PC last began a round (monotonic), or None since the start.
_began: float | None = None


def reset() -> None:
    """Forget everything (tests)."""
    global _turn, _half, _live, _began
    with _lock:
        _turn = _half = _live = _began = None
        _checkins.clear()
        _rounds.clear()
        _scores.clear()
        _links.clear()
        _hours.clear()
        _any_time.clear()
        _lock_tests.clear()


def forget(device: str) -> None:
    """Drop a PC that was disconnected or renamed, unless it is measuring now."""
    with _lock:
        if (_turn is None or _turn.device != device) and device in _checkins:
            del _checkins[device]


def check_in(*, device: str | None, idle: str | None, measuring: int | None,
             version: str | None, clock: datetime | None, can_force: bool = False,
             locked_ok: bool | None = None, page: int = 0, pages: int = 0, updates: SelfUpdate | None = None,
             can_wait: bool = False, trial: bool = False, now: datetime | None = None) -> None:
    """Record one ask from the desktop. ``measuring`` names the run it is measuring for;
    ``page`` of ``pages`` is how far the round has got."""
    global _began
    now = now or datetime.now(timezone.utc)
    if clock is not None and clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    skew = round((clock - now).total_seconds(), 1) if clock else None
    with _lock:
        _checkins[device] = LabCheckIn(at=now, device=device, idle=idle, version=version,
                                       clock_skew_s=skew, can_force=can_force,
                                       locked_ok=locked_ok, can_wait=can_wait, updates=updates, trial=trial)
        if (measuring is not None and _turn is not None and _turn.run_id == measuring
                and _turn.device == device):
            if not _turn.started:
                _began = time.monotonic()
                _turn.version = version
            _turn.started = True
            _turn.page, _turn.pages = page, pages
            _turn.heard = time.monotonic()


def set_scores(scores: dict[str | None, float]) -> None:
    """The PCs' scores, whenever they change."""
    with _lock:
        _scores.clear()
        _scores.update(scores)


def set_links(links: Mapping[str | None, PcLink]) -> None:
    """How the PCs are connected, whenever that changes."""
    with _lock:
        _links.clear()
        _links.update(links)


def set_hours(hours: Mapping[str | None, TestingHours]) -> None:
    """When the PCs may measure, whenever that changes."""
    with _lock:
        _hours.clear()
        _hours.update(hours)


def measured_by(run_id: int, device: str | None) -> tuple[str | None, list[str] | None]:
    """The extension version that measured this run, and the site list it was given. None: not known,
    as after a restart."""
    with _lock:
        heard = _checkins[device].version if device in _checkins else None
        if _turn is not None and _turn.run_id == run_id and _turn.device == device:
            return _turn.version or heard, _turn.sites
        return heard, None


def was_any_time(run_id: int) -> bool:
    """Was this run measured in hours that let a PC test while someone uses it?"""
    return run_id in _any_time


def _window(c: LabCheckIn, now: datetime, for_minutes: int = 0) -> TestingWindow | None:
    """The PC's window open now. None: it has no hours set, or none of them are on."""
    from .testing_hours import open_window

    return open_window(_hours[c.device], now, for_minutes=for_minutes) if c.device in _hours else None


def _may_measure(c: LabCheckIn, now: datetime, for_minutes: int = 0) -> bool:
    """Is this PC free for a test PathBrain starts? Its owner's Run now always counts; otherwise
    it must be idle, in its hours if it has any, unless those hours allow a PC in use. A device on
    trial never is: it measures only when it is asked for by name (``forced``)."""
    if c.trial:
        return False
    if c.idle == "run_now":
        return True
    if c.device not in _hours:
        return c.idle in FREE
    window = _window(c, now, for_minutes)
    return window is not None and (c.idle in FREE or (not window.needs_idle and c.can_force))


def _link(device: str | None) -> PcLink | None:
    """How this PC is connected. None: nobody has set it."""
    return _links[device] if device in _links else None


def lock_testing(device: str | None, going_on: bool) -> None:
    """This PC is running Test while locked, or has finished. It makes no check-ins meanwhile."""
    with _lock:
        _lock_tests.pop(device, None)
        if going_on:
            _lock_tests[device] = time.monotonic()


def _in_lock_test(device: str | None) -> bool:
    return device in _lock_tests and time.monotonic() - _lock_tests[device] <= LOCK_TEST_S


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
    global _half, _live
    with _lock:
        done = LabRound(at=datetime.now(timezone.utc), window_id=run_id, loads=loads,
                        expected=expected, device=device, link=_link(device))
        _rounds[device] = done
        if _turn is not None and _turn.run_id == run_id and _turn.device == device:
            _turn.done = True
            _answered.set()
            _live = None  # it is stored now
            if not _turn.forced:
                owed = _owed(done.at)
                _half = None if owed is not None and _same(owed) and owed.device == device else done


def _same(half: LabRound) -> bool:
    """Is that PC still connected as it was for this round? If not, its pair can't be completed."""
    return _link(half.device) == half.link


def _owed(now: datetime) -> LabRound | None:
    """The round measured just now that still lacks the other half of its pair, or None."""
    return _half if _half is not None and (now - _half.at).total_seconds() <= HALF_PAIR_S else None


def load_arrived(run_id: int, device: str | None, records: list[LabRecord]) -> None:
    """One page load of the round in progress, to show at once. Anything else is ignored."""
    with _lock:
        if _live is not None and _live.run_id == run_id and _live.device == device:
            _live.records.extend(records[:_live.expected - len(_live.records)])
            if _turn is not None:
                _turn.heard = time.monotonic()


def round_began() -> float | None:
    """When a PC last began a round, on the monotonic clock. None: not since the start."""
    return _began


def live() -> LiveRound | None:
    """The round in progress and its loads so far, or None."""
    with _lock:
        return _live.model_copy(deep=True) if _live is not None else None


def abandon_turn() -> None:
    """The desktop in Run now gave up on its turn (its owner came back): the run need not wait
    for it. Another PC's turn goes on."""
    with _lock:
        if _turn is not None and _checkins[_turn.device].idle == "run_now":
            _turn.abandoned = True
            _answered.set()


def stop_any_time() -> None:
    """Someone at the PC closed the test tab during hours that allow testing beside them: give up
    on that turn."""
    with _lock:
        if _turn is not None and _turn.any_time:
            _turn.abandoned = True
            _answered.set()


def _present(seen: LabCheckIn, now: datetime) -> bool:
    return (now - seen.at).total_seconds() <= PRESENT_S


def _pick(chosen: str | None, now: datetime) -> LabCheckIn | None:
    """The PC that gets the next turn, or None when none is free.

    One whose owner pressed Run now comes first. Otherwise only the ``chosen`` PC may measure,
    or, with none chosen: the one that owes the second half of a pair, else the best score,
    with a PC on Wi-Fi only when nothing else is free.
    Among PCs about as good, or with no scores at all, the one that measured last goes on."""
    free = [c for c in _checkins.values()
            if _present(c, now) and _may_measure(c, now) and not _in_lock_test(c.device)]
    asked = [c for c in free if c.idle == "run_now"]
    able = asked or [c for c in free if chosen is None or c.device == chosen]

    def last_round(c: LabCheckIn) -> float:
        return _rounds[c.device].at.timestamp() if c.device in _rounds else 0.0

    owed = _owed(now)
    if owed is not None and _same(owed) and any(c.device == owed.device for c in able):
        able = [c for c in able if c.device == owed.device]
    able = [c for c in able if _link(c.device) != "wifi"] or able
    best = max((_scores[c.device] for c in able if c.device in _scores), default=None)
    if best is not None:
        able = [c for c in able if c.device in _scores and _scores[c.device] >= AS_GOOD * best]
    return min(able, key=lambda c: (-last_round(c), c.device or ""), default=None)


def next_up(chosen: str | None = None, now: datetime | None = None) -> LabCheckIn | None:
    """The PC that would measure if a run reached its turn now."""
    with _lock:
        return _pick(chosen, now or datetime.now(timezone.utc))


def is_next(device: str | None, chosen: str | None) -> bool:
    """Is the turn in progress this PC's, or, with none in progress, would the next one be?"""
    with _lock:
        got = _turn or _pick(chosen, datetime.now(timezone.utc))
        return got is not None and got.device == device


def next_in_hours(chosen: str | None, for_minutes: int, now: datetime | None = None) -> str | None:
    """The PC all-day testing would use now: the best free one whose hours, if it has any,
    stay on for ``for_minutes`` more. None: there is none."""
    now = now or datetime.now(timezone.utc)
    with _lock:
        able = [c.device for c in _checkins.values()
                if c.device is not None and chosen in (None, c.device)
                and c.idle != "run_now" and _present(c, now) and _may_measure(c, now, for_minutes)
                and not _in_lock_test(c.device)]
        able = [d for d in able if _link(d) != "wifi"] or able
        return max(able, key=lambda d: (_scores[d] if d in _scores else 0.0, d), default=None)


def taken_back(device: str) -> bool:
    """Did somebody start using this PC before the turn it was given had begun?"""
    now = datetime.now(timezone.utc)
    with _lock:
        if _turn is None or _turn.started or device not in _checkins:
            return False
        return not _may_measure(_checkins[device], now)


def ready(now: datetime | None = None, chosen: str | None = None) -> bool:
    """Has a desktop nobody is using checked in recently?"""
    return next_up(chosen, now) is not None


def give_turn(run_id: int, cfg: LabConfig, *, forced: LabCheckIn | None = None,
              ready_at: float = 0.0, stagger_ms: int | None = None, stopped: Callable[[], bool] = lambda: False, beat: Callable[[], None] = lambda: None,
              poll_s: float = 0.5) -> str:
    """Hold ``run_id`` open while the desktop measures its profile. ``forced`` gives the turn to
    that PC even while someone is using it. ``ready_at``, on the monotonic clock: the PC gets ready
    now and loads its first page then. Returns how it ended:
    ``off``, ``not_ready``, ``measured``, ``not_started``, ``timed_out``, ``abandoned`` or
    ``stopped``."""
    global _turn, _live
    if not cfg.enabled:
        return "off"
    with _lock:
        picked = forced or _pick(cfg.device, datetime.now(timezone.utc))
        if picked is None:
            return "not_ready"
        window = _window(picked, datetime.now(timezone.utc)) if forced is None and picked.idle != "run_now" else None
        any_time = window is not None and not window.needs_idle
        if any_time:
            _any_time.add(run_id)
        _answered.clear()
        _turn = LabTurn(run_id=run_id, device=picked.device, forced=forced is not None, any_time=any_time,
                        loads_per_site=cfg.loads_per_site, sites=list(cfg.sites), ready_at=ready_at, stagger_ms=stagger_ms)
        _live = LiveRound(run_id=run_id, device=picked.device, expected=len(cfg.sites) * cfg.loads_per_site)
    began = time.monotonic()
    started_at: float | None = None
    outcome = "stopped"
    try:
        while not stopped():
            with _lock:
                started, done, abandoned = _turn.started, _turn.done, _turn.abandoned
                silent_since = _turn.heard if _turn.pages else None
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
            if silent_since is not None and t - silent_since > SILENT_S:
                outcome = "timed_out"
                break
            beat()  # waiting on the desktop is progress, not a stall
            _answered.wait(poll_s)
    finally:
        with _lock:
            _turn = _live = None
    log.info("Run %s: desktop turn ended '%s' after %.0f s", run_id, outcome, time.monotonic() - began)
    return outcome


def _pc_state(seen: LabCheckIn, now: datetime) -> PcState:
    if _turn is not None and _turn.device == seen.device and _turn.started and not _turn.done:
        return "measuring"  # an older extension is silent during a round, so this comes before presence
    if _in_lock_test(seen.device):
        return "measuring"
    if not _present(seen, now):
        return "gone"
    if seen.trial or _may_measure(seen, now):
        return "ready"
    return "off_hours" if seen.device in _hours and _window(seen, now) is None else "in_use"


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
                or max((c for c in _checkins.values() if not c.trial), key=lambda c: (c.device == cfg.device, c.at), default=None))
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
