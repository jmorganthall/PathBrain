"""Blind A/B sessions (S27 to S29): two profiles swapped in a hidden order, a rating per pair,
and the firewall always put back."""
from __future__ import annotations

import json
import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from tests.faults import FaultyProvider

from pathbrain import blind_ab, coordinator, job_queue
from pathbrain.database import engine, session_scope
from pathbrain.models import BlindSession, BlindSessionStatus, PerceptionRating, Run, RunStatus
from pathbrain.providers import mock as mock_mod
from pathbrain.session_runtime import ResilientProvider
from pathbrain.settings_profile import fingerprint, normalize

BASE_QUANTUM = 1514


@pytest.fixture()
def rig(monkeypatch):
    """A fault-injecting firewall, two stored profiles that differ in quantum, no waiting."""
    mock_mod._OVERRIDES.clear()
    fw = FaultyProvider()
    monkeypatch.setattr(blind_ab, "get_provider", lambda: ResilientProvider(fw))
    monkeypatch.setattr(blind_ab, "SWITCH_S", 0.0)
    monkeypatch.setattr(blind_ab, "_POLL_S", 0.02)
    fps = []
    for q in (3000, 6000):
        settings = [{**p, "quantum": q} if i == 0 else p for i, p in enumerate(normalize(fw.discover()))]
        fps.append(fingerprint(settings))
        with session_scope() as s:
            s.add(Run(label="seed", status=RunStatus.COMPLETE, settings=settings, settings_fingerprint=fps[-1]))
    yield fw, fps
    blind_ab.stop()
    _until(lambda: not blind_ab.active())
    mock_mod._OVERRIDES.clear()
    job_queue._reset_for_tests()
    job_queue.register_engines()


def _until(ready, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if ready():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting")


def _quantum() -> int:
    return int(mock_mod._OVERRIDES.get("quantum", BASE_QUANTUM))


def _at(client, phase):
    _until(lambda: client.get("/api/blind/session").json()["phase"] == phase)
    return client.get("/api/blind/session").json()


def _start(client, fps, pairs=1):
    r = client.post("/api/blind/sessions", json={"fingerprint_a": fps[0], "fingerprint_b": fps[1], "pairs": pairs})
    assert r.status_code == 202, r.text
    return r.json()


def _ended(sid) -> BlindSession:
    _until(lambda: not blind_ab.active())
    with session_scope() as s:
        row = s.get(BlindSession, sid)
        s.expunge(row)
        return row


def test_a_session_swaps_both_profiles_hides_which_is_live_and_stores_the_ratings(client, rig):
    fw, fps = rig
    sid = _start(client, fps, pairs=2)["id"]
    writes_before = fw.reconfigures
    v = _at(client, "ready")
    assert _quantum() == BASE_QUANTUM and fw.reconfigures == 0, "nothing is written before the go-ahead"
    client.post("/api/blind/session/next", json={"step": v["step"]})
    live = []
    for pair in (1, 2):
        for slot in (1, 2):
            _until(lambda: (lambda x: x["phase"] == "browsing" and (x["pair_no"], x["slot"]) == (pair, slot))(
                client.get("/api/blind/session").json()))
            body = client.get("/api/blind/session").text
            assert not any(fp in body for fp in fps), "the page must not be told which profile is live"
            assert "3000" not in body and "6000" not in body
            live.append(_quantum())
            client.post("/api/blind/session/next", json={"step": json.loads(body)["step"]})
        v = _at(client, "rating")
        assert v["pairs_rated"] == []
        client.post("/api/blind/session/rate", json={"step": v["step"], "rating": "better", "note": " quick "})
    row = _ended(sid)
    assert row.status == BlindSessionStatus.COMPLETE and row.error is None
    assert sorted(live[:2]) == [3000, 6000] and sorted(live[2:]) == [3000, 6000]
    assert _quantum() == BASE_QUANTUM, "the settings found at the start are put back"
    # One shaper reload per switch that changes something, plus the restore.
    changes = 1 + sum(a != b for a, b in zip(live, live[1:])) + 1
    assert fw.reconfigures - writes_before == changes <= 5
    shown = client.get("/api/blind/session").json()
    by_quantum = dict(zip((3000, 6000), fps))
    assert [(p["first_fingerprint"], p["second_fingerprint"]) for p in shown["pairs_rated"]] == [
        (by_quantum[live[0]], by_quantum[live[1]]), (by_quantum[live[2]], by_quantum[live[3]])]
    with session_scope() as s:
        rows = s.query(PerceptionRating).filter_by(session_id=sid).all()
        assert [r.note for r in rows] == ["quick", "quick"]
        assert all(r.first_from <= r.first_to <= r.second_from <= r.second_to for r in rows)


def test_each_profile_goes_first_equally_often(client, rig, monkeypatch):
    fw, fps = rig
    seen = []
    monkeypatch.setattr(blind_ab, "_browse", lambda live, lease, p, target, slot: (
        seen.append((slot, target[0]["quantum"])), (blind_ab._now(), blind_ab._now()))[1])
    sid = _start(client, fps, pairs=4)["id"]
    client.post("/api/blind/session/next", json={"step": _at(client, "ready")["step"]})
    for n in range(1, 5):
        _until(lambda: (lambda x: x["phase"] == "rating" and x["pair_no"] == n)(client.get("/api/blind/session").json()))
        client.post("/api/blind/session/rate",
                    json={"step": client.get("/api/blind/session").json()["step"], "rating": "same"})
    _ended(sid)
    assert sorted(q for slot, q in seen if slot == 1) == [3000, 3000, 6000, 6000]


def test_a_double_tap_or_an_old_tab_cannot_skip_a_step(client, rig):
    _fw, fps = rig
    _start(client, fps)
    v = _at(client, "ready")
    assert client.post("/api/blind/session/next", json={"step": v["step"]}).status_code == 200
    assert client.post("/api/blind/session/next", json={"step": v["step"]}).status_code == 409
    v = _at(client, "browsing")
    assert client.post("/api/blind/session/rate", json={"step": v["step"], "rating": "same"}).status_code == 409


def test_stopping_part_way_puts_the_settings_back(client, rig):
    _fw, fps = rig
    sid = _start(client, fps)["id"]
    client.post("/api/blind/session/next", json={"step": _at(client, "ready")["step"]})
    _at(client, "browsing")
    assert _quantum() != BASE_QUANTUM
    assert client.post("/api/blind/session/stop").json() == {"ok": True}
    assert _ended(sid).status == BlindSessionStatus.CANCELLED
    assert _quantum() == BASE_QUANTUM


def test_nobody_there_ends_it_without_a_write_or_with_a_restore(client, rig, monkeypatch):
    fw, fps = rig
    monkeypatch.setattr(blind_ab, "IDLE_LIMIT_S", 0.05)
    row = _ended(_start(client, fps)["id"])
    assert row.status == BlindSessionStatus.CANCELLED and "Nothing was pressed" in row.error
    assert fw.reconfigures == 0, "a queued session that starts overnight touches nothing"
    monkeypatch.setattr(blind_ab, "IDLE_LIMIT_S", 5.0)
    sid = _start(client, fps)["id"]
    step = _at(client, "ready")["step"]
    monkeypatch.setattr(blind_ab, "IDLE_LIMIT_S", 0.2)
    client.post("/api/blind/session/next", json={"step": step})
    assert _ended(sid).status == BlindSessionStatus.CANCELLED
    assert _quantum() == BASE_QUANTUM and fw.reconfigures == 2


def test_a_write_that_times_out_is_never_reissued(client, rig):
    """It didn't take: the session fails, and the only later write is the restore, if needed."""
    fw, fps = rig
    sid = _start(client, fps)["id"]
    step = _at(client, "ready")["step"]
    fw.fail_next("timeout")
    client.post("/api/blind/session/next", json={"step": step})
    row = _ended(sid)
    assert row.status == BlindSessionStatus.FAILED and "firewall" in row.error.lower()
    assert fw.calls.count("apply_many") == 1 and fw.reconfigures == 0
    assert _quantum() == BASE_QUANTUM


def test_a_restore_that_fails_says_so(client, rig):
    fw, fps = rig
    sid = _start(client, fps)["id"]
    client.post("/api/blind/session/next", json={"step": _at(client, "ready")["step"]})
    _at(client, "browsing")
    fw.fail_next("connect")
    blind_ab.stop()
    row = _ended(sid)
    assert row.status == BlindSessionStatus.FAILED and "NOT put back" in row.error
    assert fw.calls.count("apply_many") == 2


def test_settings_changed_underneath_stop_the_session_without_a_rating(client, rig):
    _fw, fps = rig
    sid = _start(client, fps)["id"]
    client.post("/api/blind/session/next", json={"step": _at(client, "ready")["step"]})
    v = _at(client, "browsing")
    mock_mod._OVERRIDES["quantum"] = 9000  # by hand, in OPNsense
    client.post("/api/blind/session/next", json={"step": v["step"]})
    row = _ended(sid)
    assert row.status == BlindSessionStatus.FAILED and "changed while you were browsing" in row.error
    assert "quantum" not in row.error
    with session_scope() as s:
        assert s.query(PerceptionRating).filter_by(session_id=sid).count() == 0


def test_a_restart_restores_an_interrupted_session(rig):
    _fw, fps = rig
    with session_scope() as s:
        row = BlindSession(fingerprint_a=fps[0], fingerprint_b=fps[1], pairs=3,
                           status=BlindSessionStatus.RUNNING, baseline=normalize(_fw.discover()))
        s.add(row)
        s.flush()
        sid = row.id
    mock_mod._OVERRIDES["quantum"] = 6000
    assert blind_ab.reconcile_interrupted_blind_sessions() == 1
    assert _quantum() == BASE_QUANTUM
    with session_scope() as s:
        assert s.get(BlindSession, sid).status == BlindSessionStatus.FAILED
    assert blind_ab.reconcile_interrupted_blind_sessions() == 0


def test_a_busy_pipeline_queues_it_and_the_jobs_feed_lists_it_when_it_runs(client, rig):
    _fw, fps = rig
    with coordinator.hold("duel#1"):
        got = _start(client, fps)
        assert got["queued"] is True and got["id"] is None and got["blocked_by"] == "a duel session"
        assert client.post(f"/api/queue/{got['ticket_id']}/cancel").json()["cancelled"] is True
    _start(client, fps)
    _at(client, "ready")
    jobs = client.get("/api/jobs").json()["jobs"]
    mine = next(j for j in jobs if j["kind"] == "blind_ab")
    assert mine["cancel_url"] == "/blind/session/stop" and not any(fp in json.dumps(mine) for fp in fps)


@pytest.mark.parametrize("pick,why", [
    (lambda f: (f[0], f[0]), "two different"), (lambda f: (f[0], "nope"), "No stored settings")])
def test_a_pair_that_cannot_be_compared_is_refused_with_the_reason(client, rig, pick, why):
    a, b = pick(rig[1])
    r = client.post("/api/blind/sessions", json={"fingerprint_a": a, "fingerprint_b": b})
    assert r.status_code == 422 and why in r.json()["detail"]


def test_ratings_are_append_only(client, rig):
    _fw, fps = rig
    sid = _start(client, fps)["id"]
    client.post("/api/blind/session/next", json={"step": _at(client, "ready")["step"]})
    for slot in (1, 2):
        _until(lambda: client.get("/api/blind/session").json()["slot"] == slot)
        client.post("/api/blind/session/next", json={"step": client.get("/api/blind/session").json()["step"]})
    client.post("/api/blind/session/rate", json={"step": _at(client, "rating")["step"], "rating": "worse"})
    _ended(sid)
    for sql in ("UPDATE perception_ratings SET rating = 'better'", "DELETE FROM perception_ratings"):
        with pytest.raises(DatabaseError, match="append-only"), engine.begin() as c:
            c.execute(text(sql))
