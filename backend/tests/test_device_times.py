"""Time left on a PC comes from that PC's own past rounds (`device_times`), and every countdown
that covers a PC's turn includes it."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr
from sqlalchemy import delete

from pathbrain import current_test, desktop, device_times
from pathbrain.api import routes_jobs
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabConfig, LabRecord
from pathbrain.models import CurrentTest, CurrentTestStatus, LabSample, Run, RunStatus

NOW = datetime.now(timezone.utc).replace(microsecond=0)
CFG = {"enabled": True, "sites": ["a.com", "b.com", "c.com", "d.com", "e.com"], "loads_per_site": 3}


@pytest.fixture(autouse=True)
def _fresh(client):
    def clean(on):
        desktop.reset()
        with session_scope() as s:
            s.execute(delete(LabSample))
            s.query(Run).filter(Run.status.in_([RunStatus.RUNNING, RunStatus.PENDING])).update({"status": RunStatus.FAILED})
            save_config(s, {"lab": {**CFG, "enabled": on}})
    clean(True)
    yield
    clean(False)


def _round(device, page_s, *, handover=20.0, n=15, status=RunStatus.COMPLETE, nas_s=30.0, ago=60, clock_jump=0.0, any_time=False):
    """One finished run in which ``device`` loaded ``n`` pages, ``page_s`` apart."""
    nas = nas_s if status == RunStatus.COMPLETE else 0.0
    start = NOW - timedelta(minutes=ago)
    with session_scope() as s:
        run = Run(label="t", status=status, settings_fingerprint="fp", iterations=5, iterations_completed=5 if nas else 0,
                  per_iteration_ms=nas * 200 if nas else None, started_at=start,
                  finished_at=start + timedelta(seconds=nas + handover + page_s * n))
        s.add(run)
        s.flush()
        for i in range(n):
            at = start + timedelta(seconds=nas + 10 + page_s * i + (clock_jump if i == n - 1 else 0))
            s.add(LabSample(run_id=run.id, seq=i, device=device, any_time=any_time, record=LabRecord(
                v=1, host="a.com", recorded_at=at.isoformat(), fcp_ms=100.0, lcp_ms=200.0)))


def _times(device, **kw):
    with session_scope() as s:
        return device_times.times(s, device, **kw)


def test_each_pc_is_priced_by_its_own_rounds():
    for _ in range(3):
        _round("fast", 4)
        _round("slow", 11, handover=40)
    fast, slow = _times("fast"), _times("slow")
    assert (fast.page_s, fast.handover_s, fast.rounds, fast.basis) == (pytest.approx(4), pytest.approx(20), 3, "own")
    assert slow.round_s(15) == pytest.approx(40 + 165)
    assert slow.round_s(5) == pytest.approx(40 + 55), "a quick check loads fewer pages"


def test_one_odd_round_does_not_move_it_and_old_rounds_drop_out():
    for ago in range(40, 20, -1):
        _round("PC", 20, ago=ago)
    for ago in range(12, 1, -1):
        _round("PC", 5, ago=ago)
    _round("PC", 60, ago=1)
    assert _times("PC").page_s == pytest.approx(5) and _times("PC").rounds == device_times.LATEST


def test_a_new_pc_uses_the_others_then_a_guess_and_says_so():
    assert _times("new").basis == "guess" and _times("new").round_s(15) == 20 + 90
    for _ in range(3):
        _round("old", 8)
    _round("new", 4)
    got = _times("new")
    assert (got.basis, got.page_s, got.rounds) == ("others", pytest.approx(8), 4)


def test_forced_tests_are_priced_by_forced_tests_once_there_are_enough():
    for _ in range(3):
        _round("PC", 5)
    _round("PC", 9, status=RunStatus.FORCED)
    assert _times("PC", forced=True).page_s == pytest.approx(5), "one is too few to go by"
    for _ in range(2):
        _round("PC", 9, status=RunStatus.FORCED)
    assert _times("PC", forced=True).page_s == pytest.approx(9)
    assert _times("PC", forced=False).page_s == pytest.approx(5)


def test_all_day_rounds_count_with_the_kind_they_are_like():
    for _ in range(3):
        _round("PC", 5, status=RunStatus.PC_ONLY)
        _round("PC", 9, status=RunStatus.PC_ONLY, any_time=True)
    assert _times("PC", forced=False).page_s == pytest.approx(5)
    assert _times("PC", forced=True).page_s == pytest.approx(9), "someone may have been using it"
    assert _times("PC", forced=False).handover_s == pytest.approx(20), "the NAS did nothing in it"


def test_stopped_rounds_and_a_clock_change_are_not_history():
    for _ in range(3):
        _round("PC", 5)
        _round("PC", 30, status=RunStatus.FAILED)
        _round("PC", 5, clock_jump=3600)
    assert _times("PC").page_s == pytest.approx(5) and _times("PC").rounds == 3


def _ready(device="PC", **more):
    desktop.check_in(device=device, idle="idle", measuring=None, version="1", clock=None, **more)


def _running(done=0, **kw):
    with session_scope() as s:
        run = Run(label="now", status=RunStatus.RUNNING, iterations=5, iterations_completed=done,
                  started_at=datetime.now(timezone.utc), **kw)
        s.add(run)
        s.flush()
        return run.id


def _job(client, rid):
    return next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == f"run-{rid}")


def test_a_runs_countdown_includes_the_pcs_turn_only_when_a_pc_would_join(client, monkeypatch):
    for module in (routes_jobs, device_times):
        if hasattr(module, "estimate_ms"):
            monkeypatch.setattr(module, "estimate_ms", lambda _s: 6_000.0)
    monkeypatch.setattr(routes_jobs, "_per_iteration_estimate", lambda _s: 6_000.0)
    for _ in range(3):
        _round("PC", 10)
    rid = _running()
    assert _job(client, rid)["eta_ms"] == 30_000, "nobody connected: the NAS alone"
    _ready()
    with_pc = _job(client, rid)
    assert with_pc["eta_ms"] == pytest.approx(30_000 + 170_000, abs=2_000)
    assert with_pc["window_ms"] >= with_pc["eta_ms"]


def test_time_left_in_a_turn_follows_the_pages_loaded(client):
    for _ in range(3):
        _round("PC", 10)
    _ready()
    rid = _running(done=5)
    seen = desktop.seen("PC")
    left = []

    def look():
        with session_scope() as s:
            left.append(device_times.left_in_turn(s))
        if len(left) == 1:
            desktop.check_in(device="PC", idle="idle", measuring=rid, version="1", clock=None)
        elif len(left) == 2:
            desktop.load_arrived(rid, "PC", [LabRecord(v=1, host="a.com", recorded_at=NOW.isoformat())] * 12)
        return len(left) == 3

    assert seen is not None
    desktop.give_turn(rid, LabConfig(**CFG), stopped=look, poll_s=0.01)
    assert left == [pytest.approx(170, abs=1), pytest.approx(150, abs=1), pytest.approx(30, abs=1)]
    with session_scope() as s:
        assert device_times.left_in_turn(s) is None


def test_a_timed_test_ends_after_the_round_that_was_running_at_its_deadline():
    assert current_test.rounds_until(600, 250) == 3
    assert current_test.rounds_until(-5, 250) == 0 and current_test.rounds_until(600, 0) == 0


def test_the_devices_page_carries_each_pcs_estimate(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr("t"))
    for _ in range(3):
        _round("PC", 10)
    _ready(can_force=True)
    body = client.get("/api/devices").json()
    server, pc = body["devices"]
    assert server["round"] is None and pc["round"] == {"seconds": pytest.approx(170), "rounds": 3, "basis": "own"}
    assert pc["forced_seconds"] == pytest.approx(170) and pc["seconds_left"] is None
    quick = next(p for p in body["plans"] if p["minutes"] == 1)
    assert (quick["loads"], quick["seconds"]) == (5, pytest.approx(70)), "a second pass wouldn't fit on this PC"
    assert client.get("/api/runs/estimate").json()["pc_turn_ms"] == pytest.approx(170_000)


def test_a_timed_tests_countdown_runs_to_the_end_of_its_last_round(client, monkeypatch):
    """30 s on the NAS and 170 s on the PC a round, 300 s to the deadline: this round and one more."""
    monkeypatch.setattr(current_test, "estimate_ms", lambda _s: 6_000.0)
    monkeypatch.setattr(device_times, "estimate_ms", lambda _s: 6_000.0)
    for _ in range(3):
        _round("PC", 10)
    _ready()
    with session_scope() as s:
        ct = CurrentTest(status=CurrentTestStatus.RUNNING, duration_s=900, started_at=datetime.now(timezone.utc) - timedelta(seconds=600))
        s.add(ct)
        s.flush()
        ct_id = ct.id
    monkeypatch.setitem(current_test._state, "active", True)
    monkeypatch.setitem(current_test._state, "id", ct_id)
    monkeypatch.setitem(current_test._state, "deadline", time.monotonic() + 300)
    _running(job_group=f"current_test-{ct_id}")
    assert client.get("/api/current/test").json()["seconds_left"] == pytest.approx(400, abs=2)
    job = next(j for j in client.get("/api/jobs").json()["jobs"] if j["kind"] == "current_test")
    assert job["eta_ms"] == pytest.approx(400_000, abs=3_000) and job["window_ms"] == pytest.approx(1_000_000, abs=5_000)
    with session_scope() as s:
        s.query(CurrentTest).delete()


def test_a_look_at_the_devices_page_never_reads_the_whole_run_history(client):
    """It did, once per PC, and took seconds on a NAS with 47,000 runs. Each lookup of past
    rounds has to start from the few runs with page loads, through an index."""
    from sqlalchemy import event

    from pathbrain.database import engine

    seen = []
    listen = lambda conn, cur, statement, params, ctx, many: seen.append((statement, params))
    event.listen(engine, "before_cursor_execute", listen)
    try:
        for i in range(2):
            _round(f"PC-{i}", 5)
        seen.clear()
        assert client.get("/api/devices").status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    with engine.connect() as conn:
        for statement, params in seen:
            if "FROM runs" not in statement:
                continue
            steps = [row[-1] for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, params)]
            assert not [s for s in steps if s.startswith("SCAN runs") and "INDEX" not in s], (statement, steps)
