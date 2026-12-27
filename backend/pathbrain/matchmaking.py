"""What a PC tests next, by night (`night`) and by day (`allday`), from what it measured.

`standings` puts every profile a PC tested on one scale, from all its pairs. Testing time is then
shared between three groups (`TestingTime`, Josh's numbers, changeable in the settings):

- **the top** race each other, the closest rivals nearest the front first, so the runner-up meets the
  winner as soon as they may;
- **challengers**, the next in line, each race one of the top. The one with the fewest turns lately
  goes first, against the top profile with the fewest;
- **untested** profiles get one light test, at night only. One that looks good moves up by itself.

The same two meet at most once in ``rest_hours``. A group with nothing left to play gives its time to
the others, and when every challenger has played, the profiles after them come in, so a free PC
always has work while any two may still meet.

It only says where to look. Who wins is `lab.decide`'s.
"""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from itertools import islice
from math import sqrt

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import grade_rule, head_to_head_rank, lab_pairs, verdict
from .config_store import get_config, save_config
from .domain.matchmaking import Group, Shares, TestingTime, Turn, When
from .domain.night import Placed
from .logging_config import get_logger
from .models import LabPair, Run
from .settings_overrides import effective_fingerprint

log = get_logger("matchmaking")

#: How far one pair can be off, in percent. A profile's place is read this much better than measured,
#: less with every pair, so one unlucky test doesn't bury it. Measured on 51 pairs, 2026-12-27.
UNSURE_PCT = 4.5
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
    """Every profile the PC compared, the most promising first: the winner's own scale
    (`head_to_head_rank.scale`), under the rule in force."""
    _met, groups = head_to_head_rank.scale(session, grade_rule.current(session))
    return sorted((p for g in groups for p in g), key=lambda p: (p.behind_pct - UNSURE_PCT / sqrt(p.pairs), p.fingerprint))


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
    cfg = settings(session)
    shares = cfg.day if when == "day" else cfg.night
    order = [p.fingerprint for p in standings(session)]
    winner = verdict.crown_fingerprint(session)
    if winner in order:
        order = [winner, *(fp for fp in order if fp != winner)]
    ready = (fp for fp in order if able(fp))
    top = list(islice(ready, cfg.top))
    next_best = list(islice(ready, cfg.challengers))
    met = met_lately(session)
    turns: Counter[str] = Counter()
    for key in met:
        turns.update(key)
    found: dict[Group, Turn] = {}
    if (match := _among(top, met)) is not None:
        found["top"] = Turn(group="top", match=match)
    if (match := _against(sorted(next_best, key=lambda fp: turns[fp]), top, met, turns) or _against(ready, top, met, turns)) is not None:
        found["challengers"] = Turn(group="challengers", match=match)
    if untested:
        found["untested"] = Turn(group="untested")
    group = _whose_turn(when, shares, found)
    return None if group is None else found[group]


def _among(top: Sequence[str], met: Collection[frozenset[str]]) -> Match | None:
    """The first two of the top that may meet: second against first, third against second, third
    against first, and so on."""
    for j, second in enumerate(top):
        for first in reversed(top[:j]):
            if frozenset((first, second)) not in met:
                return first, second
    return None


def _against(challengers: Iterable[str], top: Sequence[str], met: Collection[frozenset[str]],
             turns: Mapping[str, int]) -> Match | None:
    """The first challenger with one of the top left to meet, against the one with the fewest turns."""
    for fp in challengers:
        left = [other for other in top if frozenset((fp, other)) not in met]
        if left:
            return min(left, key=lambda other: turns[other]), fp
    return None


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


__all__ = ["UNSURE_PCT", "begin", "change", "met_lately", "next_turn", "reset", "settings", "spend", "standings"]
