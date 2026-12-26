"""Checking each smoothness measure against blind ratings (S30), from the extension's records."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pathbrain.calibration import blind_compare
from pathbrain.calibration.blind_compare import MIN_PAIRS, compare, leans, rated_pairs
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord, VisualFill
from pathbrain.interpret.page_measures import MEASURES, page_measures
from pathbrain.interpret.visual_fill import fill_measures
from pathbrain.models import BlindSession, FieldRecord, PerceptionRating

T0 = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)


def _fill(samples, ended_by="left") -> dict:
    return {"v": 1, "cols": 16, "rows": 10, "points": 100, "every_ms": 100, "taken": len(samples),
            "samples": samples, "end_ms": samples[-1][0], "ended_by": ended_by, "cost_ms": 5}


def _record(ends, samples, *, host="reddit.com", at=T0, **over) -> dict:
    """What extension version 2 posts."""
    return {"v": 2, "host": host, "recorded_at": (at + timedelta(seconds=20)).isoformat(),
            "started_at": at.isoformat(), "nav_type": "navigate", "ttfb_ms": 100, "fcp_ms": 300,
            "lcp_ms": 800, "cls": 0.0, "long_tasks": {"count": 0, "total_ms": 0, "blocking_ms": 0, "window_ms": 10000},
            "hidden_before_paint": False, "response_end_ms": 200, "load_event_ms": ends[-1],
            "resources": {"items": [[e, 1000] for e in ends], "dropped": 0}, "task_times": [],
            "fill": _fill(samples), **over}


SMOOTH = dict(ends=[400, 600, 800, 1000, 1200], samples=[[50, 0], [400, .2], [600, .4], [800, .6], [1000, .8], [1200, 1], [3000, 1]])
LURCH = dict(ends=[400, 420, 440, 1190, 1200], samples=[[50, 0], [400, .2], [1200, 1], [3000, 1]])


def _load(shape, k=1.0, **over) -> LabRecord:
    """The same load, ``k`` times slower throughout, first byte and first paint included."""
    times = {"ttfb_ms": 100 * k, "fcp_ms": 300 * k, "lcp_ms": 800 * k, "response_end_ms": 200 * k}
    return LabRecord.model_validate(_record(
        [e * k for e in shape["ends"]], [[t * k, p] for t, p in shape["samples"]], **{**times, **over}))


def test_cadence_scores_a_load_five_times_slower_the_same_and_the_visual_wait_does_not():
    """Why this check exists: the crown's smoothness measure can't see that a load got slower."""
    for shape in (SMOOTH, LURCH):
        a, b = page_measures(_load(shape)), page_measures(_load(shape, 5))
        assert a["cadence_cov"] == b["cadence_cov"] and a["delivery_gini"] == b["delivery_gini"]
        assert b["visual_index"] == pytest.approx(5 * a["visual_index"], rel=0.01)


def test_the_visual_measures_read_the_fill_curve():
    smooth, lurch = page_measures(_load(SMOOTH)), page_measures(_load(LURCH))
    # 400 ms of nothing, then 200 ms each at 80, 60, 40 and 20% missing.
    assert smooth["visual_index"] == 400 + 400
    assert smooth["visual_wait_after_first"] == 400
    assert smooth["visual_longest_pause"] == 200 and lurch["visual_longest_pause"] == 800
    assert smooth["visual_biggest_jump"] == pytest.approx(.2) and lurch["visual_biggest_jump"] == pytest.approx(.8)


def test_a_view_that_was_all_there_at_once_has_no_pause_and_no_jump():
    got = fill_measures(VisualFill.model_validate(_fill([[50, 0], [300, 1], [2000, 1]])), 900)
    assert got == {"visual_index": 300, "visual_wait_after_first": 0, "visual_longest_pause": 0, "visual_biggest_jump": 0}


def test_what_cannot_be_measured_is_absent():
    cut = _load(SMOOTH, resources={"items": [[400, 1]], "dropped": 3})
    assert "cadence_cov" not in page_measures(cut) and "visual_index" in page_measures(cut)
    scrolled = _load(SMOOTH, fill=_fill([[50, 0], [500, 1]], "input"))
    assert "visual_index" not in page_measures(scrolled), "stopped before the page had loaded"
    old = LabRecord.model_validate({"v": 1, "host": "a.com", "recorded_at": T0.isoformat(), "fcp_ms": 5})
    assert page_measures(old) == {"fcp_ms": 5}
    assert set(page_measures(_load(SMOOTH))) == set(MEASURES)


def test_stretches_are_compared_site_by_site():
    """A second stretch that also visited a heavy site isn't rougher for it."""
    first = [_load(LURCH, host="reddit.com")]
    second = [_load(SMOOTH, host="reddit.com"), _load(LURCH, 6, host="youtube.com")]
    assert leans(first, second)["visual_longest_pause"] < 0
    assert leans(first, [_load(SMOOTH, host="youtube.com")]) == {}


def test_the_measure_that_matches_the_ratings_leads_and_a_blind_one_does_not():
    pairs = []
    for i in range(40):
        better = i % 2 == 0
        fast, slow = _load(SMOOTH, 1 + i / 100), _load(SMOOTH, 2)  # same shape, different wait
        pairs.append((better, [slow], [fast]) if better else (better, [fast], [slow]))
    got = compare(pairs, felt_the_same=3)
    by = {m.measure: m for m in got.measures}
    assert got.status == "leader" and by[got.leader].agreement == 1.0
    assert "visual_index" in [got.leader, *got.tied_with_leader]
    assert by["cadence_cov"].pairs == 0 and by["cadence_cov"].level == 40, "it calls every pair level"
    assert got.ratings == 43 and got.felt_the_same == 3 and got.usable == 40


def test_ratings_that_follow_nothing_crown_nothing():
    pairs = [(i % 4 < 2, [_load(SMOOTH)], [_load(LURCH)]) for i in range(40)]
    got = compare(pairs)
    assert got.status == "no_measure_matches" and got.leader is None


def test_a_perfect_score_on_a_few_pairs_is_not_an_answer():
    got = compare([(True, [_load(LURCH)], [_load(SMOOTH)])] * (MIN_PAIRS - 1))
    assert got.status == "not_enough_ratings" and got.leader is None



def test_a_load_belongs_to_the_stretch_it_started_in(client, monkeypatch):
    # Far from any other test's rows, and records arrive after the ratings, as they do live.
    start = datetime(2031, 1, 1, 12, 0, tzinfo=timezone.utc)
    at = lambda m: start + timedelta(minutes=m)  # noqa: E731
    with session_scope() as s:
        row = BlindSession(fingerprint_a="a", fingerprint_b="b", pairs=1)
        s.add(row)
        s.flush()
        s.add(PerceptionRating(session_id=row.id, pair_no=1, first_fingerprint="a", second_fingerprint="b",
                               first_from=at(0), first_to=at(2), second_from=at(3), second_to=at(5), rating="better"))
        for rec in (
            # Started in the first stretch, left (and so sent) during the second.
            _record(**LURCH, at=at(1), recorded_at=at(4).isoformat()),
            _record(**SMOOTH, at=at(4)),
            _record(**SMOOTH, at=at(2.5)),  # while switching: neither
            _record(**SMOOTH, at=at(4), hidden_before_paint=True),
            {"v": 2, "started_at": "nonsense"},
        ):
            s.add(FieldRecord(received_at=at(10), record=rec))
    with session_scope() as s:
        pairs, _same = rated_pairs(s)
        better, first, second = pairs[-1]
        assert better and len(first) == 1 and len(second) == 1
        assert first[0].resources.items[1][0] == 420
    body = client.get("/api/blind/comparison").json()
    assert body["usable"] >= 1 and body["status"] == "not_enough_ratings"
    assert blind_compare.fit_stall_weight(pairs[-1:], [1.0, 4.0])[1][2] == 1


def test_the_calibration_command_reads_the_ratings_table(capsys):
    from pathbrain.calibration.smoothness_calibration import main

    assert main([]) in (0, 1)
    assert "rating(s)" in capsys.readouterr().out
