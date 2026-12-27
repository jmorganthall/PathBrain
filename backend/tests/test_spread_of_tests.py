"""The shape around each front profile's dot: how much its tests vary, apart from how sure its place is."""
from __future__ import annotations

import random

import pytest

from pathbrain.domain.spread_of_tests import Dot, OneTest
from pathbrain.spread_of_tests import MIN_TESTS, spreads


def _dot(fp, at, n, *, noise=30.0, seed=0):
    """A profile whose score is its FCP; LCP is always twice that."""
    rng = random.Random(f"{fp}{seed}")
    tests = [OneTest(fcp_ms=v, lcp_ms=2 * v, score=v) for v in (at + rng.gauss(0, noise) for _ in range(n))]
    return Dot(fingerprint=fp, fcp_ms=at, lcp_ms=2 * at, score=at, tests=tests)


def test_the_shape_covers_the_nearest_tests_and_strips_the_outliers():
    square = [OneTest(500 + a, 900 + b, 1.0) for a in (-10, 10) for b in (-20, 20)] * 2
    got = spreads([Dot("a", 500, 900, 0, [*square, OneTest(2000, 900, 9), OneTest(500, 7000, 9)])])[0]
    assert (got.tests, got.stripped) == (10, 2)
    assert {(c.fcp_ms, c.lcp_ms) for c in got.shape} == {(490, 880), (510, 880), (510, 920), (490, 920)}


def test_an_outlier_in_the_small_measure_is_stripped_too():
    near = [OneTest(500 + a, 900 + 100 * a, 1.0) for a in (-1, -0.5, 0.5, 1)]
    got = spreads([Dot("a", 500, 900, 0, [*near, OneTest(550, 900, 1.0)])])[0]
    assert got.stripped == 1 and max(c.fcp_ms for c in got.shape) == 501


def test_number_one_stays_number_one_and_its_slow_test_reaches_down_the_field():
    field = [_dot(f"p{i:02}", 500 + 2 * i, 40) for i in range(30)]
    first = spreads(field)[0]
    assert (first.fingerprint, first.place, first.best_place) == ("p00", 1, 1)
    assert first.slow_test_place > first.worst_place > 1, "one test varies more than the dot moves"


def test_more_tests_make_the_place_surer_but_not_one_test_steadier():
    few = spreads([_dot(f"p{i:02}", 500 + 2 * i, 10) for i in range(30)])[0]
    many = spreads([_dot(f"p{i:02}", 500 + 2 * i, 400) for i in range(30)])[0]
    assert many.worst_place < few.worst_place
    assert many.slow_test_place > 10


def test_too_few_tests_make_no_shape_but_still_a_place():
    got = spreads([_dot("light", 500, MIN_TESTS - 1), _dot("b", 510, 40), _dot("c", 900, 40)])[0]
    assert (got.place, got.shape, got.slow_test_place) == (1, [], None)
    assert got.worst_place == 2


@pytest.mark.parametrize("n, want", [(3, 3), (15, 10)])
def test_only_the_top_ten_get_one(n, want):
    assert [s.place for s in spreads([_dot(f"p{i:02}", 500 + i, 6) for i in range(n)])] == list(range(1, want + 1))
