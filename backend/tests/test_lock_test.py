"""Test while locked: started in the extension's Settings. PathBrain only hears that the PC is busy."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import desktop
from pathbrain.config import get_settings

AUTH = {"Authorization": "Bearer lock-test-token"}


@pytest.fixture(autouse=True)
def _clean(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr("lock-test-token"))
    desktop.reset()
    yield
    client.post("/api/config/reset")
    desktop.reset()


def _ask(client, **more):
    return client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "active", **more}).json()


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
    _ask(client, idle="locked")
    assert desktop.ready()
    said = {"device": "PC", "at": datetime.now(timezone.utc).isoformat(), "lines": ["Lock this computer now"], "done": False}
    assert client.post("/api/lab/lock-test", json=said).status_code in (401, 403)
    assert client.post("/api/lab/lock-test", headers=AUTH, json=said).status_code == 204
    assert not desktop.ready()
    pc = client.get("/api/devices").json()["devices"][1]
    assert pc["state"] == "measuring" and pc["seconds_left"] is None and "lock_test" not in pc

    def state():
        later = datetime.now(timezone.utc) + timedelta(seconds=desktop.PRESENT_S + 60)
        return [s for _seen, s, _round, _skew in desktop.connected(later)]

    assert state() == ["measuring"]
    client.post("/api/lab/lock-test", headers=AUTH, json={**said, "done": True})
    assert state() == ["gone"]
