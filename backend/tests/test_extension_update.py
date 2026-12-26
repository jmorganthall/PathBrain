"""The extension can update itself from PathBrain: offered only when nothing is measured, only forwards."""
from __future__ import annotations

import json

import pytest
from pydantic import SecretStr

from pathbrain import coordinator, desktop, duel, extension_package, job_queue, run_now
from pathbrain.config import get_settings
from pathbrain.database import session_scope
from pathbrain.config_store import save_config

AUTH = {"Authorization": "Bearer update-token-55"}


@pytest.fixture(autouse=True)
def lab(client, monkeypatch):
    desktop.reset()
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr("update-token-55"))
    monkeypatch.setattr(coordinator, "busy", lambda: False)
    monkeypatch.setattr(job_queue, "pending", lambda: [])
    monkeypatch.setattr(duel, "active", lambda: False)
    monkeypatch.setattr(get_settings(), "git_sha", "a" * 40)
    monkeypatch.setattr(run_now, "minutes_to_nightly", lambda *_: None)
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True}})
    yield
    desktop.reset()


def _offer(client, version, **more):
    r = client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "active", "version": version, **more})
    assert r.status_code == 200, r.text
    return r.json()["extension_update"]


def test_only_a_later_version_is_offered(client, monkeypatch):
    monkeypatch.setattr(extension_package, "version", lambda: "0.10.0")
    assert _offer(client, "0.9.9") == "0.10.0"
    assert _offer(client, "0.10.0") is None
    assert _offer(client, "0.11.0") is None  # PathBrain was rolled back: the PC keeps what it has
    assert _offer(client, "odd") is None


@pytest.mark.parametrize("what", ["busy", "pending", "active"])
def test_nothing_is_offered_or_handed_out_during_a_test(client, monkeypatch, what):
    monkeypatch.setattr(extension_package, "version", lambda: "99.0.0")
    monkeypatch.setattr({"busy": coordinator, "pending": job_queue, "active": duel}[what], what, lambda: [1])
    assert _offer(client, "0.9.0") is None
    assert client.get("/api/lab/extension/files", headers=AUTH).status_code == 409


def test_nothing_changes_just_before_the_nightly_session(client, monkeypatch):
    monkeypatch.setattr(extension_package, "version", lambda: "99.0.0")
    for left, offered in ((31, "99.0.0"), (30, None), (0, None), (None, "99.0.0")):
        monkeypatch.setattr(run_now, "minutes_to_nightly", lambda *_: left)
        assert _offer(client, "0.7.3") == offered
        assert client.get("/api/lab/extension/files", headers=AUTH).status_code == (200 if offered else 409)


def test_the_files_are_this_builds_extension_with_its_commit(client):
    assert client.get("/api/lab/extension/files").status_code == 401
    r = client.get("/api/lab/extension/files", headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    files = {f["path"]: f for f in body["files"]}
    assert {"manifest.json", "background.js", "lib/update.js", "options.html"} <= files.keys()
    assert not any(p.startswith("test/") or p.endswith(".cmd") or p == "pathbrain.json" for p in files)
    assert body["version"] == json.loads(files["manifest.json"]["text"])["version"] == extension_package.version()
    for path, f in files.items():
        assert f["text"].encode() == (extension_package.SOURCE / path).read_bytes()
    assert body["commit"] == "a" * 40


def test_a_build_with_no_published_commit_offers_nothing(client, monkeypatch):
    """The extension could not check it against GitHub, so it would only be refused."""
    monkeypatch.setattr(extension_package, "version", lambda: "99.0.0")
    monkeypatch.setattr(get_settings(), "git_sha", "")
    assert _offer(client, "0.7.3") is None
    assert client.get("/api/lab/extension/files", headers=AUTH).status_code == 404


def test_the_devices_page_knows_whether_a_pc_updates_itself(client):
    _offer(client, "0.9.0", updates="ask")
    _offer(client, "0.7.1", device="Old")
    pcs = {d["name"]: d["updates"] for d in client.get("/api/devices").json()["devices"]}
    assert pcs["PC"] == "ask" and pcs["Old"] is None
