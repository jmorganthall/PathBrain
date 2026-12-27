"""The shape around each front profile's dot: how much its tests vary, apart from how sure its place is."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from pathbrain import head_to_head_rank, spread_of_tests
from pathbrain.database import session_scope
from pathbrain.domain.head_to_head_rank import PairAlone
from pathbrain.domain.spread_of_tests import OneTest
from pathbrain.main import app
from pathbrain.models import Run, RunStatus
from pathbrain.spread_of_tests import MIN_TESTS, spread

from tests.test_lab import _race

FIELD = [float(i) for i in range(100)]  # a hundred profiles, one percent apart


def _row(tests, *, place=1, unsure=1.0, dot=(500, 900)):
    return spread("fp", "Name", FIELD, place, unsure, dot, tests)


def test_the_shape_covers_the_nearest_tests_and_strips_the_outliers():
    square = [OneTest(500 + a, 900 + b, 2.5) for a in (-10, 10) for b in (-20, 20)] * 2
    got = _row([*square, OneTest(2000, 900, 90), OneTest(500, 7000, 95)])
    assert (got.tests, got.stripped) == (10, 2)
    assert {(c.fcp_ms, c.lcp_ms) for c in got.shape} == {(490, 880), (510, 880), (510, 920), (490, 920)}
    assert got.slow_test_place == 3, "a stripped test never says how far down a slow one reaches"


def test_an_outlier_in_the_small_measure_is_stripped_too():
    near = [OneTest(500 + a, 900 + 100 * a, 1.0) for a in (-1, -0.5, 0.5, 1)]
    got = _row([*near, OneTest(550, 900, 1.0)])
    assert got.stripped == 1 and max(c.fcp_ms for c in got.shape) == 501


def test_number_one_stays_number_one_while_one_slow_test_reaches_down_the_field():
    got = _row([OneTest(500 + s, 900 + s, s) for s in (-24.5, -10, 0, 10, 24.5)] * 4, unsure=3.0)
    assert (got.place, got.best_place, got.worst_place) == (1, 1, 5)
    assert got.slow_test_place == 25


def test_a_dot_can_move_both_ways():
    got = _row([], place=50, unsure=2.0)
    assert (got.best_place, got.worst_place) == (47, 53)


def test_too_few_tests_make_no_shape_but_still_a_place():
    got = _row([OneTest(500 + i, 900, 0) for i in range(MIN_TESTS - 1)])
    assert (got.place, got.shape, got.slow_test_place, got.tests) == (1, [], None, MIN_TESTS - 1)


def test_a_light_test_that_sits_in_two_pairs_counts_once():
    pairs = [PairAlone(run_id=r, against="x", light=True, behind_pct=v, at={"first_paint": 500 + v, "largest_paint": 900})
             for r, v in ((1, 0), (1, 10), (2, 4))]
    assert spread_of_tests._tests(pairs, pairs) == [OneTest(505, 900, 5), OneTest(504, 900, 4)]


@pytest.fixture
def raced():
    with session_scope() as s:
        s.query(Run).update({"status": RunStatus.FAILED})
        s.commit()
    _race("sp-a", "sp-b", 8, {"fcp": 200, "lcp": 1000}, {"fcp": 260, "lcp": 1200})


def test_the_rows_are_the_winners_own_scale(raced):
    with session_scope() as s:
        placed = head_to_head_rank.scale(s)[1]
    got = TestClient(app).get("/api/lab/test-spread").json()
    assert [r["fingerprint"] for r in got["rows"]] == [p.fingerprint for p in placed] == ["sp-a", "sp-b"]
    assert got["profiles"] == 2 and all(r["tests"] == 8 and len(r["shape"]) >= 1 for r in got["rows"])


def test_a_rule_without_fcp_still_has_a_shape_in_both_paints(raced, monkeypatch):
    monkeypatch.setattr(spread_of_tests.grade_rule, "current", lambda _s: ["largest_paint"])
    with session_scope() as s:
        got = spread_of_tests.build(s)
    assert [r.place for r in got.rows] == [1, 2] and all(r.shape for r in got.rows)
