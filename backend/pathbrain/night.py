"""The night: head-to-heads among the profiles that look best on the PC.

A source of tests (`test_queue`) in the nightly race's hours, and instead of the race, when the PC's
pairs decide (`takes_over`). Who plays whom is `matchmaking`'s, the same as by day (`allday`).

**Only when the PC has compared too few profiles to pick from** (fewer than `matchmaking.FIELD`) does
the night begin with one light test of everything: one load per site, in shuffled order, so each is
compared with the one before and after it. These runs are ``RunStatus.FIRST_LOOK``: they order the
testing and never pick a winner. After that, untried profiles wait until a person asks for a first
look (`first_look`).

The night ends with its hours. A PC in use, a crash or a restart only interrupts it: what is left to
test is read from what was measured.
"""
from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from . import crown_follower, duel, first_look, lab, lab_pairs, matchmaking, profile_names, test_queue
from .config_store import get_config, save_config
from .database import session_scope
from .domain.allday import AlldayProfile
from .domain.night import NightConfig, NightView
from .domain.test_queue import Ask, Home, Outcome, Tests, Want
from .logging_config import get_logger
from .models import RunStatus
from .schedule import in_blackout_now, next_daily
from .settings_profile import SQM_OFF_FINGERPRINT, is_sqm_off_profile

log = get_logger("night")

NAME = "The night"
#: Firewall errors in a row that end the night.
ERRORS = 3

#: What was worked out for the night that starts at the first item: which profiles this firewall can
#: be put on, with the settings. Working it out reads the whole run history.
_able: tuple[datetime, Mapping[str, list[dict]]] | None = None
_light = True  # giving light tests, or not looked yet whether they are needed
_missed: Counter[str] = Counter()  # tests that failed, by profile
_tests: Counter[str] = Counter()  # light tests tonight, by profile
_untried: list[str] = []  # those still waiting for a light test: no pair on record that compares
_to_try = 0  # how many the light tests began with. 0: none were needed
_errors = 0
_playing: list[str] = []  # the group the last matchup came from


def reset() -> None:
    """Forget everything (tests, and each new night)."""
    global _able, _light, _to_try, _errors
    _able, _light, _to_try, _errors = None, True, 0, 0
    _missed.clear()
    _tests.clear()
    _untried.clear()
    _playing.clear()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── When ────────────────────────────────────────────────────────────────────────────────


def _config(session: Session) -> NightConfig:
    return NightConfig.model_validate(get_config(session)["night"])


def takes_over(session: Session) -> bool:
    """Does the night belong here, and not to the old race?"""
    return _could(session) and _config(session).light_first


def _could(session: Session) -> bool:
    """Only when a night is scheduled and the PC's pairs decide."""
    config = get_config(session)
    race = config["duel"]
    return (race["enabled"] and not race["continuous"] and lab.lab_config(config).enabled
            and duel._pc_decides(session, race))


def _hours(session: Session, now: datetime) -> tuple[datetime, datetime] | None:
    """Tonight's hours, also while they are on. None: no night is scheduled."""
    race = get_config(session)["duel"]
    start = next_daily(race["hour"], race["minute"], race) if _could(session) else None
    if start is None:
        return None
    start, lasts = start.astimezone(timezone.utc), timedelta(minutes=race["duration_minutes"])
    before = start - timedelta(days=1)
    return (before, before + lasts) if now < before + lasts else (start, start + lasts)


def _stopped(session: Session, now: datetime) -> bool:
    until = _config(session).stopped_until
    return until is not None and now < lab.as_utc(until)


def switch(session: Session, light_first: bool) -> None:
    """Test this way at night, or (False) leave the night to the old race, from its next start on."""
    save_config(session, {"night": {"light_first": light_first}})
    log.info("The night %s", "is the PC's" if light_first else "is the old race's")
    if not light_first:
        test_queue.halt(NAME, "The night was switched back to the old race.")


def stop(session: Session, why: str = "It was stopped.") -> None:
    """No more tests tonight. The one under way ends now and the settings go back."""
    now = _now()
    hours = _hours(session, now)
    if hours is None or now < hours[0]:
        return
    save_config(session, {"night": {"stopped_until": hours[1].isoformat()}})
    log.info("The night ends early: %s", why)
    test_queue.halt(NAME, why)


# ── Its tests ───────────────────────────────────────────────────────────────────────────


def due(session: Session, now: datetime) -> Ask | None:
    hours = _hours(session, now)
    if hours is None or not hours[0] <= now < hours[1] or _stopped(session, now) or not takes_over(session):
        return None
    if in_blackout_now(get_config(session)["duel"], now):
        return None
    if _able is not None and _able[0] != hours[0]:
        reset()
    return Ask(loads_per_site=1 if _light else None, times_switches=True)


def tests(home: Home, device: str | None) -> Tests:
    global _able, _light, _to_try, _errors
    with session_scope() as session:
        hours = _hours(session, _now())
        if hours is None:
            return
        if home.sqm_off:
            stop(session, "SQM is off on your firewall, so there was nothing to go back to.")
            return
        if _able is None:
            _able = (hours[0], _reachable(session, home))
        able = _able[1]
        if _light:
            placed = {p.fingerprint for p in matchmaking.standings(session)} & set(able)
            needed = _to_try > 0 or len(placed) < matchmaking.FIELD
            _untried[:] = [fp for fp in able if fp not in placed] if needed else []
            _to_try = len(able) if needed else 0
    if _light:
        untried = [fp for fp in _untried if _missed[fp] < first_look.TRIES and _tests[fp] < first_look.TRIES]
        if untried:
            yield from _light_tests(home, device, able, untried)
        else:
            _light = False
            test_queue.hurry()
        return  # the head-to-heads load each site more often, so they start as a turn of their own
    while True:
        with session_scope() as session:
            match, _playing[:] = matchmaking.next_match(
                session, lambda fp: fp in able and _missed[fp] < first_look.TRIES)
        if match is None:
            log.info("The night: nothing left to settle")
            test_queue.wait(test_queue.RETRY_MINUTES)
            return
        ended = yield from test_queue.there_and_back(
            *match, {fp: able[fp] for fp in match}, {fp: _name(fp) for fp in match}, why="night", label="Night",
            device=device, on_pair=_paired)
        if ended is not None and not _went_wrong(*ended):
            return


def _light_tests(home: Home, device: str | None, able: Mapping[str, list[dict]], untried: Sequence[str]) -> Tests:
    """One test each, every one compared with the one before it. The chain starts on the live
    settings, so that all chains hang together on one scale."""
    global _errors
    chain = [fp for fp in untried if fp != home.fingerprint] or [fp for fp in able if fp != home.fingerprint][:1]
    random.shuffle(chain)
    before: tuple[int, str] | None = None
    for fp in (home.fingerprint, *chain):
        got = yield Want(fingerprint=fp, settings=able[fp], label=f"First look · {_name(fp)}",
                         notes=f"The night's light test, on {device}", kept_as=RunStatus.FIRST_LOOK)
        if got.run_id is None:
            if not _went_wrong(fp, got):
                return
            continue
        if fp != home.fingerprint:  # that one needs no switch, so it says nothing about the firewall
            _errors = 0
        _tests[fp] += 1
        if before is not None:
            with session_scope() as session:
                paired = lab_pairs.record(session, before[0], got.run_id, "first_look")
            if paired:
                _untried[:] = [other for other in _untried if other not in (before[1], fp)]
        before = got.run_id, fp


def _paired(fp: str) -> None:
    """A head-to-head pair is on record: it may have settled who wins."""
    global _errors
    _errors = 0
    crown_follower.notify_run_complete(fp)


def _went_wrong(fp: str, got: Outcome) -> bool:
    """Count a test that didn't work out against its profile. True: go on with another one."""
    _missed[fp] += first_look.TRIES if got.refused else 1
    return got.refused


def failed(why: str) -> None:
    """A night doesn't end on one bad switch, but it does on several in a row."""
    global _errors
    _errors += 1
    if _errors < ERRORS:
        test_queue.wait(test_queue.RETRY_MINUTES)
        return
    with session_scope() as session:
        stop(session, f"The firewall failed {ERRORS} times in a row. {why}")


def _reachable(session: Session, home: Home) -> Mapping[str, list[dict]]:
    """Every stored profile this firewall can be put on, and SQM off, with the settings to write."""
    field = first_look._field(session)
    out: dict[str, list[dict]] = {}
    for fp in dict.fromkeys([home.fingerprint, *field, SQM_OFF_FINGERPRINT]):
        if fp != SQM_OFF_FINGERPRINT and is_sqm_off_profile(fp):
            continue
        settings, wont = first_look._settings_to_reach(fp, home, field[fp]["settings"] if fp in field else None)
        if wont is None:
            out[fp] = settings
    log.info("The night: %d profiles this firewall can be put on", len(out))
    return out


def _name(fp: str) -> str:
    with session_scope() as session:
        return profile_names.names_for(session, [fp])[fp]


# ── What the page shows ─────────────────────────────────────────────────────────────────


def view(session: Session) -> NightView:
    now = _now()
    hours = _hours(session, now)
    if hours is None:
        return NightView(state="off", says="No night is scheduled.")
    if not _config(session).light_first and test_queue.serving() != NAME:
        busy = "Running now." if duel.active() else "Starts by itself."
        return NightView(state="race", says=busy, light_first=False, starts_at=hours[0], ends_at=hours[1])
    left = len(_untried) if _able is not None and _able[0] == hours[0] else 0
    tested = _to_try - left if _able is not None and _able[0] == hours[0] else 0
    playing = [AlldayProfile(fingerprint=fp, name=name) for fp, name in profile_names.names_for(
        session, _playing).items()]

    def say(state, says: str) -> NightView:
        return NightView(state=state, says=says, light_first=_config(session).light_first, starts_at=hours[0], ends_at=hours[1], tested=tested, untried=left,
                         playing=playing)

    if now < hours[0]:
        return say("booked", "Starts by itself.")
    mine = test_queue.serving() == NAME
    if mine and test_queue.putting_back():
        return say("restoring", "Putting your settings back.")
    if test_queue.owes():
        return say("restoring", "Your settings are not back yet: the firewall didn't take them. Trying again every 2 minutes.")
    if _stopped(session, now):
        return say("stopped", "Stopped for tonight.")
    if mine:
        return say("testing", "Giving each untried profile one light test." if _light and _untried
                   else "Head-to-heads between the profiles that look best on your PC.")
    _device, why = test_queue.waiting_for(session, now)
    return say("waiting", why or "The next test starts within a few minutes.")


__all__ = ["due", "failed", "stop", "switch", "takes_over", "tests", "view"]
