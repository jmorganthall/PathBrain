"""Smoothness from the recorded page fill: how long the view waits after first paint, and its
longest freeze."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pathbrain import lab, lab_loads, lab_pairs, results_table
from pathbrain.database import session_scope
from pathbrain.domain.lab import Fill, LabRecord
from pathbrain.interpret.visual_fill import after_first_paint
from pathbrain.models import LabSample, Run, RunStatus

NOW = datetime.now(timezone.utc)
STEADY = [[50, 0], [400, .225], [600, .45], [800, .675], [1000, .9], [1200, 1], [3000, 1]]
FROZEN = [[50, 0], [400, .225], [1000, .9], [3000, 1]]


def _record(samples, k=1.0, *, at=NOW, host="fill.example", **over) -> LabRecord:
    """A load that first painted at 300 ms, every time in it stretched ``k`` times."""
    samples = [[t * k, share] for t, share in samples]
    return LabRecord.model_validate({
        "v": 2, "host": host, "recorded_at": at.isoformat(), "fcp_ms": 300 * k, "lcp_ms": 800 * k,
        "load_event_ms": 1200 * k,
        "fill": {"v": 1, "cols": 16, "rows": 10, "points": 100, "every_ms": 100,
                 "taken": max(len(samples), round(samples[-1][0] / 100)),
                 "samples": samples, "end_ms": samples[-1][0], "ended_by": "left"}, **over})


def test_a_page_seen_too_seldom_is_not_judged():
    """One look at a slow page finds the finished view and nothing before it: that isn't smooth, it is unknown."""
    rec = _record([(310, 1.0)])
    assert after_first_paint(rec.model_copy(update={"load_event_ms": 305.0})) is not None
    seldom = rec.fill.model_copy(update={"taken": 3, "end_ms": 4300.0, "samples": [(310.0, 0.2), (4300.0, 1.0)]})
    assert after_first_paint(rec.model_copy(update={"fill": seldom})) is None


def test_the_wait_is_the_area_above_the_curve_and_the_freeze_its_longest_step():
    # 100 ms with nothing in place, then 200 ms each with 75, 50 and 25% still to come.
    assert after_first_paint(_record(STEADY)) == Fill(wait=400, freeze=200)
    # The same start and end, but nothing between 400 and 1000 ms.
    assert after_first_paint(_record(FROZEN)) == Fill(wait=550, freeze=600)


def test_a_load_five_times_slower_scores_five_times_worse():
    """The delivery cadence scores both the same; that is why it could not stay the measure."""
    slow = after_first_paint(_record(STEADY, 5))
    assert slow == Fill(wait=2000, freeze=1000)


def test_a_late_trifle_does_not_count():
    late = [*STEADY[:5], [2900, 1], [3000, 1]]
    assert after_first_paint(_record(late)) == after_first_paint(_record(STEADY))


def test_a_view_already_there_at_first_paint_has_no_wait():
    assert after_first_paint(_record([[50, 0], [290, 1], [2000, 1]])) == Fill(wait=0, freeze=0)


@pytest.mark.parametrize("over", [{"fill": None}, {"fcp_ms": None}, {"load_event_ms": None},
                                  {"load_event_ms": 3001}])
def test_what_cannot_be_judged_is_absent(over):
    assert after_first_paint(_record(STEADY, **over)) is None


def _window(fp: str, minutes_ago: int, samples) -> int:
    start = NOW - timedelta(minutes=minutes_ago)
    with session_scope() as s:
        run = Run(label="lab", status=RunStatus.COMPLETE, settings_fingerprint=fp, started_at=start,
                  finished_at=start + timedelta(minutes=2))
        s.add(run)
        s.flush()
        for i in range(2):
            s.add(LabSample(run_id=run.id, received_at=start, device="pc",
                            record=_record(samples, at=start + timedelta(seconds=30 + i))))
        s.commit()
        return run.id


def test_stored_loads_are_judged_on_it_head_to_head_without_moving_the_winner():
    for i in range(12):
        steady, frozen = _window("vf-steady", 600 - 20 * i, STEADY), _window("vf-frozen", 590 - 20 * i, FROZEN)
        with session_scope() as s:
            assert lab_pairs.record(s, steady, frozen, "race")
    with session_scope() as s:
        h = lab.head_to_head(s, "vf-steady", "vf-frozen", now=NOW)
        by = {m.metric: m for m in h.metrics}
        assert by["longest_freeze"].call == "a" and by["longest_freeze"].gap == 400
        assert by["wait_after_first_paint"].call == "a" and by["wait_after_first_paint"].gap == 150
        assert h.winner is None and "longest_freeze" not in h.judged_on, "shown, not deciding"
        chosen = lab.head_to_head(s, "vf-steady", "vf-frozen", smoothness="longest_freeze", now=NOW)
        assert chosen.winner == "a"

        loads = lab_loads.every_load(s, "wait_after_first_paint", fingerprints=["vf-frozen"], now=NOW)
        assert loads.unit == "ms" and [r.median for r in loads.rows] == [550]
        table = {r.fingerprint: r for r in results_table.build(s, source="desktop").rows}
        assert table["vf-frozen"].sites[0].readings["longest_freeze"].value == 600
        assert table["vf-steady"].sites[0].readings["longest_freeze"].value == 200
