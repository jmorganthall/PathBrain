"""Trial nights: is the NAS's Edge (`edge_container`) good enough to test on?

A person books a night. In the nightly race's hours, instead of the race, the PC and the NAS
measure the same profile one after the other, never at once:

1. **One profile against itself**, `SAME_PAIRS` times: how far apart two tests of the same
   settings land is each machine's own noise.
2. **Matchups the PC has already settled**, `MATCH_PAIRS` times each, clearest first: does the NAS
   name the same winner?

Both machines work through the same pairs, so what the network did that night hits both alike.
In a pair each machine's two halves are equally far apart: PC, NAS, switch, PC, NAS.

**It judges the NAS, never a profile.** Its runs are ``RunStatus.NAS_TRIAL``, which nothing that
picks a winner reads (`lab.JUDGED`), and the NAS's own loads are marked ``LabSample.trial``, which
every reading of a profile leaves out.

The switching, the record of what is owed to the firewall, and putting the settings back are
all-day testing's (`allday`), as they are for the first look.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import chain
from statistics import median
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import allday, coordinator, desktop, first_look, lab, pc_keys, profile_names
from .config_store import get_config
from .database import session_scope
from .domain.allday import AlldayProfile
from .domain.lab import HeadToHead, LabCheckIn, LabConfig, LeftOut, WindowReading
from .domain.nas_trial import NasTrialView, TrialGap, TrialMatch, TrialSide
from .logging_config import get_logger
from .models import LabSample, NasTrialNight, NasTrialPair, Run, RunStatus
from .providers import get_provider
from .session_runtime import describe_failure
from .settings_overrides import effective_fingerprint
from .settings_profile import SQM_OFF_FINGERPRINT, fingerprint, is_sqm_off_profile, normalize

log = get_logger("nas_trial")

#: Pairs of one profile against itself before the matchups begin.
SAME_PAIRS = 20
#: Pairs of a settled matchup before the next one begins. Eight could settle one only if every
#: pair agreed; this leaves room for a few that don't.
MATCH_PAIRS = 20
#: Pairs older than this no longer count, and no longer show.
DAYS = 30
#: A matchup that broke off this often in one night is left alone for the rest of it.
TRIES = 3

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
        allday.halt("The NAS trial was stopped.", look=True)


def _finish(night: NasTrialNight, note: str | None = None) -> None:
    night.finished_at, night.note = allday._now(), note or night.note
    log.info("NAS trial night %s ended%s", night.id, f": {note}" if note else "")


def _on(night: NasTrialNight | None, now: datetime, early: timedelta = timedelta(0)) -> bool:
    return (night is not None and lab.as_utc(night.starts_at) <= now + early and now < lab.as_utc(night.ends_at))


def has_tonight() -> bool:
    """Does a trial have tonight's race hours? Asked when the race is due. Not when the NAS is
    away: then the race goes on as usual, unless the trial had begun before PathBrain restarted."""
    with session_scope() as session:
        night = _open(session)
        if night is None or not _on(night, allday._now(), timedelta(minutes=5)):
            return False
        begun = select(NasTrialPair.id).where(NasTrialPair.night_id == night.id).exists()
        return _nas(session) is not None or bool(session.scalar(select(begun)))


# ── What to measure next ────────────────────────────────────────────────────────────────


def _pairs(session: Session) -> list[NasTrialPair]:
    since = allday._now() - timedelta(days=DAYS)
    return list(session.scalars(select(NasTrialPair).where(NasTrialPair.started_at >= since).order_by(NasTrialPair.id)))


def _whole(p: NasTrialPair) -> bool:
    return None not in (p.pc_a, p.nas_a, p.pc_b, p.nas_b)


def _settled(session: Session) -> list[HeadToHead]:
    """The matchups the PC has settled, clearest first."""
    return sorted((h for h in lab.crown_matchups(session).matchups if h.winner is not None),
                  key=lambda h: -abs(h.paint_distance_pct or 0.0))


def _next(session: Session, night_id: int, live, home: str, baseline: list[dict]) -> tuple[Wanted, bool]:
    """The next pair, and whether b goes first: the sides take turns, so two pairs of one matchup
    in a row need three switches, not four. There is always one: with no matchup left to try, a
    profile against itself."""
    pairs = _pairs(session)
    done = Counter((p.a, p.b) for p in pairs if _whole(p))
    broken = Counter((p.a, p.b) for p in pairs if p.night_id == night_id and p.note is not None)
    same = (home, home, None)
    if sum(n for (a, b), n in done.items() if a == b) < SAME_PAIRS:
        return same, False
    wanted: list[Wanted] = []
    for h in _settled(session):
        if broken[(h.a, h.b)] < TRIES and all(
                first_look._settings_to_reach(fp, live, home, baseline)[1] is None for fp in (h.a, h.b)):
            wanted.append((h.a, h.b, h.a if h.winner == "a" else h.b))
    if not wanted:
        return same, False
    # One matchup is finished before the next begins; when all are, they go round again.
    pick = min(wanted, key=lambda w: done[w[:2]] // MATCH_PAIRS)
    return pick, done[pick[:2]] % 2 == 1


# ── The night ───────────────────────────────────────────────────────────────────────────


def step(*, hold: bool = False) -> bool:
    """Scheduler tick: carry on with tonight's trial, if the PC and the NAS are free. True when it did."""
    if hold or not allday._may_start():
        return False
    now = allday._now()
    with session_scope() as session:
        night = _open(session)
        if night is None or now < lab.as_utc(night.starts_at):
            return False
        if not _on(night, now):
            _finish(night)
            return False
        device, _why = allday._waiting_for(session, now)
        if device is None or _nas(session) is None:
            return False
        night_id = night.id
        cfg = lab.lab_config(get_config(session)).model_copy(update={"device": device})
    allday._launch(_drive, night_id, device, cfg, look=True)
    return True


def _drive(night_id: int, pc: str, cfg: LabConfig) -> None:
    try:
        with coordinator.try_hold(allday.OWNER) as lease:
            _night(night_id, pc, cfg, lease)
    except coordinator.CoordinatorBusy:
        pass  # something else got there first
    except coordinator.LeaseRevoked as exc:
        log.error("The NAS trial lost the pipeline; the settings go back when it is free: %s", exc)
    except Exception as exc:  # noqa: BLE001 — recorded, never crash the thread
        log.exception("NAS trial night %s: an error on the firewall", night_id)
        with session_scope() as session:
            session.get_one(NasTrialNight, night_id).note = describe_failure(exc)
        allday._wait(allday.RETRY_MINUTES)
    finally:
        allday._landed()


def _may_go_on(night_id: int, pc: str) -> bool:
    with session_scope() as session:
        now = allday._now()
        night = session.get_one(NasTrialNight, night_id)
        return (allday._stop is None and night.finished_at is None and _on(night, now)
                and _nas(session) is not None and allday._waiting_for(session, now, pc)[0] == pc)


def _mark(pair_id: int, **fields) -> None:
    with session_scope() as session:
        pair = session.get_one(NasTrialPair, pair_id)
        for name, value in fields.items():
            setattr(pair, name, value)


def _night(night_id: int, pc: str, cfg: LabConfig, lease: coordinator.Lease) -> None:
    """Pair after pair until the night is over or something else waits, then the live settings back."""
    provider = get_provider()
    live = allday._at_home = provider.discover()
    baseline = normalize(live)
    home = on = fingerprint(baseline)
    if is_sqm_off_profile(home, baseline):
        log.info("NAS trial: SQM is off, so there is nothing to go back to")
        allday._wait(allday.NOTHING_MINUTES)
        return
    with session_scope() as session:
        for left in session.scalars(select(NasTrialPair).where(NasTrialPair.night_id == night_id, NasTrialPair.note.is_(None))):
            if not _whole(left):
                left.note = "PathBrain restarted during it."
    owed: int | None = None  # the open record of what the firewall is owed
    pair_id: int | None = None
    failed: Exception | None = None
    note: str | None = None
    try:
        while _may_go_on(night_id, pc):
            with session_scope() as session:
                (a, b, winner), b_first = _next(session, night_id, live, home, baseline)
                pair = NasTrialPair(night_id=night_id, a=a, b=b, pc_winner=winner)
                session.add(pair)
                session.flush()
                pair_id = pair.id
            for half, fp in (("b", b), ("a", a)) if b_first else (("a", a), ("b", b)):
                allday._check(lease)
                if fingerprint(normalize(provider.discover())) != on:
                    raise allday._ChangedByHand("The firewall settings were changed.")
                if fp != on:
                    target, wont = first_look._settings_to_reach(fp, live, home, baseline)
                    if wont:
                        raise allday._Halted(wont)
                    owed = allday._open_pair(pc, home, fp, baseline, look=True)
                    first_look._put_on(provider, owed, fp, target, baseline, was_off=on == SQM_OFF_FINGERPRINT)
                    on = fp
                    allday._settle(lease)
                for side in ("pc", "nas"):
                    run_id = _turn(provider, fp, pc, cfg, lease, pair_id, on_nas=side == "nas")
                    _mark(pair_id, **{f"{side}_{half}": run_id})
            pair_id = None
    except coordinator.LeaseRevoked:
        raise  # `allday.keep_promises` puts the settings right once the pipeline is free
    except (allday._Halted, allday._ChangedByHand) as exc:
        note = str(exc)
        if allday._stop is None:
            allday._wait(allday.RETRY_MINUTES)
    except Exception as exc:  # noqa: BLE001 — told after the settings are back
        failed, note = exc, describe_failure(exc)
    if pair_id is not None:
        _mark(pair_id, note=note)
    lease.check()
    if owed is not None:
        allday._restoring = True
        allday._put_back(provider, owed, note)
    if failed is not None:
        raise failed
    log.info("NAS trial night %s: your settings are back. %s", night_id, note or "")


def _turn(provider, fp: str, pc: str, cfg: LabConfig, lease: coordinator.Lease, pair_id: int, *, on_nas: bool) -> int:
    """One device's test of the profile that is on. The other one waits: only one loads pages."""
    nas = None
    if on_nas:
        with session_scope() as session:
            nas = _nas(session)
        if nas is None:
            raise allday._Halted("The NAS's Edge went away.")
    return allday._measure(
        provider, fp, nas.device if nas else pc, cfg, lease, trial=nas, kept_as=RunStatus.NAS_TRIAL,
        label=f"NAS trial · {first_look._name(fp)}", notes=f"NAS trial pair {pair_id}, on {nas.device if nas else pc}")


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
            x, y = lab._matched(readings[a], readings[b])
            if set(x.sites) & set(y.sites):
                out.append((x, y))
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
    pairs, now = _pairs(session), allday._now()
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
    if allday._looking:
        return say("testing", "Testing now, the PC and the NAS in turn.")
    if _nas(session) is None:
        return say("waiting", "Waiting for the NAS's Edge to come back.")
    _device, why = allday._waiting_for(session, now)
    return say("waiting", why or "The next test starts within a few minutes.")


__all__ = ["CannotBook", "book", "has_tonight", "step", "stop", "view"]
