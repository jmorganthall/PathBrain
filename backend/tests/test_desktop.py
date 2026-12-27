"""The test desktop's turn in a run (`desktop`): a ready desktop holds the run open until its
round is in; an absent or busy one costs nothing; and the dashboard can say which it is."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import SecretStr

from pathbrain import coordinator, desktop, lab, runner
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabBatch, LabConfig
from pathbrain.models import LabSample, Run, RunStatus

TOKEN = "desktop-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ON = LabConfig(enabled=True)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))
    with session_scope() as s:
        s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
        s.commit()
    desktop.reset()
    yield
    desktop.reset()
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": False}})


def _ask(idle="idle", measuring=None, at=None):
    desktop.check_in(device="PC", idle=idle, measuring=measuring, version="1", clock=None, now=at)


def _state(cfg=ON, token_set=True):
    return desktop.status(cfg, token_set=token_set).state


def test_no_desktop_or_a_busy_one_costs_a_run_nothing():
    for prepare in (lambda: None, lambda: _ask("active"),
                    lambda: _ask(at=datetime.now(timezone.utc) - timedelta(minutes=5))):
        desktop.reset()
        prepare()
        t = time.monotonic()
        assert desktop.give_turn(1, ON) == "not_ready"
        assert time.monotonic() - t < 0.2
    _ask()
    assert desktop.give_turn(1, LabConfig(enabled=False)) == "off"


def test_the_run_waits_for_the_round_and_every_wait_ends(monkeypatch):
    _ask()
    out = []
    th = threading.Thread(target=lambda: out.append(desktop.give_turn(5, ON, poll_s=0.01)))
    th.start()
    time.sleep(0.05)
    assert desktop.turn_run_id() == 5
    _ask(measuring=5)
    assert _state() == "measuring"
    desktop.round_stored(4, 10, 10, "PC")  # another run's round ends nothing
    assert th.is_alive()
    desktop.round_stored(5, 10, 10, "PC")
    th.join(2)
    assert out == ["measured"] and desktop.turn_run_id() is None

    monkeypatch.setattr(desktop, "START_S", 0.05)
    assert desktop.give_turn(6, ON, poll_s=0.01) == "not_started"
    monkeypatch.setattr(desktop, "ROUND_S", 0.05)
    assert desktop.give_turn(7, ON, beat=lambda: _ask(measuring=7), poll_s=0.01) == "timed_out"
    assert desktop.give_turn(8, ON, stopped=lambda: True) == "stopped"
    assert desktop.turn_run_id() is None


def test_a_pc_that_goes_silent_mid_round_is_given_up_on_long_before_the_round_limit(monkeypatch):
    """Run 47565: one page stopped answering, and the run held its profile for the full 5 minutes."""
    monkeypatch.setattr(desktop, "SILENT_S", 0.3)

    def says(page, times):
        left = iter(range(times))

        def beat():
            if next(left, None) is not None:
                desktop.check_in(device="PC", idle="idle", measuring=9, version="1", clock=None, page=page, pages=15)
        return beat
    _ask()
    t = time.monotonic()
    assert desktop.give_turn(9, ON, beat=says(3, 1), poll_s=0.01) == "timed_out"
    assert time.monotonic() - t < 5
    _ask()
    t = time.monotonic()
    desktop.give_turn(9, ON, beat=says(3, 60), stopped=lambda: time.monotonic() - t > 0.6, poll_s=0.01)
    assert time.monotonic() - t > 0.6, "one that keeps saying how far it is keeps its turn"
    _ask()  # an extension before 0.8.2 never says how far it is, so silence means nothing
    t = time.monotonic()
    assert desktop.give_turn(9, ON, beat=lambda: _ask(measuring=9), stopped=lambda: time.monotonic() - t > 0.6,
                             poll_s=0.01) == "stopped"


def test_the_status_says_what_the_desktop_is_doing(client):
    assert _state(token_set=False) == "no_token"
    assert _state(LabConfig()) == "off"
    assert _state() == "never_seen"
    _ask(at=datetime.now(timezone.utc) - timedelta(minutes=5))
    assert _state() == "gone"
    _ask("active")
    assert _state() == "in_use"
    assert desktop.status(LabConfig(enabled=True, decides_crown=True), token_set=True).decides_crown is True
    late = (datetime.now(timezone.utc) - timedelta(seconds=40)).isoformat()
    assert client.get("/api/lab/window", headers=AUTH,
                      params={"device": "JM-HPDT", "idle": "locked", "clock": late}).status_code == 200
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True}})
    body = client.get("/api/lab/status").json()
    assert body["state"] == "ready" and body["check_in"]["device"] == "JM-HPDT"
    assert body["clock_skewed"] is True and TOKEN not in json.dumps(body)


def test_a_refused_ask_is_not_a_check_in(client):
    client.get("/api/lab/window", params={"idle": "idle"})
    assert _state() == "never_seen"


def test_a_real_run_holds_its_profile_until_the_desktop_has_measured(client):
    """End to end over the API: the runner finishes its own iterations, opens the window, and
    completes only after the round, so every load falls inside the run and counts."""
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True, "sites": ["reddit.com"], "loads_per_site": 1}})
    run_id = runner.create_run("desktop turn", iterations=1,
                               config_overrides={p.name: {"skip": True} for p in runner.iter_plugins()})
    _ask()
    th = threading.Thread(target=runner.execute_run, args=(run_id,))
    th.start()
    window = {"open": False}
    deadline = time.monotonic() + 20
    while not window["open"] and time.monotonic() < deadline:
        window = client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "idle"}).json()
        time.sleep(0.05)
    assert window["open"] and window["window_id"] == run_id
    client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "idle", "measuring": run_id})
    now = datetime.now(timezone.utc).isoformat()
    rec = {"v": 1, "host": "www.reddit.com", "recorded_at": now, "fcp_ms": 100, "lcp_ms": 200}
    assert client.post("/api/lab/samples", headers=AUTH,
                       json={"window_id": run_id, "device": "PC", "records": [rec]}).status_code == 200
    th.join(20)
    with session_scope() as s:
        run = s.get(Run, run_id)
        assert run.status == RunStatus.COMPLETE, run.error
        assert [w.window_id for w in lab.window_readings(s, {run.settings_fingerprint})].count(run_id) == 1
    assert client.get("/api/lab/status").json()["last_round"]["loads"] == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_the_lab_accepts_exactly_what_the_extension_records():
    """The record the extension builds, not a hand-written copy: the two once disagreed on a
    field's name and the server would have refused every round."""
    root = Path(__file__).resolve().parents[2]
    js = ("const R=require('./extension/lib/record.js');console.log(JSON.stringify(R.buildRecord("
          "{url:'https://www.reddit.com/r/x?y',navigation:{type:'navigate',responseStart:50},fcp:100,lcp:200,"
          "shifts:[],longTasks:[{duration:120,startTime:10}]},['reddit.com'])))")
    rec = json.loads(subprocess.check_output(["node", "-e", js], cwd=root, text=True))
    batch = LabBatch(window_id=1, records=[rec])
    assert batch.records[0].long_tasks.blocking_ms == 70
    with session_scope() as s:
        run = Run(label="shape", status=RunStatus.COMPLETE)
        s.add(run)
        s.flush()
        s.add(LabSample(run_id=run.id, seq=0, record=batch.records[0]))
        s.commit()
        assert s.query(LabSample).filter_by(run_id=run.id).one().record.long_tasks.blocking_ms == 70


# ── Ready to start, and done, with no waiting about ───────────────────────────────────


def test_the_next_pc_asks_every_second_only_while_a_session_runs(client):
    """The firewall ready and nobody measuring yet is lost time, so the PC that goes next asks often."""
    def every(device="PC", idle="idle") -> int:
        return client.get("/api/lab/window", headers=AUTH, params={"device": device, "idle": idle}).json()[
            "settings"]["ask_every_ms"]

    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True, "device": "PC"}})
    try:
        assert every() == 5000  # nothing is running
        with coordinator.hold("a race"):
            assert every() == 1000
            assert every("Other PC") == 5000  # not its turn: it leaves the line and the NAS alone
            assert every(idle="active") == 5000  # someone is using it
            _ask()
            during = []
            desktop.give_turn(9, LabConfig(enabled=True, device="PC"),
                              beat=lambda: during.append(every()), stopped=lambda: bool(during), poll_s=0.01)
            assert during == [1000]  # the number it keeps through its round, for the ask after it
        assert every() == 5000
    finally:
        with session_scope() as s:
            save_config(s, {"lab": {"device": None}})


@pytest.mark.parametrize("ending, outcome", [
    (lambda: desktop.round_stored(5, 15, 15, "PC"), "measured"), (desktop.abandon_turn, "abandoned")])
def test_a_finished_round_frees_the_firewall_at_once(ending, outcome):
    _ask("run_now")
    timer = threading.Timer(0.1, ending)
    timer.start()
    t = time.monotonic()
    assert desktop.give_turn(5, ON, poll_s=30) == outcome
    assert time.monotonic() - t < 5  # not after the next poll


def test_the_window_says_how_much_of_the_pause_is_left(client):
    """Sent as a wait, not a clock time: the PC's clock may be wrong."""
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True, "sites": ["reddit.com"], "loads_per_site": 1}})
        run = Run(label="pause", status=RunStatus.RUNNING, settings_fingerprint="fp-pause", started_at=datetime.now(timezone.utc))
        s.add(run)
        s.flush()
        run_id = run.id
    ask = lambda: client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "idle", "can_wait": True}).json()  # noqa: E731
    ask()
    assert desktop.seen("PC").can_wait
    over = threading.Event()
    th = threading.Thread(target=desktop.give_turn, args=(run_id, LabConfig(enabled=True)),
                          kwargs={"ready_at": time.monotonic() + 0.8, "stopped": over.is_set, "poll_s": 0.01})
    th.start()
    try:
        deadline = time.monotonic() + 5
        while not (first := ask())["open"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert first["open"] and 200 < first["wait_ms"] <= 800
        time.sleep(0.9)
        assert ask()["wait_ms"] == 0
    finally:
        over.set()
        th.join(5)
        with session_scope() as s:
            s.get(Run, run_id).status = RunStatus.FAILED
