"""The head-to-head record: which two tests were run as a pair, on which PC, in what order and why.

A pair is a fact, written once, when its second test is stored (:func:`record`). Judging and ranking
read this table and never guess pairs from timestamps, so changing how pairs are made changes only
the tests still to come. No result is stored: who won is worked out from the two tests' page loads
on every read, by whatever rule is in force (`grade_rule`), so any measure covers every past pair.

Who writes: the race after each of its turns (`duel`, :func:`record_race`), all-day testing after
each pair (`allday`), the night after each pair and each light test (`night`), and the first look after
each step (`first_look`). Two tests that merely ran
near each other in different sessions are no pair.

First-look pairs are kept like any other, and never pick a winner (``JUDGED_WHY``).
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import lab
from .config_store import get_config
from .domain.lab import PAIR_GAP_MINUTES, PairWhy, SiteList, WindowReading
from .logging_config import get_logger
from .models import AppConfig, Duel, FirstLookTurn, LabPair, LabSample, Run, RunStatus
from .settings_overrides import effective_fingerprint

log = get_logger("lab_pairs")

#: The pairs that may pick a winner.
JUDGED_WHY: tuple[PairWhy, ...] = ("race", "all_day", "night")
#: The runs a pair is made of.
_TESTS = (*lab.JUDGED, RunStatus.FIRST_LOOK)
_GAP = timedelta(minutes=PAIR_GAP_MINUTES)


# ── Writing ─────────────────────────────────────────────────────────────────────────────


def record(session: Session, first_run_id: int, second_run_id: int, why: PairWhy) -> bool:
    """Write down that these two tests were run as a pair, in this order. Call it once both are
    finished and stored; again is harmless. Nothing is written unless both finished with page loads
    from the same PC, on two profiles, at most ``PAIR_GAP_MINUTES`` apart. Returns whether it is on
    record and comparable as measured (`lab.comparable`). The caller commits."""
    tests = {rid: (fp, lab.as_utc(at), device) for rid, fp, at, device in session.execute(
        select(Run.id, effective_fingerprint(), Run.started_at, LabSample.device)
        .join(LabSample, LabSample.run_id == Run.id)
        .where(Run.id.in_((first_run_id, second_run_id)), Run.status.in_(_TESTS), LabSample.trial.is_(False))
        .order_by(LabSample.id))}
    if len(tests) < 2:
        return False
    (a, a_at, device), (b, b_at, other) = tests[first_run_id], tests[second_run_id]
    if not a or not b or a == b or device != other or not timedelta(0) <= b_at - a_at <= _GAP:
        return False
    if session.scalar(select(LabPair.id).where(LabPair.first_run_id == first_run_id,
                                               LabPair.second_run_id == second_run_id)) is None:
        session.add(LabPair(at=b_at, first_run_id=first_run_id, second_run_id=second_run_id, device=device, why=why))
        session.flush()
    readings = {w.window_id: w for w in _readings(session, (first_run_id, second_run_id))}
    return len(readings) == 2 and lab.comparable(readings[first_run_id], readings[second_run_id]) is not None


def _readings(session: Session, run_ids: Collection[int]) -> list[WindowReading]:
    return lab.window_readings(session, None, run_ids=run_ids, statuses=_TESTS)


def record_race(session: Session, run_ids: Sequence[int]) -> int:
    """The newest test of a race session (``run_ids``, in the order they ran) makes a pair with the
    latest test of each other profile, unless its own profile ran since or that test already met this
    profile. So each test is used once per matchup, and three profiles in turn make three matchups."""
    recent = _readings(session, run_ids[-60:])  # far more than fit in half an hour
    if not recent or recent[-1].window_id != run_ids[-1]:
        return 0  # no page load of it counts
    new, made = recent[-1], 0
    fps = {w.window_id: w.fingerprint for w in recent}
    met = {(run, fps[other]) for x, y in session.execute(
        select(LabPair.first_run_id, LabPair.second_run_id).where(LabPair.why == "race", or_(
            LabPair.first_run_id.in_(fps), LabPair.second_run_id.in_(fps))))
        for run, other in ((x, y), (y, x)) if other in fps}
    seen: set[str] = set()
    for old in reversed(recent[:-1]):
        if old.fingerprint == new.fingerprint or new.started_at - old.started_at > _GAP:
            break
        if old.fingerprint in seen:
            continue
        seen.add(old.fingerprint)
        if (old.window_id, new.fingerprint) not in met and lab.comparable(old, new) is not None:
            made += record(session, old.window_id, new.window_id, "race")
    return made


# ── Reading ─────────────────────────────────────────────────────────────────────────────


def stored(session: Session, *, days: int = 0, why: Collection[PairWhy] = JUDGED_WHY,
           profiles: set[str] | None = None, now: datetime | None = None,
           ) -> list[tuple[WindowReading, WindowReading]]:
    """The pairs of the last ``days`` (0: all) that compare like with like, as (the test that ran
    first, the second), oldest first, each cut to the loads both have. ``profiles`` keeps the ones
    between those."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    asked = select(LabPair.first_run_id, LabPair.second_run_id).where(LabPair.why.in_(why))
    if days:
        asked = asked.where(LabPair.at >= since)
    rows = session.execute(asked.order_by(LabPair.at, LabPair.id)).all()
    if not rows:
        return []
    statuses = {s for w in why for s in ((RunStatus.FIRST_LOOK,) if w == "first_look" else lab.JUDGED)}
    # A day more than asked, so a pair at the edge has both its halves.
    tests = {w.window_id: w for w in lab.window_readings(
        session, profiles, days=days + 1 if days else 0, now=now, statuses=statuses)}
    both = ((tests[x], tests[y]) for x, y in rows if x in tests and y in tests)
    return [pair for x, y in both if (pair := lab.comparable(x, y)) is not None]


def matches(session: Session, *, days: int = 0, condition: str | None = lab.CROWN_CONDITION,
            why: Collection[PairWhy] = JUDGED_WHY, profiles: set[str] | None = None, now: datetime | None = None,
            ) -> Mapping[tuple[str, str], list[tuple[WindowReading, WindowReading]]]:
    """Every matchup's pairs under one load ``condition``: ``{(a, b): [(a's test, b's test), …]}``,
    oldest first, with a before b in the alphabet whichever of them ran first."""
    out: dict[tuple[str, str], list[tuple[WindowReading, WindowReading]]] = defaultdict(list)
    for x, y in stored(session, days=days, why=why, profiles=profiles, now=now):
        if x.condition == condition:
            a, b = (x, y) if x.fingerprint < y.fingerprint else (y, x)
            out[a.fingerprint, b.fingerprint].append((a, b))
    return dict(sorted(out.items()))


# ── From before the table ───────────────────────────────────────────────────────────────


def fill_from_past(session: Session) -> int:
    """Pairs from tests made before this table, from what each session put on record: a race's list
    of runs, the pair number in an all-day test's notes, a first look's steps. Asked at every start,
    and a session with any pair on record is left alone, so nothing is ever dealt again. Also keeps
    today's site list for the loads that carry none (`lab.sites_before_stamps`)."""
    if session.scalar(select(LabSample.id).where(LabSample.sites.is_(None)).limit(1)) is not None \
            and session.scalar(select(AppConfig).where(AppConfig.key == lab.SITES_BEFORE_STAMPS)) is None:
        sites = lab.lab_config(get_config(session)).sites
        session.add(AppConfig(key=lab.SITES_BEFORE_STAMPS, value=SiteList(sites=sites).model_dump(mode="json")))
        session.flush()
    measured = set(session.scalars(select(Run.id).where(
        Run.status.in_(_TESTS), select(LabSample.id).where(LabSample.run_id == Run.id, LabSample.trial.is_(False)).exists())))
    paired = {rid for row in session.execute(select(LabPair.first_run_id, LabPair.second_run_id)) for rid in row}
    made = 0
    if measured - paired:
        for run_ids in session.scalars(select(Duel.run_ids).where(Duel.run_ids.is_not(None)).order_by(Duel.id)):
            ran = [rid for rid in run_ids or [] if rid in measured]
            if len(ran) > 1 and paired.isdisjoint(ran):
                made += sum(record_race(session, ran[:i]) for i in range(2, len(ran) + 1))
        for why, groups in (("all_day", _all_day(session)), ("first_look", _first_looks(session))):
            for ran in groups:
                if paired.isdisjoint(ran):
                    made += sum(record(session, x, y, why) for x, y in zip(ran, ran[1:]))
    session.commit()
    if made:
        log.info("Head-to-head record: %d pair(s) filled in from past tests", made)
    return made


def _all_day(session: Session) -> list[list[int]]:
    pairs: dict[str, list[int]] = defaultdict(list)
    for rid, notes in session.execute(select(Run.id, Run.notes).where(
            Run.status == RunStatus.PC_ONLY, Run.notes.like("All-day pair %")).order_by(Run.id)):
        if found := re.match(r"All-day pair (\d+),", notes):
            pairs[found[1]].append(rid)
    return list(pairs.values())


def _first_looks(session: Session) -> list[list[int]]:
    passes: dict[int, list[int]] = defaultdict(list)
    for look, rid in session.execute(select(FirstLookTurn.pass_id, FirstLookTurn.run_id).where(
            FirstLookTurn.run_id.is_not(None)).order_by(FirstLookTurn.run_id)):
        passes[look].append(rid)
    return list(passes.values())


__all__ = ["JUDGED_WHY", "fill_from_past", "matches", "record", "record_race", "stored"]
