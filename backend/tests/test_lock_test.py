"""Test while locked: asked from the Devices page, run by the PC, and never a measurement."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import desktop, lock_test
from pathbrain.api import routes_devices, routes_lab
from pathbrain.config import get_settings
from pathbrain.database import session_scope
from pathbrain.models import LabSample

AUTH = {"Authorization": "Bearer lock-test-token"}


@pytest.fixture(autouse=True)
def _clean(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr("lock-test-token"))
    for m in (routes_devices, routes_lab):
        monkeypatch.setattr(m, "_quiet", lambda config: True)
    desktop.reset()
    lock_test.reset()
    yield
    client.post("/api/config/reset")
    desktop.reset()
    lock_test.reset()


def _ask(client, **more):
    return client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "active", **more}).json()


def _press(client):
    return client.post("/api/devices/lock-test", json={"device": "PC"})


def test_the_pc_is_told_once_and_its_findings_show_on_the_devices_page(client):
    assert not _ask(client, can_lock_test=True)["lock_test"]
    assert _press(client).status_code == 202
    assert _ask(client, can_lock_test=True)["lock_test"] is True
    assert _ask(client, can_lock_test=True)["lock_test"] is False
    with session_scope() as s:
        before = s.query(LabSample).count()
    said = {"device": "PC", "at": datetime.now(timezone.utc).isoformat(), "lines": ["Just locked, x: 0 of 3"], "done": True}
    assert client.post("/api/lab/lock-test", headers=AUTH, json=said).status_code == 204
    assert client.post("/api/lab/lock-test", json=said).status_code in (401, 403)
    pc = client.get("/api/devices").json()["devices"][1]
    assert pc["can_lock_test"] and pc["lock_test"]["lines"] == said["lines"] and pc["lock_test"]["done"]
    with session_scope() as s:
        assert s.query(LabSample).count() == before


def test_it_refuses_in_words(client, monkeypatch):
    assert "isn't connected" in _press(client).json()["detail"]
    _ask(client)
    assert "too old" in _press(client).json()["detail"]
    _ask(client, can_lock_test=True)
    monkeypatch.setattr(routes_devices, "_quiet", lambda config: False)
    refused = _press(client)
    assert refused.status_code == 422 and "running, queued or due" in refused.json()["detail"]


def test_an_ask_nobody_picked_up_is_dropped(client):
    _ask(client, can_lock_test=True)
    _press(client)
    lock_test._asked["PC"] = datetime.now(timezone.utc) - timedelta(minutes=2)
    assert not _ask(client, can_lock_test=True)["lock_test"]


def test_a_changed_page_setting_reaches_the_pc(client):
    from pathbrain.config_store import DEFAULT_CONFIG
    from pathbrain.domain.lab import PageSettings

    assert DEFAULT_CONFIG["lab"]["pages"] == PageSettings().model_dump()
    client.put("/api/config", json={"lab": {"enabled": True, "pages": {"settle_ms": 4000}}})
    sent = _ask(client)["settings"]
    assert (sent["settle_ms"], sent["idle_seconds"]) == (4000, 300)


def test_a_pc_in_its_lock_test_shows_as_busy_and_gets_no_turn(client):
    """It makes no check-ins meanwhile, for longer than a connected PC may be silent."""
    client.put("/api/config", json={"lab": {"enabled": True}})
    _ask(client, can_lock_test=True, idle="locked")
    _press(client)
    assert desktop.ready()
    _ask(client, can_lock_test=True, idle="locked")
    assert not desktop.ready()

    def state():
        later = datetime.now(timezone.utc) + timedelta(seconds=desktop.PRESENT_S + 60)
        return [s for _seen, s, _round, _skew in desktop.connected(later)]

    assert state() == ["measuring"]
    said = {"device": "PC", "at": datetime.now(timezone.utc).isoformat(), "lines": ["x"], "done": False}
    client.post("/api/lab/lock-test", headers=AUTH, json=said)
    assert state() == ["measuring"]
    client.post("/api/lab/lock-test", headers=AUTH, json={**said, "done": True})
    assert state() == ["gone"]
