"""How much the front profiles' tests vary, as a shape around each one's dot.

Two different things, never mixed in words:

* **How much one test varies**: ``shape`` covers `KEPT_SHARE` of a profile's tests, the ones nearest its
  dot, and ``slow_test_place`` is the place the slowest of those would have by itself.
* **How sure the dot is**: ``best_place`` to ``worst_place``. The dot rests on all its tests, so it moves
  far less than one test does.

It decides nothing. Whoever is in front has the win, whatever the shapes overlap.
"""
from __future__ import annotations

from collections.abc import Sequence
from math import ceil, hypot, sqrt
from statistics import median

from .domain.spread_of_tests import Corner, Dot, OneTest, Spread

#: The front profiles that get a shape.
TOP = 10
#: The share of a profile's tests its shape covers. The rest, furthest from the dot, are the outliers.
KEPT_SHARE = 0.8
#: Fewer tests than this make no shape worth drawing.
MIN_TESTS = 5
#: Standard errors two dots must be apart for their order to be called sure (about 9 in 10).
SURE_SIGMA = 1.64

_Point = tuple[float, float]


def _outline(points: Sequence[_Point]) -> list[_Point]:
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


def _nearest(dot: Dot) -> list[OneTest]:
    """The tests its shape covers. Each measure counts by its own usual distance from the dot, so LCP's
    bigger numbers don't decide alone which test is an outlier."""
    fcp = median(abs(t.fcp_ms - dot.fcp_ms) for t in dot.tests) or 1.0
    lcp = median(abs(t.lcp_ms - dot.lcp_ms) for t in dot.tests) or 1.0
    by_distance = sorted(dot.tests, key=lambda t: hypot((t.fcp_ms - dot.fcp_ms) / fcp, (t.lcp_ms - dot.lcp_ms) / lcp))
    return by_distance[:ceil(KEPT_SHARE * len(by_distance))]


def _usual_noise(dots: Sequence[Dot]) -> float:
    """One test's typical distance from its own profile's middle, as a standard deviation. Shared by all
    profiles, because most have too few tests to have their own."""
    squares, spare = 0.0, 0
    for d in dots:
        if len(d.tests) > 1:
            middle = sum(t.score for t in d.tests) / len(d.tests)
            squares += sum((t.score - middle) ** 2 for t in d.tests)
            spare += len(d.tests) - 1
    return sqrt(squares / spare) if spare else 0.0


def spreads(dots: Sequence[Dot], top: int = TOP) -> list[Spread]:
    """The first ``top`` of ``dots`` (every profile, in any order), each with its shape and places."""
    ranked = sorted(dots, key=lambda d: (d.score, d.fingerprint))
    noise = _usual_noise(ranked)
    out: list[Spread] = []
    for i, d in enumerate(ranked[:top]):
        n = max(1, len(d.tests))
        sure = [SURE_SIGMA * noise * sqrt(1 / n + 1 / max(1, len(o.tests))) for o in ranked]
        row = Spread(
            fingerprint=d.fingerprint, place=i + 1, tests=len(d.tests),
            best_place=1 + sum(d.score - o.score > s for o, s in zip(ranked[:i], sure)),
            worst_place=i + 1 + sum(o.score - d.score <= s for o, s in zip(ranked[i + 1:], sure[i + 1:])))
        if len(d.tests) >= MIN_TESTS:
            kept = _nearest(d)
            row.stripped = len(d.tests) - len(kept)
            row.shape = [Corner(fcp_ms=x, lcp_ms=y) for x, y in _outline([(t.fcp_ms, t.lcp_ms) for t in kept])]
            slowest = max(t.score for t in kept)
            row.slow_test_place = max(i + 1, 1 + sum(o.score < slowest for o in ranked if o is not d))
        out.append(row)
    return out


__all__ = ["KEPT_SHARE", "MIN_TESTS", "SURE_SIGMA", "TOP", "spreads"]
