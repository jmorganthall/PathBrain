"""The line-up: a few sharply different profiles that all race each other, in rounds.

Nearly every profile PathBrain ever tried runs at the same speed with much the same settings, so this
writes some that differ a lot (`MADE`, Josh's pick of 2026-12-31) and races them against SQM off and the
profile in front when it starts. In a round everyone meets everyone once, as an ordinary head-to-head
(`test_queue.there_and_back`): two pairs, kept in `lab_pairs` as ``line_up``. They count like any other
pair. Two that met rest as long as everywhere (`matchmaking.met_lately`), so the next round begins once
the first matchup of this one has rested, and ordinary testing has the time between.

The profiles it wrote are raced by nothing else (`kept_apart`): some of them slow the whole house down,
which a person agreed to for these rounds only.

Every switch is timed (`link_watch`). Nobody knew what changing a pipe's speed does to the connection, so
if one of the first few speed changes interrupts it, the slower profiles race no more (`_speed_cuts`). A
profile the firewall won't take is skipped too. An error on the firewall stops the line-up until a
person starts it again. How far it is follows from the stored pairs, so a restart carries on where it
was. Switching, and putting the person's settings back whatever happens, are the queue's (`test_queue`).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import datetime, timezone
from statistics import median
from typing import get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import first_look, known_good, lab, lab_pairs, matchmaking, test_queue
from .config_store import get_config
from .database import session_scope
from .domain.line_up import Entrant, EntrantGap, EntrantView, LineUp, LineUpView, Made
from .domain.test_queue import Ask, Home, Tests
from .logging_config import get_logger
from .models import AppConfig, FirewallWrite, LabPair, Run
from .settings_overrides import effective_fingerprint
from .settings_profile import SQM_OFF_FINGERPRINT, fingerprint, is_sqm_off_profile
from .shaper_fields import canonical_value, format_display, rate_bits

log = get_logger("line_up")

NAME = "The line-up"
KEY = "line_up"
#: Everyone meets everyone once a round, in two pairs.
ROUNDS = 8
PAIRS = 2


#: The profiles written for it. Each value goes to every pipe; the rest stays as it is live.
MADE = (
    Made("Loose", 880, 9000, 20, 100, 10000),
    Made("Strict", 880, 300, 2, 20, 1024),
    Made("Slightly slower", 700, 300, 5, 100, 1024),
    Made("Half speed, small turns", 500, 300, 5, 100, 1024),
    Made("Half speed, big turns", 500, 9000, 5, 100, 1024),
    Made("Slow", 300, 300, 5, 100, 1024),
)

Two = frozenset[str]


class CannotStart(ValueError):
    """It can't be started; the message says why."""


def _load(session: Session) -> LineUp | None:
    row = session.scalar(select(AppConfig).where(AppConfig.key == KEY))
    return None if row is None else LineUp.model_validate(row.value)


def _save(session: Session, it: LineUp) -> None:
    row = session.scalar(select(AppConfig).where(AppConfig.key == KEY))
    if row is None:
        session.add(AppConfig(key=KEY, value=it.model_dump(mode="json")))
    else:
        row.value = it.model_dump(mode="json")
    session.commit()


def _open(session: Session) -> LineUp | None:
    it = _load(session)
    return it if it is not None and it.finished_at is None and it.stopped is None else None


def start(session: Session) -> None:
    """Start it, or carry on with one that was stopped."""
    it = _load(session)
    if it is not None and it.finished_at is None and it.stopped is None:
        raise CannotStart("It is already running.")
    if not lab.lab_config(get_config(session)).enabled:
        raise CannotStart("Testing on PCs is off.")
    if it is None or it.finished_at is not None:
        it = LineUp(started_at=datetime.now(timezone.utc))
    it.stopped = None
    _save(session, it)
    test_queue.hurry()
    log.info("Line-up started, at round %d of %d", it.round, ROUNDS)


def stop(session: Session) -> None:
    """No more tests until it is started again. The one under way ends now and the settings go back."""
    if _open(session) is not None:
        _stand_still(session, "You stopped it.")
        test_queue.halt(NAME, "The line-up was stopped.")


def _stand_still(session: Session, why: str) -> None:
    it = _open(session)
    if it is not None:
        it.stopped = why
        _save(session, it)
        log.warning("Line-up stopped: %s", why)


def kept_apart(session: Session) -> frozenset[str]:
    """The profiles only the line-up races."""
    it = _load(session)
    return frozenset() if it is None else frozenset(e.fingerprint for e in it.entrants if e.made)


# ── Who races whom ──────────────────────────────────────────────────────────────────────


def _written(made: Made, home: Home) -> Entrant | None:
    """This profile on this firewall. None: it would run a pipe faster than it runs now, and above the
    line's own speed a pipe shapes nothing."""
    settings = []
    for pipe in home.baseline:
        speed = f"{made.mbit}Mbit"
        now, new = rate_bits(pipe["download_bandwidth"]), rate_bits(speed)
        if now is None or new is None or new > now:
            return None
        values = {"quantum": made.quantum, "target": made.target, "interval": made.interval, "limit": made.limit}
        settings.append({**pipe, **{k: canonical_value(k, v) for k, v in values.items()},
                         # The firewall's own spelling where the speed stays, or it would read as another profile.
                         "download_bandwidth": pipe["download_bandwidth"] if new == now else speed})
    return Entrant(name=made.name, fingerprint=fingerprint(settings), settings=settings, made=True)


def _entrants(session: Session, home: Home) -> list[Entrant]:
    found = [Entrant(name="SQM off", fingerprint=SQM_OFF_FINGERPRINT)]
    for placed in matchmaking.standings(session):
        fp = placed.fingerprint
        if is_sqm_off_profile(fp):
            continue
        settings, wont = first_look._settings_to_reach(fp, home)
        if wont is None:
            found.append(Entrant(name="Number one at the start", fingerprint=fp, settings=settings))
            break
    return [*found, *(e for made in MADE if (e := _written(made, home)) is not None)]


def _matchups(it: LineUp) -> list[tuple[Entrant, Entrant]]:
    """A round's matchups in order, for those still racing: everyone once before anyone twice, as far as
    that goes. The order never changes, so two that met have rested when the next round gets to them."""
    ring: list[Entrant | None] = list(it.entrants)
    if len(ring) % 2:
        ring.append(None)
    out: list[tuple[Entrant, Entrant]] = []
    for _ in range(len(ring) - 1):
        for a, b in zip(ring[:len(ring) // 2], reversed(ring)):
            if a is not None and b is not None and not a.skipped and not b.skipped:
                out.append((a, b))
        ring = [ring[0], ring[-1], *ring[1:-1]]
    return out


def _raced(session: Session, it: LineUp) -> Counter[Two]:
    """Per matchup, the pairs this round put on record."""
    if it.round_at is None:
        return Counter()
    rows = session.execute(select(LabPair.first_run_id, LabPair.second_run_id).where(
        LabPair.why == "line_up", LabPair.at >= it.round_at)).all()
    fps: dict[int, str] = {rid: fp for rid, fp in session.execute(
        select(Run.id, effective_fingerprint()).where(Run.id.in_({r for row in rows for r in row})))}
    return Counter(frozenset((fps[a], fps[b])) for a, b in rows if a in fps and b in fps)


def _left(session: Session, it: LineUp) -> list[tuple[Entrant, Entrant, bool]]:
    """This round's matchups still to race, and whether only the second of its two pairs is due."""
    raced = _raced(session, it)
    return [(a, b, n > 0) for a, b in _matchups(it) if (n := raced[frozenset((a.fingerprint, b.fingerprint))]) < PAIRS]


def _ready(session: Session, left: list[tuple[Entrant, Entrant, bool]], begun: bool) -> list[tuple[Entrant, Entrant, bool]]:
    """Those of them that may be raced now. A round begins with its first matchup, so the rest of it has
    rested by the time it is reached."""
    met = matchmaking.met_lately(session)
    ready = [m for m in left if m[2] or frozenset((m[0].fingerprint, m[1].fingerprint)) not in met]
    return ready if begun or ready[:1] == left[:1] else []


# ── Its tests ───────────────────────────────────────────────────────────────────────────


def due(session: Session, now: datetime) -> Ask | None:
    it = _open(session)
    if it is None:
        return None
    left = _left(session, it)  # none: the round is over, or there is no line-up yet, which `_next` sees to
    return None if left and not _ready(session, left, it.round_at is not None) else Ask(times_switches=True)


def failed(why: str) -> None:
    with session_scope() as session:
        _stand_still(session, why)


def _next(home: Home) -> tuple[Entrant, Entrant, bool] | None:
    """The next matchup. None: nothing may be raced now."""
    with session_scope() as session:
        it = _open(session)
        if it is None:
            return None
        if home.sqm_off:
            _stand_still(session, "SQM is off on your firewall, so there was nothing to go back to. "
                                  "Turn it on, then start the line-up again.")
            return None
        if not it.entrants:
            it.entrants = _entrants(session, home)
        left = _left(session, it)
        if not left and it.round < ROUNDS and _matchups(it):
            it.round, it.round_at = it.round + 1, None
            left = _left(session, it)
        if not left:
            it.finished_at = datetime.now(timezone.utc)
            log.info("Line-up finished after %d rounds", it.round)
        ready = _ready(session, left, it.round_at is not None)
        if ready and it.round_at is None:
            it.round_at = datetime.now(timezone.utc)
        _save(session, it)
        if not ready:
            return None
        a, b, only_back = ready[0]
        return (a, b, only_back) if it.round % 2 else (b, a, only_back)  # they take turns at going first


def _skip(fp: str, why: str) -> None:
    with session_scope() as session:
        it = _open(session)
        if it is None:
            return
        for e in it.entrants:
            if e.fingerprint == fp:
                e.skipped = why
                log.warning("Line-up: %s is skipped. %s", e.name, why)
        _save(session, it)


def _speed_cuts(session: Session, since: datetime) -> bool:
    """Did one of this line-up's first few speed changes interrupt the connection? Later ones are judged
    as every setting is (`known_good.loud_fields`), since one break in hundreds may be the line's own."""
    first = session.execute(
        select(FirewallWrite.outcome, FirewallWrite.gap_ms)
        .where(FirewallWrite.at >= since, FirewallWrite.field.contains("download_bandwidth"),
               FirewallWrite.owner == test_queue.OWNER,
               FirewallWrite.gap_ms.is_not(None) | (FirewallWrite.outcome == "failed"))
        .order_by(FirewallWrite.id).limit(known_good.PROOF_WRITES)).all()
    return any(outcome == "failed" or gap_ms >= known_good.OUTAGE_MS for outcome, gap_ms in first)


def _reach(e: Entrant, home: Home) -> tuple[list[dict], str | None]:
    settings, wont = first_look._settings_to_reach(e.fingerprint, home, e.settings or None)
    if wont is None and e.made and any(p["download_bandwidth"] != q["download_bandwidth"]
                                       for p, q in zip(settings, home.baseline)):
        with session_scope() as session:
            it = _load(session)
            if it is not None and _speed_cuts(session, it.started_at):
                return settings, "Changing the speed interrupted the connection."
    return settings, wont


def tests(home: Home, device: str | None) -> Tests:
    """One matchup after another. One cut short is finished another time."""
    while (due_now := _next(home)) is not None:
        a, b, only_back = due_now
        settings: dict[str, list[dict]] = {}
        wont = None
        for e in (a, b):
            settings[e.fingerprint], wont = _reach(e, home)
            if wont is not None:
                _skip(e.fingerprint, wont)
                break
        if wont is not None:
            continue
        ended = yield from test_queue.there_and_back(
            a.fingerprint, b.fingerprint, settings, {e.fingerprint: e.name for e in (a, b)}, why="line_up",
            label="Line-up", device=device, only_back=only_back)
        if ended is not None:
            who, got = ended
            if not got.refused:
                return  # the PC went away or somebody uses it: the queue comes back for the rest
            if who == SQM_OFF_FINGERPRINT:
                failed("The firewall did not turn SQM off.")
                return
            _skip(who, got.why)


# ── What it found ───────────────────────────────────────────────────────────────────────


def _what(e: Entrant) -> str:
    """Its settings in words, one value where the pipes agree and download / upload where they don't."""
    def each(key: str) -> Iterator[str]:
        return (format_display(key, p[key]) for p in e.settings)

    def said(key: str) -> str:
        return " / ".join(dict.fromkeys(each(key))) if e.made else " / ".join(each(key))

    if not e.settings:
        return "No shaping"
    return (f"{said('download_bandwidth').replace('Mbit', ' Mbit')}, quantum {said('quantum')}, target {said('target')}, "
            f"interval {said('interval')}, limit {said('limit')}")


def view(session: Session) -> LineUpView:
    it = _load(session)
    if it is None:
        return LineUpView(state="none", rounds=ROUNDS)
    if it.finished_at is not None:
        state, says = "done", ""
    elif it.stopped is not None:
        state, says = "stopped", it.stopped
    elif test_queue.serving() == NAME:
        state, says = "testing", "Testing now."
    elif due(session, datetime.now(timezone.utc)) is None:
        hours = matchmaking.settings(session).rest_hours
        state, says = "waiting", f"The next round starts when its profiles have rested {hours:g} hours. Other tests run meanwhile."
    else:
        _device, why = test_queue.waiting_for(session, datetime.now(timezone.utc))
        state, says = "waiting", why or "The next test starts within a few minutes."
    pairs = [(x, y) for x, y in lab_pairs.stored(session, why=("line_up",)) if lab.as_utc(y.started_at) >= it.started_at]
    shown = []
    for e in it.entrants:
        mine = [(x, y) if x.fingerprint == e.fingerprint else (y, x) for x, y in pairs
                if e.fingerprint in (x.fingerprint, y.fingerprint)]
        gaps = []
        for m in get_args(EntrantGap.model_fields["measure"].annotation):
            faster = [gap[0] for own, other in mine if (gap := first_look._gap(own, other, m)) is not None]
            if faster:
                gaps.append(EntrantGap(measure=m, faster_ms=median(faster), faster_in=sum(v > 0 for v in faster)))
        shown.append(EntrantView(name=e.name, fingerprint=e.fingerprint, what=_what(e), compared=len(mine), gaps=gaps,
                                 skipped=e.skipped))
    planned = len(_matchups(it))
    return LineUpView(state=state, says=says, round=it.round, rounds=ROUNDS, entrants=shown, matchups_planned=planned,
                      matchups=planned - len(_left(session, it)))


__all__ = ["NAME", "CannotStart", "due", "failed", "kept_apart", "start", "stop", "tests", "view"]
