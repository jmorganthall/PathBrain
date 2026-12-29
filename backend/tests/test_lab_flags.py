"""Bad page loads: kept with the reason, left out of the results with their match in the pair,
and counted by profile. A slow load is not a bad one."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from pathbrain import lab, lab_pairs
from pathbrain.database import session_scope
from pathbrain.domain.lab import FLAG_WORDS, LabRecord, LoadFlag
from pathbrain.models import LabPair, LabSample, Run, RunStatus

START = datetime.now(timezone.utc) - timedelta(hours=2)


@pytest.fixture(autouse=True)
def _clean():
    with session_scope() as s:
        s.query(LabPair).delete()  # a deleted run's number is used again
        s.query(LabSample).delete()


def _window(fp: str, minute: int, loads: list[tuple], way: str | None = None) -> None:
    """One completed run and its loads, as (host, largest paint, flags, first byte) in the order loaded."""
    start = START + timedelta(minutes=minute)
    with session_scope() as s:
        run = Run(label="lab", status=RunStatus.COMPLETE, settings_fingerprint=fp, started_at=start,
                  finished_at=start + timedelta(minutes=4))
        s.add(run)
        s.flush()
        for i, (host, lcp, flags, *first_byte) in enumerate(loads):
            s.add(LabSample(run_id=run.id, seq=i, record=LabRecord(
                v=1, host=host, recorded_at=(start + timedelta(seconds=10 * i + 1)).isoformat(),
                ttfb_ms=next(iter(first_byte), 50.0), fcp_ms=100.0, lcp_ms=lcp, flags=flags, way=way)))


def _pairs(a: str, b: str):
    with session_scope() as s:
        ran = s.scalars(select(Run.id).where(Run.settings_fingerprint.in_((a, b))).order_by(Run.id)).all()
        for i in range(2, len(ran) + 1):
            lab_pairs.record_race(s, ran[:i])
        found = lab_pairs.matches(s, profiles={a, b})
        return found[a, b] if found else []


@pytest.mark.parametrize("went_wrong", [
    [("reddit.com", 400, []), ("youtube.com", 50, ["blocked"])],
    [("reddit.com", 400, []), ("youtube.com", None, ["timeout"])],
    [("reddit.com", 400, []), ("youtube.com", 700, [], 2500.0)],
], ids=["blocked", "timeout", "stalled"])
def test_a_head_to_head_counts_only_when_every_page_loaded_in_both(went_wrong):
    """Josh: "if all the tests don't run successfully, the head to head shouldn't count"."""
    fine = [("reddit.com", 500, []), ("youtube.com", 9000, [], 1900.0)]  # slow, but nothing went wrong
    _window("fl-a", 0, fine)
    _window("fl-b", 5, fine)
    assert len(_pairs("fl-a", "fl-b")) == 1
    _window("fl-c", 40, went_wrong)
    _window("fl-d", 45, fine)
    assert _pairs("fl-c", "fl-d") == []


def test_a_page_the_pc_drew_too_slowly_only_takes_its_match_out():
    """It did load. The second visit is left out on both sides; b's 9000 would otherwise be its slowest load."""
    _window("fl-a", 0, [("reddit.com", 400, []), ("reddit.com", 50, ["slow_drawing"]), ("reddit.com", 420, [])])
    _window("fl-b", 5, [("reddit.com", 500, []), ("reddit.com", 9000, []), ("reddit.com", 520, [])])
    [(a, b)] = _pairs("fl-a", "fl-b")
    assert a.sites["reddit.com"]["largest_paint"] == 410 and b.sites["reddit.com"]["largest_paint"] == 510
    assert a.slowest["reddit.com"]["largest_paint_slowest"] == 420
    assert b.slowest["reddit.com"]["largest_paint_slowest"] == 520


def test_failures_are_counted_by_profile_and_a_slow_load_is_not_one(client):
    _window("fl-good", 0, [("reddit.com", 400, []), ("reddit.com", 60000, [])])
    _window("fl-bad", 5, [("reddit.com", 400, []), ("reddit.com", None, ["timeout", "no_largest_paint"]),
                          ("youtube.com", None, ["timeout"]), ("youtube.com", 700, ["busy_pc"])])
    body = client.get("/api/lab/loads", params={"fingerprint": ["fl-good", "fl-bad"]}).json()
    assert [(p["fingerprint"], p["loads"], {x["reason"]: x["loads"] for x in p["left_out"]}) for p in body["profiles"]] == [
        ("fl-bad", 4, {FLAG_WORDS["timeout"]: 2, FLAG_WORDS["busy_pc"]: 1}), ("fl-good", 2, {})]
    good = next(r for r in body["rows"] if r["fingerprint"] == "fl-good")
    assert [x["value"] for x in good["loads"]] == [400, 60000]


def test_a_round_from_the_tab_group_is_never_paired_with_one_from_a_window():
    _window("wy-a", 0, [("reddit.com", 400, [])])
    _window("wy-b", 5, [("reddit.com", 500, [])], way="tab")
    assert _pairs("wy-a", "wy-b") == []
    _window("wy-a", 10, [("reddit.com", 410, [])], way="tab")
    [(a, b)] = _pairs("wy-a", "wy-b")
    assert a.way == b.way == "tab"


def test_the_extension_and_pathbrain_know_the_same_flags():
    source = (Path(__file__).resolve().parents[2] / "extension/lib/lab.js").read_text()
    block = source.split("const FLAGS = {")[1].split("};")[0]
    sent = {line.split(":")[0].strip() for line in block.splitlines() if ":" in line}
    assert sent == set(get_args(LoadFlag)) == set(FLAG_WORDS)
    with pytest.raises(ValidationError):
        LabRecord.model_validate(json.loads('{"v":1,"host":"a.com","recorded_at":"x","flags":["slow"]}'))
