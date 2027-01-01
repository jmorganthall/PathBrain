"""Trial nights: is the NAS's Edge (`edge_container`) good enough to test on?

A person books a night. In the nightly race's hours, instead of the race, the PC and the NAS
measure the same profile one after the other, never at once:

1. **One profile against itself**, `SAME_PAIRS` times: how far apart two tests of the same
   settings land is each machine's own noise.
2. **Profiles far apart on the PC**, `MATCH_PAIRS` times each: the one in front against the last, the
   second against the one before it, and so on. Does the NAS name the same winner? Two profiles that are
   nearly alike can't tell, because then either answer is luck.

Both machines work through the same pairs, so what the network did that night hits both alike.
In a pair each machine's two halves are equally far apart: PC, NAS, switch, PC, NAS.

**It judges the NAS, never a profile.** Its runs are ``RunStatus.NAS_TRIAL``, which nothing that
picks a winner reads (`lab.JUDGED`), and the NAS's own loads are marked ``LabSample.trial``, which
every reading of a profile leaves out.

It is a source of tests (`test_queue`). The switching, the record of what is owed to the firewall, and
putting the settings back are the queue's.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import chain, islice
from statistics import median
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import desktop, first_look, lab, matchmaking, pc_keys, profile_names, test_queue
from .config_store import get_config
from .database import session_scope
from .domain.allday import AlldayProfile
from .domain.lab import LabCheckIn, LeftOut, WindowReading
from .domain.nas_trial import NasTrialView, TrialGap, TrialMatch, TrialSide
from .domain.test_queue import Ask, Home, Outcome, Tests, Want
from .logging_config import get_logger
from .models import LabSample, NasTrialNight, NasTrialPair, Run, RunStatus
from .settings_overrides import effective_fingerprint
from .settings_profile import is_sqm_off_profile

log = get_logger("nas_trial")

NAME = "The NAS trial"

#: Pairs of one profile against itself before the matchups begin.
SAME_PAIRS = 20
#: Matchups: this many profiles from the front of the PC's scale, against as many from the back.
MATCHUPS = 5
#: Pairs of a matchup before the next one begins. Eight could settle one only if every
#: pair agreed; this leaves room for a few that don't.
MATCH_PAIRS = 20
#: Pairs older than this no longer count, and no longer show.
DAYS = 30
#: A matchup that broke off this often in one night is left alone for the rest of it.
TRIES = 3
#: What a pair says that was given up for something else, or stopped. The matchup isn't to blame.
GAVE_WAY = "Something else came first."

#: ``(a, b, the one the PC found better)``; a profile against itself has no winner.
Wanted = tuple[str, str, str | None]


class CannotBook(ValueError):
    """It can't be booked; the message says why."""


# ── Booking ─────────────────────────────────────────────────────────────────────────────


def _open(session: Session) -> NasTrialNight | None:
    return session.scalars(select(NasTrialNight).where(NasTrialNight.finished_at.is_(None))
                           .order_by(NasTrialNight.id.desc()).limit(1)).first()


def _nas(session: Session) -> LabCheckIn | None:
    """The device on trial, when it is there."""
    return next((seen for name in sorted(pc_keys.trials(session)) if (seen := desktop.seen(name)) is not None), None)


def _refusal(session: Session) -> str | None:
    if not lab.lab_config(get_config(session)).enabled:
        return "Testing on PCs is off."
    if _nas(session) is None:
        return "The NAS's Edge isn't connected."
    if first_look._window(session) is None:
        return "No nightly race is scheduled, so there are no hours to run it in."
    look = first_look._open(session)
    if look is not None and look.starts_at is not None:
        return "The first look has the night. Cancel that first."
    return None


def book(session: Session) -> None:
    if _open(session) is not None:
        raise CannotBook("A trial night is already booked.")
    refusal, night = _refusal(session), first_look._window(session)
    if refusal is not None or night is None:
        raise CannotBook(refusal or "There are no hours to run it in.")
    session.add(NasTrialNight(starts_at=night[0], ends_at=night[1]))
    session.commit()
    log.info("NAS trial booked for %s", night[0].isoformat())


def stop(session: Session) -> None:
    """Cancel the booking, or end the night: the test under way ends now and the settings go back."""
    night = _open(session)
    if night is not None:
        _finish(night, "You stopped it.")
        session.commit()
        test_queue.halt(NAME, "The NAS trial was stopped.")


def _finish(night: NasTrialNight, note: str | None = None) -> None:
    night.finished_at, night.note = first_look._now(), note or night.note
    log.info("NAS trial night %s ended%s", night.id, f": {note}" if note else "")


def _on(night: NasTrialNight | None, now: datetime, early: timedelta = timedelta(0)) -> bool:
    return (night is not None and lab.as_utc(night.starts_at) <= now + early and now < lab.as_utc(night.ends_at))


def has_tonight() -> bool:
    """Does a trial have tonight's race hours? Asked when the race is due. Not when the NAS is
    away: then the race goes on as usual, unless the trial had begun before PathBrain restarted."""
    with session_scope() as session:
        night = _open(session)
        if night is None or not _on(night, first_look._now(), timedelta(minutes=5)):
            return False
        begun = select(NasTrialPair.id).where(NasTrialPair.night_id == night.id).exists()
        return _nas(session) is not None or bool(session.scalar(select(begun)))


# ── What to measure next ────────────────────────────────────────────────────────────────


def _pairs(session: Session) -> list[NasTrialPair]:
    since = first_look._now() - timedelta(days=DAYS)
    return list(session.scalars(select(NasTrialPair).where(NasTrialPair.started_at >= since).order_by(NasTrialPair.id)))


def _whole(p: NasTrialPair) -> bool:
    return None not in (p.pc_a, p.nas_a, p.pc_b, p.nas_b)


def _far_apart(session: Session, home: Home) -> list[tuple[str, str]]:
    """Matchups of (the faster, the slower) by the PC's own scale, the widest first."""
    order = [p.fingerprint for p in matchmaking.standings(session) if not is_sqm_off_profile(p.fingerprint)]
    half = len(order) // 2

    def reachable(fps: list[str]) -> list[str]:
        able = (fp for fp in fps if first_look._settings_to_reach(fp, home)[1] is None)
        return list(islice(able, MATCHUPS))

    return list(zip(reachable(order[:half]), reachable(order[::-1][:half])))


def _next(session: Session, night_id: int, home: Home) -> tuple[Wanted, bool]:
    """The next pair, and whether b goes first: the sides take turns, so two pairs of one matchup
    in a row need three switches, not four. There is always one: with no matchup left to try, a
    profile against itself."""
    pairs = _pairs(session)
    done = Counter((p.a, p.b) for p in pairs if _whole(p))
    broken = Counter((p.a, p.b) for p in pairs if p.night_id == night_id and p.note not in (None, GAVE_WAY))
    same = (home.fingerprint, home.fingerprint, None)
    if sum(n for (a, b), n in done.items() if a == b) < SAME_PAIRS:
        return same, False
    wanted: list[Wanted] = []
    for faster, slower in _far_apart(session, home):
        a, b = sorted((faster, slower))
        if broken[(a, b)] < TRIES:
            wanted.append((a, b, faster))
    if not wanted:
        return same, False
    # One matchup is finished before the next begins; when all are, they go round again.
    pick = min(wanted, key=lambda w: done[w[:2]] // MATCH_PAIRS)
    return pick, done[pick[:2]] % 2 == 1


# ── The night ───────────────────────────────────────────────────────────────────────────


def due(session: Session, now: datetime) -> Ask | None:
    night = _open(session)
    if night is None or now < lab.as_utc(night.starts_at):
        return None
    if not _on(night, now):
        _finish(night)
        return None
    return Ask() if _nas(session) is not None else None


def failed(why: str) -> None:
    """Like the race, a night doesn't end on one bad switch."""
    with session_scope() as session:
        night = _open(session)
        if night is not None:
            night.note = why
    test_queue.wait(test_queue.RETRY_MINUTES)


def _mark(pair_id: int, **fields) -> None:
    with session_scope() as session:
        pair = session.get_one(NasTrialPair, pair_id)
        for name, value in fields.items():
            setattr(pair, name, value)


def _begin(night_id: int, a: str, b: str, winner: str | None) -> int:
    with session_scope() as session:
        pair = NasTrialPair(night_id=night_id, a=a, b=b, pc_winner=winner)
        session.add(pair)
        session.flush()
        return pair.id


def tests(home: Home, device: str | None) -> Tests:
    """Pair after pair until the night is over. In each, the PC and then the NAS measure one half,
    then both the other. The queue may give way inside a pair, which takes about 7 minutes: that
    pair is lost, and nobody waits for it."""
    with session_scope() as session:
        night = _open(session)
        nas = _nas(session)
        if night is None or nas is None:
            return
        night_id, nas_name = night.id, nas.device
        for left in session.scalars(select(NasTrialPair).where(NasTrialPair.night_id == night_id, NasTrialPair.note.is_(None))):
            if not _whole(left):
                left.note = "PathBrain restarted during it."
        if home.sqm_off:
            _finish(night, "SQM is off on your firewall, so there was nothing to go back to.")
            return
    while True:
        with session_scope() as session:
            (a, b, winner), b_first = _next(session, night_id, home)
        pair_id: int | None = None  # on record from its first test on
        try:
            for half, fp in (("b", b), ("a", a)) if b_first else (("a", a), ("b", b)):
                settings, wont = first_look._settings_to_reach(fp, home)
                for side in ("pc", "nas"):
                    got = Outcome(why=wont) if wont else (yield Want(
                        fingerprint=fp, settings=settings, label=f"NAS trial · {first_look._name(fp)}",
                        notes=f"NAS trial night {night_id}, on {nas_name if side == 'nas' else device}",
                        kept_as=RunStatus.NAS_TRIAL, device=nas_name if side == "nas" else None, forced=side == "nas"))
                    if pair_id is None:
                        pair_id = _begin(night_id, a, b, winner)
                    if got.run_id is None:
                        _mark(pair_id, note=got.why)
                        return
                    _mark(pair_id, **{f"{side}_{half}": got.run_id})
        except GeneratorExit:  # the queue stopped asking part-way
            if pair_id is not None:
                _mark(pair_id, note=GAVE_WAY)
            raise


# ── What it found ───────────────────────────────────────────────────────────────────────


Side = Literal["nas", "pc"]


def _halves(p: NasTrialPair, side: Side) -> tuple[int | None, int | None]:
    return (p.nas_a, p.nas_b) if side == "nas" else (p.pc_a, p.pc_b)


def _read(pairs: list[NasTrialPair], side: Side, readings: dict[int, WindowReading]) -> list[tuple[WindowReading, WindowReading]]:
    """This device's halves of these pairs, as (a's, b's), cut to the loads both have. A pair with a
    half that left nothing usable is out."""
    out = []
    for p in pairs:
        a, b = _halves(p, side)
        if a in readings and b in readings:
            both = lab.comparable(readings[a], readings[b])
            if both is not None:
                out.append(both)
    return out


def _noise(pairs: list[tuple[WindowReading, WindowReading]], metric: str) -> float | None:
    """How far apart two tests of the same settings typically land at the typical site, in ms."""
    gaps = [abs(g[0]) for x, y in pairs if (g := first_look._gap(x, y, metric)) is not None]
    return round(median(gaps), 1) if gaps else None


def _side(session: Session, side: Side, pairs: list[NasTrialPair], same: list[tuple[WindowReading, WindowReading]]) -> TrialSide:
    runs = [r for p in pairs for r in _halves(p, side) if r is not None]
    why = Counter(lab.why_not_counted(sample.record, run, fp) for sample, run, fp in session.execute(
        select(LabSample, Run, effective_fingerprint()).join(Run, LabSample.run_id == Run.id).where(Run.id.in_(runs))))
    return TrialSide(device=side, loads=sum(why.values()), usable=why[None],
                     left_out=[LeftOut(reason=r, loads=n) for r, n in why.most_common() if r is not None],
                     same_pairs=len(same), first_paint_ms=_noise(same, "first_paint"),
                     largest_paint_ms=_noise(same, "largest_paint"))


def _match(session: Session, a: str, b: str, winner: str, by_side: dict[Side, list[tuple[WindowReading, WindowReading]]],
           names: dict[str, str]) -> TrialMatch:
    judged = {side: lab._judge(pairs, a, b, days=DAYS, condition=lab.CROWN_CONDITION, rule=lab._rule(session),
                               smoothness=lab._smoothness(session, None)) for side, pairs in by_side.items()}
    loser = b if winner == a else a

    def says(side: Side) -> Literal["same", "opposite", "unclear"]:
        won = judged[side].winner
        return "unclear" if won is None else "same" if (a if won == "a" else b) == winner else "opposite"

    def gap(side: Side, metric: str) -> TrialGap:
        m = next(m for m in judged[side].metrics if m.metric == metric)
        return TrialGap(ms=None if m.gap is None else round(m.gap if winner == a else -m.gap, 1),
                        wins=m.a_wins if winner == a else m.b_wins)

    fewest = judged["nas"].enough_pairs
    return TrialMatch(
        winner=AlldayProfile(fingerprint=winner, name=names[winner]), loser=AlldayProfile(fingerprint=loser, name=names[loser]),
        pairs=len(by_side["nas"]), enough=len(by_side["nas"]) >= fewest, nas_says=says("nas"), pc_says=says("pc"),
        nas_first_paint=gap("nas", "first_paint"), nas_largest_paint=gap("nas", "largest_paint"),
        pc_first_paint=gap("pc", "first_paint"), pc_largest_paint=gap("pc", "largest_paint"))


def _results(session: Session, pairs: list[NasTrialPair]) -> tuple[list[TrialSide], list[TrialMatch]]:
    whole = [p for p in pairs if _whole(p)]
    if not whole:
        return [], []
    sides: tuple[Side, Side] = ("nas", "pc")
    readings = {side: {r.window_id: r for r in lab.window_readings(
        session, None, days=DAYS, statuses=(RunStatus.NAS_TRIAL,), trial=side == "nas")
        if r.condition == lab.CROWN_CONDITION} for side in sides}
    same = [p for p in whole if p.a == p.b]
    versus: dict[tuple[str, str], list[NasTrialPair]] = defaultdict(list)
    for p in whole:
        if p.pc_winner is not None:
            versus[(p.a, p.b)].append(p)
    names = profile_names.names_for(session, sorted(set(chain.from_iterable(versus))))
    return ([_side(session, side, pairs, _read(same, side, readings[side])) for side in sides],
            [_match(session, a, b, ps[-1].pc_winner or a, {side: _read(ps, side, readings[side]) for side in sides}, names)
             for (a, b), ps in versus.items()])


def view(session: Session) -> NasTrialView:
    night = session.scalars(select(NasTrialNight).order_by(NasTrialNight.id.desc()).limit(1)).first()
    pairs, now = _pairs(session), first_look._now()
    sides, matches = _results(session, pairs)
    cannot, hours = _refusal(session), first_look._window(session)

    def say(state: Literal["none", "booked", "testing", "waiting", "done"], says: str) -> NasTrialView:
        return NasTrialView(
            state=state, says=says, cannot=cannot, night_from=hours[0] if hours and not cannot else None,
            night_to=hours[1] if hours and not cannot else None, sides=sides, matches=matches, same_target=SAME_PAIRS,
            unfinished=sum(p.note is not None for p in pairs))

    if night is None:
        return say("none", "")
    if night.finished_at is not None or now >= lab.as_utc(night.ends_at):
        return say("done", night.note or "")
    if now < lab.as_utc(night.starts_at):
        return say("booked", "Booked for tonight, instead of the race.")
    if test_queue.serving() == NAME:
        return say("testing", "Testing now, the PC and the NAS in turn.")
    if _nas(session) is None:
        return say("waiting", "Waiting for the NAS's Edge to come back.")
    _device, why = test_queue.waiting_for(session, now)
    return say("waiting", why or "The next test starts within a few minutes.")


__all__ = ["NAME", "CannotBook", "book", "due", "failed", "has_tonight", "stop", "tests", "view"]
