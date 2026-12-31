"""SQM off against the profiles in front: a match a person starts, which ends by itself.

SQM off is the yardstick for whether shaping helps at all, and nothing else races it: all-day testing
leaves it out, and the night takes the closest to number one first, so its turn never came.

Each of the `OPPONENTS` profiles in front meets SQM off once, as an ordinary head-to-head
(`test_queue.there_and_back`): two pairs, one page at a time, kept in `lab_pairs` as ``sqm_off``. They
count like any other pair. Switching, and putting the person's settings back whatever happens, are the
queue's (`test_queue`).

How far it is follows from the stored pairs, so a restart carries on where it was. An error on the
firewall ends the match: turning SQM off is nothing to keep trying.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from statistics import median
from typing import get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import first_look, lab, lab_pairs, matchmaking, profile_names, test_queue
from .config_store import get_config
from .database import session_scope
from .domain.off_match import OffGap, OffMatch, OffMatchView
from .domain.test_queue import Ask, Home, Tests
from .logging_config import get_logger
from .models import AppConfig, LabPair, Run
from .settings_overrides import effective_fingerprint
from .settings_profile import SQM_OFF_FINGERPRINT, is_sqm_off_profile

log = get_logger("off_match")

NAME = "The SQM off match"
KEY = "off_match"
#: How many of the profiles in front SQM off meets. Two pairs each.
OPPONENTS = 20


class CannotStart(ValueError):
    """It can't be started; the message says why."""


def _load(session: Session) -> OffMatch | None:
    row = session.scalar(select(AppConfig).where(AppConfig.key == KEY))
    return None if row is None else OffMatch.model_validate(row.value)


def _save(session: Session, match: OffMatch) -> None:
    row = session.scalar(select(AppConfig).where(AppConfig.key == KEY))
    if row is None:
        session.add(AppConfig(key=KEY, value=match.model_dump(mode="json")))
    else:
        row.value = match.model_dump(mode="json")
    session.commit()


def _open(session: Session) -> OffMatch | None:
    match = _load(session)
    return match if match is not None and match.finished_at is None else None


def start(session: Session) -> None:
    if _open(session) is not None:
        raise CannotStart("It is already running.")
    if not lab.lab_config(get_config(session)).enabled:
        raise CannotStart("Testing on PCs is off.")
    _save(session, OffMatch(started_at=datetime.now(timezone.utc)))
    test_queue.hurry()
    log.info("SQM off match started: up to %d opponents", OPPONENTS)


def stop(session: Session) -> None:
    """No more tests. The one under way ends now and the settings go back."""
    if _open(session) is not None:
        _finish(session, "You stopped it.")
        test_queue.halt(NAME, "The SQM off match was stopped.")


def _finish(session: Session, note: str = "") -> None:
    match = _open(session)
    if match is not None:
        match.finished_at, match.note = datetime.now(timezone.utc), note
        _save(session, match)
        log.info("SQM off match ended. %s", note)


def _raced(session: Session, match: OffMatch) -> Counter[str]:
    """Per opponent, the pairs this match put on record."""
    rows = session.execute(select(LabPair.first_run_id, LabPair.second_run_id).where(
        LabPair.why == "sqm_off", LabPair.at >= match.started_at)).all()
    ids = {rid for row in rows for rid in row}
    return Counter(fp for fp in session.scalars(select(effective_fingerprint()).where(Run.id.in_(ids)))
                   if fp in match.opponents)


# ── Its tests ───────────────────────────────────────────────────────────────────────────


def due(session: Session, now: datetime) -> Ask | None:
    return Ask() if _open(session) is not None else None


def failed(why: str) -> None:
    with session_scope() as session:
        _finish(session, why)


def _next(home: Home) -> tuple[str, bool] | None:
    """The next opponent, and whether only the second of its two pairs is due. None: all have raced."""
    with session_scope() as session:
        match = _open(session)
        if match is None:
            return None
        if home.sqm_off:
            _finish(session, "SQM is off on your firewall, so there was nothing to go back to.")
            return None
        if not match.opponents:
            reach = (p.fingerprint for p in matchmaking.standings(session) if not is_sqm_off_profile(p.fingerprint)
                     and first_look._settings_to_reach(p.fingerprint, home)[1] is None)
            match.opponents = [fp for fp, _ in zip(reach, range(OPPONENTS))]
            _save(session, match)
        raced = _raced(session, match)
        left = [fp for fp in match.opponents if raced[fp] < 2 and fp not in match.skipped]
        if not left:
            _finish(session, "" if match.opponents else "Your PC hasn't compared any profile SQM off could race.")
            return None
        return left[0], raced[left[0]] == 1


def _skip(fp: str, why: str) -> None:
    with session_scope() as session:
        match = _open(session)
        if match is not None:
            match.skipped.append(fp)
            _save(session, match)
    log.warning("SQM off match: %s is skipped. %s", fp, why)


def tests(home: Home, device: str | None) -> Tests:
    """One opponent after another. A race cut short is finished another time."""
    off = SQM_OFF_FINGERPRINT
    while (due_now := _next(home)) is not None:
        fp, only_back = due_now
        settings, wont = first_look._settings_to_reach(fp, home)
        if wont is not None:
            _skip(fp, wont)
            continue
        with session_scope() as session:
            names = profile_names.names_for(session, [off, fp])
        ended = yield from test_queue.there_and_back(
            off, fp, {off: home.baseline, fp: settings}, names, why="sqm_off", label="SQM off match",
            device=device, only_back=only_back)
        if ended is None:
            continue
        who, got = ended
        if not got.refused:
            return  # the PC went away or somebody uses it: the queue comes back for the rest
        if who == off:
            failed("The firewall did not turn SQM off.")
            return
        _skip(fp, got.why)


# ── What it found ───────────────────────────────────────────────────────────────────────


def view(session: Session) -> OffMatchView:
    match = _load(session)
    if match is None:
        return OffMatchView(state="none", pairs_planned=2 * OPPONENTS)
    if match.finished_at is not None:
        state, says = "done", match.note
    elif test_queue.serving() == NAME:
        state, says = "testing", "Testing now."
    else:
        _device, why = test_queue.waiting_for(session, datetime.now(timezone.utc))
        state, says = "waiting", why or "The next test starts within a few minutes."
    found = [(x, y) if x.fingerprint == SQM_OFF_FINGERPRINT else (y, x)
             for x, y in lab_pairs.stored(session, why=("sqm_off",))]
    gaps = []
    for m in get_args(OffGap.model_fields["measure"].annotation):
        # `_gap` says how much faster SQM off was in one comparison, at the typical site.
        faster = [gap[0] for off, other in found if (gap := first_look._gap(off, other, m)) is not None]
        if faster:
            gaps.append(OffGap(measure=m, slower_ms=-median(faster), faster_in=sum(v > 0 for v in faster)))
    return OffMatchView(state=state, says=says, pairs=sum(min(n, 2) for n in _raced(session, match).values()),
                        pairs_planned=2 * (len(match.opponents) or OPPONENTS), compared=len(found), gaps=gaps)


__all__ = ["NAME", "CannotStart", "due", "failed", "start", "stop", "tests", "view"]
