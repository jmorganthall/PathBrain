"""Connect this browser (`pc_keys`): a key per PC, made only for PathBrain's own extension."""
from __future__ import annotations

import logging

import pytest
from pydantic import SecretStr

from pathbrain import desktop, field_ingest
from pathbrain.config import get_settings
from pathbrain.database import session_scope
from pathbrain.models import PcKey

ORIGIN = {"Origin": sorted(field_ingest.allowed_origins())[0]}


@pytest.fixture(autouse=True)
def _fresh(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(""))

    def clean():
        desktop.reset()
        with session_scope() as s:
            s.query(PcKey).delete()
    clean()
    yield
    clean()


def _connect(client, device="PC-A", headers=ORIGIN, **more):
    return client.post("/api/lab/connect", json={"device": device, **more}, headers=headers)


def _window(client, token, device="PC-A"):
    return client.get("/api/lab/window", params={"device": device}, headers={"Authorization": f"Bearer {token}"})


def test_a_connected_browser_works_with_no_token_on_the_server(client):
    assert _window(client, "anything").status_code == 404
    r = _connect(client)
    assert r.status_code == 200, r.text
    assert _window(client, r.json()["token"]).status_code == 200
    assert _window(client, "anything").status_code == 403
    body = client.get("/api/devices").json()
    assert body["token_set"] is True
    assert [(d["name"], d["has_key"]) for d in body["devices"] if d["kind"] == "pc" and d["name"] == "PC-A"] == [("PC-A", True)]


@pytest.mark.parametrize("origin", [{}, {"Origin": "https://evil.example"}, {"Origin": "http://testserver"}, {"Origin": "null"}])
def test_no_website_can_get_a_key(client, origin):
    assert _connect(client, headers=origin).status_code == 403
    assert _window(client, "x").status_code == 404


def test_the_shared_token_keeps_working_beside_keys(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr("shared-token-1"))
    key = _connect(client).json()["token"]
    assert _window(client, "shared-token-1", "OLD").status_code == 200
    assert _window(client, key).status_code == 200


def test_a_name_in_use_is_refused_unless_it_is_the_same_pc(client):
    first = _connect(client).json()["token"]
    assert _connect(client).status_code == 409
    assert _window(client, first).status_code == 200  # the refusal changed nothing
    again = _connect(client, was="PC-A").json()["token"]
    assert _window(client, first).status_code == 403 and _window(client, again).status_code == 200
    assert _connect(client, same_pc=True).status_code == 200


def test_a_renamed_pc_leaves_no_key_behind(client):
    old = _connect(client).json()["token"]
    assert _connect(client, "PC-B", was="PC-A").status_code == 200
    assert _window(client, old).status_code == 403


def test_a_disconnected_or_renamed_pc_that_never_measured_leaves_the_list(client):
    names = lambda: {d["name"] for d in client.get("/api/devices").json()["devices"]}
    _window(client, _connect(client).json()["token"])
    _window(client, _connect(client, "PC-B", was="PC-A").json()["token"], "PC-B")
    assert "PC-A" not in names() and "PC-B" in names()
    client.post("/api/devices/disconnect", json={"device": "PC-B"})
    assert "PC-B" not in names()


def test_disconnecting_takes_the_key_back(client):
    key, other = _connect(client).json()["token"], _connect(client, "PC-B").json()["token"]
    assert client.post("/api/devices/disconnect", json={"device": "PC-A"}).status_code == 204
    assert _window(client, key).status_code == 403 and _window(client, other, "PC-B").status_code == 200


def test_the_key_is_never_stored_or_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    key = _connect(client).json()["token"]
    with session_scope() as s:
        assert key not in str([(k.device, k.key_hash) for k in s.query(PcKey)])
    assert key not in caplog.text


def test_a_blank_name_is_refused(client):
    assert _connect(client, "  ").status_code == 422
