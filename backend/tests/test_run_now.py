"""Run now (`run_now`): the desktop starts an ordinary duel session, never disturbs one it
didn't start, and its session can't outlive the desktop or cost the night."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import desktop, duel, extension_package, job_queue, run_now
from pathbrain.config import get_settings
from pathbrain.config_store import get_config, save_config
from pathbrain.database import session_scope
from pathbrain.models import Duel, DuelStatus

TOKEN = "run-now-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def ring(monkeypatch):
    """A duel engine that only remembers what it was asked."""
    calls = {"start": [], "cancel": 0}
    state = {"active": False, "id": None, "cancel": False, "thread": None, "run_id": None}
    monkeypatch.setattr(duel, "_state", state)

    def begin(minutes=None, *, trigger="manual", **kw):
        calls["start"].append((minutes, trigger, {k: v for k, v in kw.items() if v is not None}))
        with session_scope() as s:
            d = Duel(status=DuelStatus.RUNNING, duration_s=minutes * 60, trigger=trigger)
            s.add(d)
            s.flush()
            state.update(active=True, id=d.id, cancel=False)
        return state["id"]

    def cancel():
        calls["cancel"] += 1
        state["cancel"] = True
        return True

    monkeypatch.setattr(duel, "start", begin)
    monkeypatch.setattr(duel, "cancel", cancel)
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))
    job_queue._reset_for_tests()
    job_queue.register_engines()
    run_now.reset()
    desktop.reset()
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True}, "duel": {"enabled": False, "continuous": False}})
    calls["begin"], calls["state"] = begin, state
    yield calls
    job_queue._reset_for_tests()
    run_now.reset()
    desktop.reset()
    with session_scope() as s:
        s.query(Duel).delete()
        save_config(s, {"lab": {"enabled": False}, "duel": {"enabled": False}})


def _cfg():
    with session_scope() as s:
        return get_config(s)


def test_a_press_starts_an_ordinary_session_once_and_stop_ends_it(client, ring):
    assert client.post("/api/lab/run-now").status_code == 401
    body = client.post("/api/lab/run-now", headers=AUTH).json()
    assert body["state"] == "running" and body["queued"] is False
    assert ring["start"] == [(run_now.MAX_MINUTES, "pc", {})], "nothing but a length and who asked"
    assert client.post("/api/lab/run-now", headers=AUTH).json()["state"] == "running"
    assert len(ring["start"]) == 1
    asking = client.get("/api/lab/window", headers=AUTH, params={"idle": "run_now"}).json()
    assert asking["run_now"] == "running" and desktop.ready()
    assert client.get("/api/lab/window", headers=AUTH, params={"idle": "idle"}).json()["run_now"] is None
    assert client.post("/api/lab/run-now/stop", headers=AUTH).json()["state"] == "ended"
    assert ring["cancel"] == 1
    assert client.get("/api/lab/window", headers=AUTH, params={"idle": "run_now"}).json()["run_now"] == "ended"


def test_a_session_it_only_joined_is_never_stopped(ring):
    ring["begin"](120, trigger="scheduled")
    assert run_now.start(_cfg()).state == "joined"
    later = datetime.now(timezone.utc) + timedelta(hours=9)
    assert run_now.watch(later) is False
    run_now.stop()
    assert ring["cancel"] == 0 and len(ring["start"]) == 1


def test_the_night_keeps_its_window(monkeypatch, ring):
    with session_scope() as s:
        save_config(s, {"duel": {"enabled": True, "hour": 23, "minute": 0}})
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(run_now, "next_daily", lambda *a: now + timedelta(minutes=100))
    assert run_now.start(_cfg(), now=now).state == "running"
    assert ring["start"][0][0] == 90
    run_now.asked(now + timedelta(minutes=89))
    assert run_now.watch(now + timedelta(minutes=89)) is False
    assert run_now.watch(now + timedelta(minutes=90)) is True and ring["cancel"] == 1

    ring["state"].update(active=False)
    monkeypatch.setattr(run_now, "next_daily", lambda *a: now + timedelta(minutes=25))
    refused = run_now.start(_cfg(), now=now)
    assert refused.state == "refused" and len(ring["start"]) == 1


def test_a_silent_desktop_ends_its_session_but_a_long_round_does_not(ring):
    run_now.start(_cfg())
    now = datetime.now(timezone.utc)
    assert run_now.watch(now + timedelta(seconds=desktop.ROUND_S)) is False
    assert run_now.watch(now + timedelta(seconds=run_now.SILENT_S + 5)) is True
    assert ring["cancel"] == 1


def test_a_session_resumed_after_a_restart_waits_for_the_desktop_first(ring):
    ring["begin"](60, trigger="pc")
    now = datetime.now(timezone.utc)
    assert run_now.watch(now) is False
    assert run_now.watch(now + timedelta(seconds=run_now.SILENT_S + 5)) is True


def test_a_queued_press_waits_and_can_be_dropped(monkeypatch, ring):
    monkeypatch.setattr(job_queue.coordinator, "busy", lambda: True)
    monkeypatch.setattr(job_queue, "_ensure_dispatcher", lambda: None)
    body = run_now.start(_cfg())
    assert body.state == "queued" and body.queued and run_now.phase() == "queued"
    run_now.stop()
    assert run_now.phase() == "ended" and not job_queue.pending() and not ring["start"]


def test_nothing_starts_while_the_pc_is_switched_off(ring):
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": False}})
    assert run_now.start(_cfg()).state == "refused" and not ring["start"]


def test_the_download_is_this_builds_extension_with_the_address_and_no_token(client, ring):
    r = client.get("/api/lab/extension.zip", headers={"Host": "192.168.2.6:8000"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = {n.removeprefix("pathbrain-extension/") for n in z.namelist()}
    assert {"manifest.json", "background.js", "popup.html", "lib/lab.js", "start-lab-browser.cmd"} <= names
    assert not any(n.startswith("test/") for n in names)
    assert json.loads(z.read("pathbrain-extension/pathbrain.json")) == {"server": "http://192.168.2.6:8000"}
    assert not any(TOKEN.encode() in z.read(n) for n in z.namelist())
    shipped = json.loads(z.read("pathbrain-extension/manifest.json"))["version"]
    assert client.get("/api/lab/status").json()["extension_version"] == shipped == extension_package.version()
