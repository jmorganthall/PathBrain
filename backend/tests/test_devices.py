"""The Devices page (`devices`) and several PCs at once (`desktop`): each PC keeps its own
state, exactly one gets a run's turn, and results from two machines are never compared."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import desktop, devices, lab, pc_rank
from pathbrain.config import get_settings
from pathbrain.config_store import get_config, save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabConfig, LabRecord, LabTurn, WindowReading
from pathbrain.models import LabSample, PcReport, Run, RunStatus
from pathbrain.plugins import iter_plugins

TOKEN = "devices-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))

    def clean(on):
        desktop.reset()
        pc_rank.reset()
        with session_scope() as s:
            s.query(PcReport).delete()
            s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
            s.query(LabSample).delete()
            save_config(s, {"lab": {"enabled": on, "device": None}})
    clean(True)
    yield
    clean(False)


def _ask(name, idle="idle", measuring=None, ago=0):
    desktop.check_in(device=name, idle=idle, measuring=measuring, version="1", clock=None,
                     now=datetime.now(timezone.utc) - timedelta(seconds=ago))


def _pcs(client):
    body = client.get("/api/devices").json()
    assert body["devices"][0]["kind"] == "server"
    return {d["name"]: d for d in body["devices"][1:]}


def test_the_server_is_listed_with_nothing_connected(client):
    body = client.get("/api/devices").json()
    assert [d["kind"] for d in body["devices"]] == ["server"]
    assert body["devices"][0]["state"] == "idle" and body["devices"][0]["measures"]
    assert {p.name for p in iter_plugins()} - {"portable"} == set(devices.SERVER_MEASURES)


def test_each_pc_keeps_its_own_state(client):
    """A laptop in use must not hide that the desktop is ready: only the latest ask was kept."""
    _ask("DESKTOP")
    _ask("LAPTOP", "active")
    assert desktop.ready()
    pcs = _pcs(client)
    assert pcs["DESKTOP"]["state"] == "ready" and pcs["DESKTOP"]["joins_next_test"] is True
    assert pcs["LAPTOP"]["state"] == "in_use" and pcs["LAPTOP"]["joins_next_test"] is False
    _ask("DESKTOP", ago=600)
    assert _pcs(client)["DESKTOP"]["state"] == "gone"
    assert TOKEN not in client.get("/api/devices").text


def test_a_pc_that_measured_before_a_restart_stays_listed(client):
    with session_scope() as s:
        run = Run(label="old", status=RunStatus.COMPLETE)
        s.add(run)
        s.flush()
        rec = LabRecord(v=1, host="wikipedia.org", recorded_at="2026-12-01T00:00:00Z")
        s.add_all([LabSample(run_id=run.id, device="DESKTOP", seq=i, record=rec) for i in range(3)])
        s.commit()
    pc = _pcs(client)["DESKTOP"]
    assert pc["state"] == "gone" and pc["tests"] == 1 and pc["pages"] == 3
    assert pc["last_seen"] is None and pc["last_measured"]


def test_one_pc_gets_the_turn_and_the_other_is_told_to_wait(client):
    with session_scope() as s:
        run = Run(label="turn", status=RunStatus.RUNNING, settings_fingerprint="fp",
                  started_at=datetime.now(timezone.utc))
        s.add(run)
        s.commit()
        rid = run.id
    desktop._turn = LabTurn(run_id=rid, device="A")

    def ask(name, **more):
        return client.get("/api/lab/window", headers=AUTH, params={"device": name, "idle": "idle", **more}).json()

    assert ask("B")["reason"] == "another_device"
    ask("B", measuring=rid)
    assert desktop._turn.started is False, "only the PC whose turn it is can start it"
    assert ask("A")["open"] is True
    ask("A", measuring=rid)
    pcs = _pcs(client)
    assert pcs["A"]["state"] == "measuring" and pcs["B"]["state"] == "ready"
    assert client.get("/api/devices").json()["devices"][0]["state"] == "waiting"
    desktop.round_stored(rid, 5, 5, "B")
    assert desktop.turn_run_id() == rid
    desktop.abandon_turn()  # B's owner pressing Stop must not end A's turn
    assert desktop._turn.abandoned is False
    desktop.round_stored(rid, 5, 5, "A")
    assert desktop.turn_run_id() is None


def test_who_measures_next(client):
    _ask("A")
    _ask("B")
    assert desktop.next_up().device == "A"
    desktop.round_stored(1, 5, 5, "B")
    assert desktop.next_up().device == "B", "results keep coming from the machine that measured last"
    assert desktop.next_up("A").device == "A"
    _ask("A", "active")
    assert desktop.next_up("A") is None, "no other PC stands in for the chosen one"
    assert desktop.give_turn(1, LabConfig(enabled=True, device="A")) == "not_ready"
    _ask("B", "run_now")
    assert desktop.next_up("A").device == "B", "its owner pressed Run now there"


def test_the_choice_is_saved_and_can_be_cleared(client):
    for choice in ("A", None):
        assert client.put("/api/config", json={"lab": {"device": choice}}).status_code == 200
        with session_scope() as s:
            assert lab.lab_config(get_config(s)).device == choice
        assert client.get("/api/devices").json()["chosen"] == choice


def test_two_machines_are_never_paired():
    now = datetime.now(timezone.utc)

    def window(i, fp, device, link=None):
        return WindowReading(window_id=i, fingerprint=fp, started_at=now + timedelta(minutes=i), device=device, link=link,
                             sites={"s": {"first_paint": 1.0}}, passes={"s": {"first_paint": {0: 1.0}}})

    assert lab._pair_up([window(1, "a", "A"), window(2, "b", "B")], "a", "b") == []
    assert len(lab._pair_up([window(1, "a", "A"), window(2, "b", "A")], "a", "b")) == 1
    assert lab._pair_up([window(1, "a", "A", "wired"), window(2, "b", "A", "wifi")], "a", "b") == [], "nor two connections"


def test_a_browser_that_cannot_measure_while_locked_says_so(client):
    _ask("QUIET")
    desktop.check_in(device="LOCKED", idle="locked", measuring=None, version="1", clock=None, locked_ok=False)
    pcs = _pcs(client)
    assert pcs["LOCKED"]["locked_ok"] is False and pcs["QUIET"]["locked_ok"] is None
