"""How much the front profiles' tests vary, as a shape around each one's dot.

Everything is on the scale that picks the winner (`head_to_head_rank.each_pair`), where a test is placed
by how it did against the profile tested beside it, so the hour it ran in is taken out.
Two different things, never mixed in words:

* **How much one test varies**: ``shape`` covers `KEPT_SHARE` of a profile's tests, the ones nearest its
  dot, and ``slow_test_place`` is the place the slowest of those would have by itself.
* **How sure the dot is**: ``best_place`` to ``worst_place``. The dot rests on all its tests, so it moves
  far less than one test does.

It decides nothing. Whoever is in front has the win, whatever the shapes overlap.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from math import ceil, hypot
from statistics import mean, median

from sqlalchemy.orm import Session

from . import grade_rule, head_to_head_rank, lab, profile_names
from .domain.head_to_head_rank import PairAlone
from .domain.spread_of_tests import Corner, OneTest, Spread, Spreads
from .settings_profile import is_sqm_off_profile

#: The front profiles that get a shape.
TOP = 10
#: The share of a profile's tests its shape covers. The rest, furthest from the dot, are the outliers.
KEPT_SHARE = 0.8
#: Fewer tests than this make no shape worth drawing.
MIN_TESTS = 5
#: Standard errors a dot is given to move each way (about 9 in 10 stay inside).
SURE_SIGMA = 1.64

_Point = tuple[float, float]


def outline(points: Sequence[_Point]) -> list[_Point]:
    """The corners of the smallest shape around ``points`` with no dents (their convex hull)."""
    def half(ps: Sequence[_Point]) -> list[_Point]:
        out: list[_Point] = []
        for p in ps:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    ps = sorted(set(points))
    return ps if len(ps) < 3 else half(ps) + half(ps[::-1])


def nearest(tests: Sequence[OneTest], fcp_ms: float, lcp_ms: float) -> list[OneTest]:
    """The tests a shape covers. Each measure counts by its own usual distance from the dot, so LCP's
    bigger numbers don't decide alone which test is an outlier."""
    fcp = median(abs(t.fcp_ms - fcp_ms) for t in tests) or 1.0
    lcp = median(abs(t.lcp_ms - lcp_ms) for t in tests) or 1.0
    by_distance = sorted(tests, key=lambda t: hypot((t.fcp_ms - fcp_ms) / fcp, (t.lcp_ms - lcp_ms) / lcp))
    return by_distance[:ceil(KEPT_SHARE * len(by_distance))]


def spread(fingerprint: str, name: str, scores: Sequence[float], place: int, unsure: float, dot: _Point,
           tests: Sequence[OneTest]) -> Spread:
    """One profile's row. ``scores`` are every profile's, best first; its own is ``scores[place - 1]``."""
    others = [*scores[:place - 1], *scores[place:]]

    def would_be(score: float) -> int:
        return 1 + sum(o < score for o in others)

    own, move = scores[place - 1], SURE_SIGMA * unsure
    row = Spread(fingerprint=fingerprint, name=name, place=place, tests=len(tests),
                 best_place=min(place, would_be(own - move)), worst_place=max(place, would_be(own + move)))
    if len(tests) >= MIN_TESTS:
        kept = nearest(tests, *dot)
        row.stripped = len(tests) - len(kept)
        row.shape = [Corner(fcp_ms=x, lcp_ms=y) for x, y in outline([(t.fcp_ms, t.lcp_ms) for t in kept])]
        row.slow_test_place = would_be(max(t.score for t in kept))
    return row


def _tests(scored: Sequence[PairAlone], painted: Sequence[PairAlone]) -> list[OneTest]:
    """One entry per test. A light test sits in two pairs, which are averaged so it counts once."""
    score: dict[int, list[float]] = defaultdict(list)
    at: dict[int, list[_Point]] = defaultdict(list)
    for p in scored:
        score[p.run_id].append(p.behind_pct)
    for p in painted:
        at[p.run_id].append((p.at["first_paint"], p.at["largest_paint"]))
    return [OneTest(mean(x for x, _y in at[r]), mean(y for _x, y in at[r]), mean(score[r])) for r in score if r in at]


def build(session: Session, top: int = TOP) -> Spreads:
    """The first ``top`` profiles under the rule in force."""
    rule = tuple(grade_rule.current(session)) or head_to_head_rank.DEFAULT_RULE
    placed = head_to_head_rank.scale(session, rule)[1]
    front = head_to_head_rank.each_pair(session, rule, first=top)
    # A rule without both paints still gets a shape in FCP and LCP, from the standard scale (as the dots do).
    paints = front if set(lab.PAINTS) <= set(rule) else head_to_head_rank.each_pair(session)
    painted = {p.profile.fingerprint: p for p in paints}
    names = profile_names.names_for(session, [p.profile.fingerprint for p in front]) if front else {}
    rows = []
    for p in front:
        fp = p.profile.fingerprint
        if fp not in painted:
            continue
        at = painted[fp]
        rows.append(spread(fp, "SQM off" if is_sqm_off_profile(fp) else names[fp], [x.behind_pct for x in placed], p.place,
                           p.unsure_pct, (at.profile.at["first_paint"], at.profile.at["largest_paint"]),
                           _tests(p.pairs, at.pairs)))
    return Spreads(profiles=len(placed), kept_share=KEPT_SHARE, rows=rows)


__all__ = ["KEPT_SHARE", "MIN_TESTS", "SURE_SIGMA", "TOP", "build", "nearest", "outline", "spread"]
