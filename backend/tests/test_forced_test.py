"""Force test now (`forced_test`): one PC measures at once while it is in use, the firewall is
never written, Stop works from both sides, and nothing it measured reaches a result."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import coordinator, desktop, forced_test, job_queue, lab, lab_loads, test_plans, test_queue
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.device_times import RoundTimes
from pathbrain.domain.lab import LabConfig
from pathbrain.models import FirewallWrite, LabSample, Run, RunStatus, Score

TOKEN = "forced-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))

    def clean(on):
        job_queue._reset_for_tests()
        job_queue.register_engines()
        desktop.reset()
        forced_test.reset()
        with session_scope() as s:
            s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
            s.query(LabSample).delete()
            save_config(s, {"lab": {"enabled": on, "sites": ["reddit.com", "wikipedia.org"], "loads_per_site": 1}})
    clean(True)
    yield
    forced_test.stop("test over")
    _wait(lambda: not forced_test.active())
    clean(False)


def _wait(ok, s=10):
    end = time.monotonic() + s
    while not ok() and time.monotonic() < end:
        time.sleep(0.02)
    assert ok()


def _ask(client, **more):
    return client.get("/api/lab/window", headers=AUTH, params={
        "device": "PC", "idle": "active", "can_force": True, **more}).json()


def _force(client, device="PC"):
    return client.post("/api/devices/force", json={"device": device})


def _begin(client) -> int:
    _ask(client)
    r = _force(client)
    assert r.status_code == 202 and r.json()["queued"] is False, r.text
    _wait(lambda: _ask(client)["open"])
    window = _ask(client)
    assert window["forced"] is True
    return window["window_id"]


def _rec(host, fcp=100):
    return {"v": 1, "host": host, "recorded_at": datetime.now(timezone.utc).isoformat(), "fcp_ms": fcp, "lcp_ms": 200}


def _pc(client):
    return client.get("/api/devices").json()["devices"][1]


def test_a_pc_in_use_measures_at_once_and_its_results_are_kept_apart(client):
    with session_scope() as s:
        writes, scores = s.query(FirewallWrite).count(), s.query(Score).count()
    rid = _begin(client)
    _ask(client, measuring=rid, page=1, pages=2)
    live = client.get("/api/devices").json()["forced"]
    assert live["state"] == "measuring" and (live["page"], live["pages"]) == (1, 2)
    assert client.post("/api/lab/samples", headers=AUTH, json={
        "window_id": rid, "device": "PC", "records": [
            _rec("www.reddit.com"), {**_rec("www.reddit.com"), "fcp_ms": 9000, "flags": ["site_error"]}]}).status_code == 200
    _wait(lambda: not forced_test.active())
    body = client.get("/api/devices").json()
    assert body["forced"]["state"] == "done" and "1 of 2" in body["forced"]["message"]
    assert "Left out: the site answered with an error (1)." in body["forced"]["message"]
    result = _pc(client)["last_forced"]
    assert result["sites"] == [{"site": "reddit.com", "loads": 1, "timings": [
        {"label": "first paint", "ms": 100.0}, {"label": "largest paint", "ms": 200.0}]}]
    with session_scope() as s:
        run = s.get(Run, rid)
        assert run.status == RunStatus.FORCED and run.settings_fingerprint
        assert lab.window_readings(s, None) == [], "no head-to-head sees it"
        assert [r.loads for r in lab.summary(s).rows] == [1]
        row, = lab_loads.every_load(s, "first_paint").rows
        assert [(x.value, x.forced) for x in row.loads] == [(100, True)], "a usable load counts for its profile"
        assert [x.reason for x in row.left_out] == ["the site answered with an error"]
        assert (s.query(FirewallWrite).count(), s.query(Score).count()) == (writes, scores)
    for path in ("/api/runs", f"/api/runs/{rid}", "/api/jobs"):
        assert client.get(path).status_code == 200, path


@pytest.mark.parametrize("path", ["/api/devices/force/stop", "/api/lab/force/stop"])
def test_stop_ends_it_from_either_side(client, path):
    rid = _begin(client)
    _ask(client, measuring=rid)
    assert client.post(path, headers=AUTH).json()["state"] == "stopped"
    _wait(lambda: not forced_test.active())
    assert _ask(client)["open"] is False, "this is how the PC hears it"
    assert client.get("/api/devices").json()["forced"]["state"] == "stopped"
    with session_scope() as s:
        assert s.get(Run, rid).status == RunStatus.FAILED
    assert client.post("/api/lab/force/stop").status_code == 401


def test_who_cannot_be_forced_is_told_why(client):
    assert _force(client).status_code == 422
    desktop.check_in(device="OLD", idle="active", measuring=None, version="0.6.0", clock=None)
    assert "too old" in _force(client, "OLD").json()["detail"]
    assert "too old" in _pc(client)["cannot_force"]
    _ask(client)
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": False}})
    assert "off" in _force(client).json()["detail"]


def test_a_busy_pathbrain_queues_it_once_and_stop_drops_it(client):
    _ask(client)
    with coordinator.hold("duel#1"):
        body = _force(client).json()
        assert body["queued"] is True and body["blocked_by"] == "a duel session"
        assert body["test"]["state"] == "queued" and "10 minutes" in body["test"]["message"]
        assert _force(client).json()["test"]["asked_at"] == body["test"]["asked_at"]
        assert len(job_queue.pending()) == 1
        assert client.post("/api/devices/force/stop").json()["state"] == "stopped"
        assert not job_queue.pending()


def test_no_window_opens_long_after_it_was_asked_for(client):
    _ask(client)
    late = datetime.now(timezone.utc) - timedelta(seconds=forced_test.MAX_WAIT_S + 1)
    with pytest.raises(forced_test.CannotForce):
        forced_test.start("PC", late.isoformat())
    assert forced_test.current().state == "failed" and not forced_test.active()


def test_settings_that_change_during_it_drop_it(client, monkeypatch):
    rid = _begin(client)
    _ask(client, measuring=rid)
    monkeypatch.setattr(test_queue, "fingerprint", lambda s: "moved")
    client.post("/api/lab/samples", headers=AUTH, json={"window_id": rid, "device": "PC", "records": [_rec("reddit.com")]})
    _wait(lambda: not forced_test.active())
    assert forced_test.current().state == "failed"
    with session_scope() as s:
        assert s.get(Run, rid).status == RunStatus.FAILED


def _rounds(monkeypatch, *more):
    """Script whether the test goes on after each round (the page's estimates still use the rule)."""
    rule, left = forced_test.another, iter(more)
    monkeypatch.setattr(forced_test, "another", lambda *a: next(left, False)
                        if threading.current_thread().name == "pathbrain-forced-test" else rule(*a))


def _round(client, each) -> int:
    """The PC does the round that is open now."""
    _wait(lambda: _ask(client)["open"])
    window = _ask(client)
    rid = window["window_id"]
    assert window["loads_per_site"] == each
    _ask(client, measuring=rid)
    assert client.get("/api/lab/arrivals").json()["round_loads"] == 2 * each
    plan = client.get("/api/devices").json()["plans"][0]
    assert plan["start"] == "unavailable" and "measuring now" in plan["what"]
    assert client.post("/api/lab/samples", headers=AUTH, json={
        "window_id": rid, "device": "PC", "records": [_rec("reddit.com", 100 + rid)]}).status_code == 200
    _wait(lambda: desktop.turn_run_id() != rid)
    return rid


def test_a_quick_check_repeats_short_rounds_and_reads_as_one_test(client, monkeypatch):
    with session_scope() as s:
        save_config(s, {"lab": {"loads_per_site": 3}})
    _rounds(monkeypatch, True)
    _ask(client, idle="idle", can_force=False)  # free, so even an older extension can do it
    assert client.post("/api/devices/force", json={"device": "PC", "minutes": 1}).status_code == 202
    rounds = [_round(client, 1), _round(client, 1)]
    _wait(lambda: not forced_test.active())
    body = client.get("/api/devices").json()
    assert body["forced"]["state"] == "done" and body["forced"]["round"] == 2
    result = _pc(client)["last_forced"]
    assert result["title"] == "Quick check" and result["sites"][0]["loads"] == 2
    with session_scope() as s:
        assert {s.get(Run, r).status for r in rounds} == {RunStatus.FORCED}
        assert lab.window_readings(s, None) == []


def test_stopping_a_later_round_keeps_the_earlier_one(client, monkeypatch):
    _rounds(monkeypatch, True, True)
    _ask(client)
    assert client.post("/api/devices/force", json={"device": "PC", "minutes": 5}).status_code == 202
    first = _round(client, 1)
    _wait(lambda: _ask(client)["open"])
    client.post("/api/devices/force/stop")
    _wait(lambda: not forced_test.active())
    assert client.get("/api/devices").json()["forced"]["state"] == "stopped"
    assert _pc(client)["last_forced"]["run_id"] == first


def test_only_the_offered_short_lengths_are_accepted(client):
    _ask(client)
    assert client.post("/api/devices/force", json={"device": "PC", "minutes": 60}).status_code == 422


def test_each_length_says_what_it_would_do(client, monkeypatch):
    monkeypatch.setattr(test_plans, "estimate_ms", lambda _s: 30_000.0)

    def plans():
        return {p["minutes"]: p for p in client.get("/api/devices").json()["plans"]}

    nobody = plans()
    assert nobody[1]["start"] == "unavailable" and nobody[5]["start"] == "session" and nobody[5]["loads"] == 0
    _ask(client)  # in use
    used = plans()
    assert [used[m]["start"] for m in (1, 5, 30)] == ["confirm", "confirm", "session"]
    assert "asks you first" in used[1]["what"] and "nobody has used it" in used[30]["what"]
    _ask(client, can_force=False)
    old = plans()
    assert old[1]["start"] == "unavailable" and "NAS only" in old[5]["what"]
    _ask(client, idle="idle")
    free = plans()
    assert [free[m]["start"] for m in (1, 5, 30)] == ["quick", "session", "session"]
    assert "count from when it starts" in free[5]["what"]
    assert all(p["loads"] > 0 for p in free.values())


def test_how_many_rounds_fit():
    cfg = LabConfig(loads_per_site=3)  # five sites, three loads each
    took = RoundTimes(page_s=6, handover_s=0)
    assert test_plans._short(1, cfg, took) == (10, 60)  # two passes over five sites
    assert test_plans._short(5, cfg, took) == (45, 270)  # three full rounds
    assert test_plans._session(5, cfg, 30.0, took) == (45, 360)  # 90 s on the PC, 30 s on the NAS, in turns
    assert test_plans._session(30, cfg, 60.0, took) == (75, 5 * 390), "the last round is finished after the 30 minutes"
    assert test_plans._session(30, cfg, None, took) == (None, None)
    slow = RoundTimes(page_s=15, handover_s=30)
    assert test_plans._short(5, cfg, slow) == (15, 255), "a slower PC gets fewer rounds into the same time"
