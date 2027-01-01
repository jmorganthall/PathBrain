"""What a PC tests next, by night (`night`) and by day (`allday`), from what it measured.

`standings` puts every profile a PC tested on one scale, from all its pairs. **Number one races the
field**: every head-to-head has the profile in front in it for as long as it has anyone left to meet, and
a new one in front starts its own run at once. Testing time is shared between three groups
(`TestingTime`, Josh's numbers, changeable in the settings):

- **the top**: number one against each of the others, the closest first;
- **challengers**: number one against everyone after the top, the closest first;
- **untested** profiles get one light test, at night only. One that looks good moves up by itself.

When number one has met them all, number two takes its place, then number three, and so on. By day, a
profile that can't be used then is passed over.

The same two meet at most once in ``rest_hours``. A group with nothing left to play gives its time to
the others, so a free PC always has work while any two may still meet. The profiles written for the
line-up race only there (`line_up.kept_apart`).

It only says where to look. Who wins is `lab.decide`'s.
"""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import grade_rule, head_to_head_rank, lab_pairs
from .config_store import get_config, save_config
from .domain.matchmaking import Group, Shares, TestingTime, Turn, When
from .domain.night import Placed
from .logging_config import get_logger
from .models import LabPair, Run
from .settings_overrides import effective_fingerprint
from .settings_profile import is_sqm_off_profile

log = get_logger("matchmaking")

#: After this long the shares are counted afresh.
COUNT_S = 24 * 3600.0

Match = tuple[str, str]

_began: dict[frozenset[str], float] = {}  # meetings started, so one whose loads didn't count rests too
_spent: dict[When, tuple[Shares, float, Counter[Group]]] = {}  # the shares, since when, seconds by group


def reset() -> None:
    """Forget everything (tests)."""
    _began.clear()
    _spent.clear()


# ── The settings ────────────────────────────────────────────────────────────────────────


def settings(session: Session) -> TestingTime:
    return TestingTime.model_validate(get_config(session)["testing_time"])


def change(session: Session, new: TestingTime) -> None:
    save_config(session, {"testing_time": new.model_dump()})
    log.info("Testing time is shared out anew: %s", new)


# ── Who ─────────────────────────────────────────────────────────────────────────────────


def standings(session: Session) -> list[Placed]:
    """Every profile the PC compared, the one in front first: the winner's own scale
    (`head_to_head_rank.scale`), under the rule in force."""
    return head_to_head_rank.scale(session, grade_rule.current(session))[1]


def met_lately(session: Session) -> Counter[frozenset[str]]:
    """The two-profile meetings of the last ``rest_hours``, whatever came of them. These rest."""
    hours = settings(session).rest_hours
    rows = session.execute(select(LabPair.first_run_id, LabPair.second_run_id).where(
        LabPair.why.in_(lab_pairs.JUDGED_WHY), LabPair.at >= datetime.now(timezone.utc) - timedelta(hours=hours))).all()
    fps: dict[int, str] = {rid: fp for rid, fp in session.execute(
        select(Run.id, effective_fingerprint()).where(Run.id.in_({r for row in rows for r in row})))} if rows else {}
    out = Counter(frozenset((fps[a], fps[b])) for a, b in rows if a in fps and b in fps)
    for key, at in _began.items():
        if key not in out and time.monotonic() - at < hours * 3600:
            out[key] = 1
    return out


def next_turn(session: Session, able: Callable[[str], bool], when: When, *, untested: bool = False) -> Turn | None:
    """What to test next. ``able``: may this profile be used now? ``untested``: is there one to give a
    light test? None: every two that may meet have met lately, and nothing is untested."""
    from . import line_up  # it imports this module

    cfg, apart = settings(session), line_up.kept_apart(session)
    shares = cfg.day if when == "day" else cfg.night
    ready = [p.fingerprint for p in standings(session) if p.fingerprint not in apart and able(p.fingerprint)]
    if ready[1:] and is_sqm_off_profile(ready[0]):
        ready[:2] = ready[1], ready[0]  # SQM off is a yardstick, so it never leads the field
    top, rest = ready[:cfg.top], ready[cfg.top:]
    met = met_lately(session)
    found: dict[Group, Turn] = {}
    for group, ones, others in (("top", top, top), ("challengers", ready, rest)):
        if (match := _next_match(ones, others, met)) is not None:
            found[group] = Turn(group=group, match=match)
    first = [g for g, turn in found.items() if turn.match is not None and ready[0] in turn.match and getattr(shares, g)]
    if first:
        found = {g: found[g] for g in first}
    if untested:
        found["untested"] = Turn(group="untested")
    group = _whose_turn(when, shares, found)
    return None if group is None else found[group]


def _next_match(ones: Sequence[str], others: Sequence[str], met: Collection[frozenset[str]]) -> Match | None:
    """The first of ``ones`` with someone left to meet, and the first of ``others`` it may meet."""
    return next(((one, fp) for one in ones for fp in others if fp != one and frozenset((one, fp)) not in met), None)


# ── Whose turn ──────────────────────────────────────────────────────────────────────────


def _counted(when: When, shares: Shares) -> Counter[Group]:
    if when not in _spent or _spent[when][0] != shares or time.monotonic() - _spent[when][1] > COUNT_S:
        _spent[when] = (shares, time.monotonic(), Counter())
    return _spent[when][2]


def _whose_turn(when: When, shares: Shares, can: Collection[Group]) -> Group | None:
    """The group furthest behind its share of the time. One that can't play now doesn't save up time
    for later: its share is the others' for good."""
    part: dict[Group, int] = {g: n for g, n in shares.model_dump().items() if n > 0}
    spent = _counted(when, shares)
    playing = [g for g in part if g in can]
    if not playing:
        return None
    behind = min(spent[g] / part[g] for g in playing)
    for g in part:
        if g not in can:
            spent[g] = max(spent[g], behind * part[g])
    return min(playing, key=lambda g: spent[g] / part[g])


def begin(match: Match) -> None:
    """These two are about to meet."""
    _began[frozenset(match)] = time.monotonic()


def spend(when: When, group: Group, seconds: float) -> None:
    """A turn of this group took this long."""
    if when in _spent:
        _spent[when][2][group] += seconds


__all__ = ["begin", "change", "met_lately", "next_turn", "reset", "settings", "spend", "standings"]
