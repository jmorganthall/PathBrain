"""What a PC-only race turn (`pc_leg`) costs the firewall: nothing beyond the switch it already
made. Counted on `FaultyProvider` through the real apply path, with and without the NAS's pass."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

import pathbrain.api.routes_settings as rs
import pathbrain.session_runtime as rt
from pathbrain import desktop, pc_leg, verdict
from pathbrain import duel as duel_mod
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.verdict import Verdict
from pathbrain.models import Duel, DuelStatus, LabSample, Run, RunStatus
from pathbrain.providers import mock as mock_mod
from pathbrain.session_runtime import ResilientProvider
from pathbrain.settings_profile import fingerprint, normalize
from tests.faults import FaultyProvider
from tests.test_duel import _no_settle, _wait_finish
from tests.test_lab import _rec
from tests.test_pc_order import _own_data  # noqa: F401 — autouse: owns the lab's windows and the crown


@pytest.fixture()
def rig(monkeypatch):
    """The real ring on a fault-injecting firewall. ``turns`` are the profiles the PC measured."""
    mock_mod._OVERRIDES.clear()
    fw = FaultyProvider()
    home = normalize(fw.discover())
    rival = [{**p, "quantum": 3000} if i == 0 else p for i, p in enumerate(home)]
    fw.home, fw.rival, fw.turns, fw.during = fingerprint(home), fingerprint(rival), [], lambda n: None
    for mod in (duel_mod, pc_leg):
        monkeypatch.setattr(mod, "get_provider", lambda: ResilientProvider(fw))
    monkeypatch.setattr(rt, "FIREWALL_BACKOFF_S", (0.0, 0.0))
    field = [{"fingerprint": fp, "label": fp, "name": fp, "overall": o, "iterations": 50, "settings": s}
             for fp, o, s in ((fw.home, 90.0, home), (fw.rival, 50.0, rival))]
    monkeypatch.setattr(rs, "compute_profiles", lambda session, **_: {"best_fingerprint": fw.home, "profiles": field})
    monkeypatch.setattr(rs, "_compute_heirs", lambda result, session, live=None: {"items": []})
    _no_settle()

    def turn(run_id, *_a, **_kw):
        live = fw.home if int(mock_mod._OVERRIDES.get("quantum", home[0]["quantum"])) != 3000 else fw.rival
        fw.turns.append(live)
        n = len(fw.turns)
        if n > 60:
            duel_mod.cancel()
        with session_scope() as s:
            slow = 0 if live == fw.home else 100
            s.add(LabSample(run_id=run_id, device="pc", seq=0, record=_rec(
                fcp=400 + slow + n, lcp=800 + slow + n, at=datetime.now(timezone.utc))))
        fw.during(n)
        return "measured"

    def nas_run(*, on_created, **_kw):
        with session_scope() as s:
            run = Run(label="nas", status=RunStatus.COMPLETE, started_at=datetime.now(timezone.utc),
                      settings=normalize(fw.discover()))
            run.settings_fingerprint = fingerprint(run.settings)
            s.add(run)
            s.flush()
            run_id = run.id
        on_created(run_id)
        turn(run_id)
        with session_scope() as s:
            s.get_one(Run, run_id).finished_at = datetime.now(timezone.utc)
        return run_id, True, 1

    monkeypatch.setattr(desktop, "give_turn", turn)
    monkeypatch.setattr(duel_mod, "run_chunk", nas_run)
    monkeypatch.setattr(duel_mod, "_round_reading", lambda *_a: (50.0, None))
    desktop.reset()
    desktop.check_in(device="pc", idle="idle", measuring=None, version="1", clock=None)

    def race(passes: int = 0) -> Duel:
        with session_scope() as s:
            verdict.record(s, Verdict(fingerprint=fw.home, source="lab", policy="lab", detail="x"))
            save_config(s, {"lab": {"enabled": True}, "duel": {"nas_iterations_with_pc": passes}})
        return _wait_finish(duel_mod.start(duration_minutes=10), timeout=60)

    fw.race = race
    yield fw
    desktop.reset()
    mock_mod._OVERRIDES.clear()
    with session_scope() as s:
        s.query(LabSample).filter(LabSample.device == "pc").delete()
        save_config(s, {"lab": {"enabled": False}, "duel": {"nas_iterations_with_pc": 0}})


def _writes(fw: FaultyProvider) -> int:
    return sum(c in ("apply", "apply_many", "reconfigure", "set_pipe_enabled") for c in fw.calls)


def _switches(fw: FaultyProvider) -> int:
    """Profile changes the turns needed, from the live settings and back to them."""
    path = [fw.home, *fw.turns, fw.home]
    return sum(a != b for a, b in zip(path, path[1:]))


@pytest.mark.parametrize("passes", [1, 0])
def test_a_turn_costs_the_same_writes_with_or_without_the_nas_pass(rig, passes):
    d = rig.race(passes)
    assert d.status == DuelStatus.COMPLETE and len(rig.turns) >= 8
    assert _writes(rig) == rig.reconfigures == _switches(rig)
    assert fingerprint(normalize(rig.discover())) == rig.home


def test_a_write_that_times_out_during_the_race_is_not_sent_again(rig):
    rig.during = lambda n: rig.fail_next("timeout") if n == 3 else None
    d = rig.race()
    assert d.status == DuelStatus.COMPLETE and len(rig.turns) >= 8
    # The faulted write never landed, and the turn it was for is missing from the turns.
    assert _writes(rig) == rig.reconfigures + 1
    assert fingerprint(normalize(rig.discover())) == rig.home


def test_a_firewall_that_reboots_during_a_turn_costs_that_turn_only(rig):
    rig.during = lambda n: rig.dark(3) if n == 3 else None  # the re-read's three tries
    d = rig.race()
    with session_scope() as s:
        lost = [r for r in s.query(Run).filter(Run.id.in_(d.run_ids)) if r.status == RunStatus.FAILED]
        assert len(lost) == 1 and "dropped" in lost[0].error
    assert d.status == DuelStatus.COMPLETE and d.matchups[0]["pc"]["result"] == "behind"
    assert fingerprint(normalize(rig.discover())) == rig.home


def test_a_firewall_that_cannot_be_read_before_a_turn_measures_nothing(rig):
    rig.dark(3)
    run_id, ended = pc_leg.measure("x", "x", None, job_group="duel-1", on_created=lambda _id: None)
    with session_scope() as s:
        run = s.get(Run, run_id)
        assert ended == "failed" and run.status == RunStatus.FAILED and "could not be read" in run.error
    assert not rig.turns and _writes(rig) == 0
