"""Which two profiles meet next, from what the PC measured: the same answer by night (`night`) and by
day (`allday`).

`standings` puts every profile a PC tested on one scale, from all its pairs. The best `FIELD` that
nobody in that group beat play each other, the matchup with the fewest pairs first. One that falls
behind drops out and the next takes its place.

No profile is the one to beat: the live one takes part on its results, like any other. But a winner
is only replaced by one that beat it (`lab.decide`), so one of the group that won a matchup and lost
none meets the current winner next.

It only says where to look. Who wins is `lab.decide`'s, from head-to-head pairs alone.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from math import sqrt
from statistics import median

from sqlalchemy.orm import Session

from . import grade_rule, head_to_head_rank, lab, lab_pairs, pc_order, profile_names, verdict
from .domain.lab import HeadToHead
from .domain.night import Placed
from .domain.verdict import LooksBest

#: Days of tests that place a profile.
DAYS = 30
#: How many of the fastest play each other at a time.
FIELD = 4
#: How far one pair can be off, in percent. A profile's place is read this much better than measured,
#: less with every pair, so one unlucky test doesn't bury it. A guess until real PC noise is known.
UNSURE_PCT = 3.0

Match = tuple[str, str]


def standings(session: Session) -> list[Placed]:
    """Every profile tested lately on one scale, the most promising first. It uses every pair on
    record, light tests too, under the grading rule in force."""
    pairs = lab_pairs.matches(session, days=DAYS, why=(*lab_pairs.JUDGED_WHY, "first_look"))
    rule = grade_rule.current(session) or head_to_head_rank.DEFAULT_RULE
    gaps: dict[Match, tuple[float, int]] = {}
    count: Counter[str] = Counter()
    for key, of_two in pairs.items():
        found = head_to_head_rank.rule_match(of_two, rule)
        if found.gaps:
            gaps[key] = (median(found.gaps), len(found.gaps))
            for fp in key:
                count[fp] += len(found.gaps)
    out: list[Placed] = []
    for group in head_to_head_rank._groups(gaps):  # groups that never met: each around its own middle
        places = head_to_head_rank._places({k: g for k, g in gaps.items() if k[0] in group}, sorted(group))
        middle = median(places.values())
        out += [Placed(fingerprint=fp, behind_pct=at - middle, pairs=count[fp]) for fp, at in places.items()]
    return sorted(out, key=lambda p: (p.behind_pct - UNSURE_PCT / sqrt(p.pairs), p.fingerprint))


def next_match(session: Session, able: Callable[[str], bool]) -> tuple[Match | None, list[str]]:
    """The next two to test against each other, and the group they come from. ``able``: may this
    profile be used now? Among the best `FIELD` that nobody of them beat, it is the matchup with the
    fewest pairs. When those are all settled or too close, the field grows by one. One that won and
    never lost goes to the current winner first. No match: nothing is left to settle."""
    met: dict[frozenset[str], HeadToHead] = {
        frozenset((h.a, h.b)): h for h in lab.crown_matchups(session).matchups}
    pairs = Counter({key: h.pairs for key, h in met.items()})
    # Pairs from a PC someone may have been using settle nothing, but they took their turn.
    for key, in_use in lab_pairs.matches(session, days=DAYS, condition=lab.IN_USE).items():
        pairs[frozenset(key)] += len(in_use)

    def result(fp: str, other: str) -> str:
        key = frozenset((fp, other))
        return pc_order.standing(met[key], fp).result if key in met else "open"

    def least_met(field: Sequence[str]) -> Match | None:
        still = [(a, b) for i, a in enumerate(field) for b in field[i + 1:] if result(a, b) == "open"]
        return min(still, key=lambda m: pairs[frozenset(m)], default=None)  # of equals, the better placed

    field: list[str] = []
    match: Match | None = None
    for placed in standings(session):
        fp = placed.fingerprint
        if any(result(fp, other) in ("lost", "behind") for other in field) or not able(fp):
            continue
        field = [other for other in field if result(other, fp) not in ("lost", "behind")] + [fp]
        if len(field) >= FIELD and (match := least_met(field)):
            break
    else:
        match = least_met(field)
    winner = verdict.crown_fingerprint(session)
    if winner is not None and able(winner):
        for fp in field:
            against = {result(fp, other) for key in met if fp in key for other in key - {fp} if able(other)}
            if fp != winner and "won" in against and "lost" not in against and result(fp, winner) == "open":
                return (fp, winner), field
    return match, field


def looks_best(session: Session) -> list[LooksBest]:
    """The early favorites, best first: who `next_match` has play each other. A guess from few tests,
    for showing while nobody has won."""
    placed = {p.fingerprint: p for p in standings(session)}
    playing = set(next_match(session, lambda _fp: True)[1])
    field = [fp for fp in placed if fp in playing][:FIELD]
    names = profile_names.names_for(session, field) if field else {}
    return [LooksBest(fingerprint=fp, name=names[fp] if fp in names else fp[:8], pairs=placed[fp].pairs)
            for fp in field]


__all__ = ["DAYS", "FIELD", "UNSURE_PCT", "looks_best", "next_match", "standings"]
