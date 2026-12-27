"""The staggered-loading experiment (`stagger_trial`): each profile both ways with no switch between,
nothing it measures can count for a profile, and the live settings go back whatever happens."""
from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest
from pydantic import SecretStr

from pathbrain import coordinator, desktop, lab, matchmaking, stagger_trial, test_queue
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.models import AppConfig, LabPair, LabSample, Run, RunStatus
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT, normalize

from tests.test_allday import _quantum, _until, rig  # noqa: F401 — the fixture
from tests.test_desktop import AUTH, TOKEN


def _check_in(can_wait=True):
    desktop.check_in(device="PC", idle="idle", measuring=None, version="0.9.0", clock=None, can_force=True, can_wait=can_wait)


@pytest.fixture()
def trial(rig, monkeypatch):  # noqa: F811
    """Pages load 30 ms slower staggered. SQM off is 10 ms slower one at a time, and 50 staggered."""
    def clean(s):
        s.query(AppConfig).filter(AppConfig.key == stagger_trial.KEY).delete()
        save_config(s, {"allday": {"enabled": False}})

    with session_scope() as s:
        clean(s)
    monkeypatch.setattr(stagger_trial, "_profiles", lambda session, home: [SQM_OFF_FINGERPRINT, rig.home, rig.rival])
    rig.baseline, rig.turns = normalize(rig.discover()), []

    def turn(run_id, cfg, *, stopped, beat, stagger_ms=None, **_kw):
        with session_scope() as s:
            fp = s.get(Run, run_id).settings_fingerprint
        rig.turns.append((fp, stagger_ms))
        got = rig.on_leg(len(rig.turns))
        if got == "wait":
            _until(stopped)
            return "stopped"
        if got == "measured":
            ms = 500 + (30 if stagger_ms else 0) + ((50 if stagger_ms else 10) if fp == SQM_OFF_FINGERPRINT else 0)
            with session_scope() as s:
                for i, site in enumerate(("wikipedia.org", "reddit.com")):
                    s.add(LabSample(run_id=run_id, device="PC", seq=i, record=LabRecord(
                        v=2, host=site, recorded_at=datetime.now(timezone.utc).isoformat(), fcp_ms=ms, lcp_ms=ms + 400)))
        return got

    monkeypatch.setattr(desktop, "give_turn", turn)
    _check_in()
    yield rig
    test_queue.halt(stagger_trial.NAME, "test over")
    _until(lambda: not test_queue.active())
    with session_scope() as s:
        clean(s)


def _go(rig):  # noqa: F811
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    assert normalize(rig.discover()) == rig.baseline and coordinator.owner() is None


def _start(client):
    got = client.post("/api/stagger-trial", params={"device": "PC"})
    assert got.status_code == 200, got.text
    return got.json()


def test_every_profile_both_ways_and_the_first_way_swaps(client, trial, monkeypatch):
    monkeypatch.setattr(stagger_trial, "ROUNDS", 2)
    assert _start(client)["state"] == "waiting"
    _go(trial)
    off, home, rival, ms = SQM_OFF_FINGERPRINT, trial.home, trial.rival, stagger_trial.STAGGER_MS
    assert trial.turns == [(off, None), (off, ms), (home, None), (home, ms), (rival, None), (rival, ms),
                           (home, ms), (home, None), (rival, ms), (rival, None), (off, ms), (off, None)]
    assert trial.reconfigures == 12  # switches between profiles, and none between the two ways
    got = client.get("/api/stagger-trial").json()
    assert (got["state"], len(got["trial"]["pairs"]), got["pairs_planned"]) == ("done", 6, 6)
    assert got["loads"] == [{"staggered": w, "loads": 12, "usable": 12} for w in (False, True)]
    paint = [s for s in got["sites"] if s["measure"] == "first_paint"]
    assert [(s["site"], s["pairs"], s["slower_staggered"], s["scatter_staggered"]) for s in paint] == [
        ("reddit.com", 6, 30, 0), ("wikipedia.org", 6, 30, 0)]
    assert {(p["fingerprint"], p["one_at_a_time"], p["staggered"]) for p in got["profiles"]
            if p["measure"] == "first_paint"} == {(home, -10, -50), (rival, -10, -50)}


def test_nothing_it_measures_counts_for_a_profile_or_a_winner(client, trial, monkeypatch):
    monkeypatch.setattr(stagger_trial, "ROUNDS", 1)
    with session_scope() as s:
        before = lab.summary(s).model_dump(), len(matchmaking.standings(s))
    _start(client)
    _go(trial)
    with session_scope() as s:
        runs = s.query(Run).filter(Run.status == RunStatus.STAGGER_TRIAL).all()
        assert len(runs) >= 6 and s.query(LabPair).count() == 0
        assert (lab.summary(s).model_dump()["rows"], len(matchmaking.standings(s))) == (before[0]["rows"], before[1])
        sample = s.query(LabSample).filter(LabSample.run_id == runs[-1].id).first()
        assert lab.why_not_counted(sample.record, runs[-1], runs[-1].settings_fingerprint) == "an experiment with how pages are loaded"


def test_a_pair_cut_short_is_measured_again_whole(client, trial, monkeypatch):
    monkeypatch.setattr(stagger_trial, "ROUNDS", 1)
    trial.on_leg = lambda n: "timed_out" if n == 4 else "measured"
    _start(client)
    _go(trial)
    got = client.get("/api/stagger-trial").json()
    assert (got["state"], len(got["trial"]["pairs"]), got["says"]) == ("waiting", 1, "The PC took too long.")
    _go(trial)
    assert trial.turns[4:6] == trial.turns[2:4]
    assert client.get("/api/stagger-trial").json()["state"] == "done"


def test_stopping_puts_the_settings_back(client, trial):
    trial.on_leg = lambda n: "wait" if n == 5 else "measured"  # on the rival
    _start(client)
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: len(trial.turns) == 5)
    assert _quantum() == 3000
    assert client.post("/api/stagger-trial/stop").json()["state"] == "done"
    _until(lambda: not test_queue.active())
    assert normalize(trial.discover()) == trial.baseline and coordinator.owner() is None


def test_it_needs_an_extension_that_can(client, trial):
    desktop.reset()
    _check_in(can_wait=False)
    got = client.post("/api/stagger-trial", params={"device": "PC"})
    assert got.status_code == 422 and "0.9.0" in got.json()["detail"]
    _check_in()
    assert client.post("/api/stagger-trial", params={"device": "Other"}).status_code == 422
    _start(client)
    assert client.post("/api/stagger-trial", params={"device": "PC"}).status_code == 422


def test_the_work_the_extension_gets_says_how_far_apart(client, trial, monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))
    monkeypatch.setattr(desktop, "give_turn", trial.give_turn)
    with session_scope() as s:
        run = Run(label="x", status=RunStatus.RUNNING, settings=trial.baseline, settings_fingerprint=trial.home,
                  started_at=datetime.now(timezone.utc))
        s.add(run)
        s.flush()
        run_id, cfg = run.id, lab.lab_config({"lab": {"enabled": True, "device": "PC"}})
    over = threading.Event()
    t = threading.Thread(target=lambda: desktop.give_turn(run_id, cfg, stagger_ms=2000, stopped=over.is_set, beat=lambda: None))
    t.start()
    try:
        _until(lambda: desktop.is_next("PC", None))
        got = client.get("/api/lab/window", headers=AUTH, params={"device": "PC", "idle": "idle", "version": "0.9.0", "can_wait": True})
        assert got.json()["stagger_ms"] == 2000, got.text
    finally:
        over.set()
        t.join()
        with session_scope() as s:
            s.get_one(Run, run_id).status = RunStatus.FAILED
