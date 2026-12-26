"""The tools that overlap the duels ship frozen: no new session, by any door, and one switch
turns each back on. Stored results stay readable and an interrupted session is still restored."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from typing import get_args

import pytest

from pathbrain import (
    baseline_test, challenger, coordinator, experiment, frozen, job_queue, profile_test,
    publish_followthrough, refresh, schedule, scheduler, sweep,
)
from pathbrain.config_store import CONFIG_KEY, get_config, save_config
from pathbrain.database import session_scope
from pathbrain.domain.frozen import FrozenKind, FrozenTools
from pathbrain.models import (
    AppConfig, Experiment, ExperimentStatus, ProfileTest, ProfileTestStatus, QueuedJob,
)

from .faults import FaultyProvider

pytestmark = pytest.mark.shipped_freeze

START_ROUTES = [
    ("sweep", "/api/sweep", {"spec": {"quantum": [1000, 2000]}, "iterations": 1}),
    ("sweep", "/api/sweep/1/apply-best", None),
    ("baseline_test", "/api/baseline/test", {"iterations": 1, "settle_seconds": 0}),
    ("race", "/api/settings/race", {"time_budget_minutes": 1}),
    ("refresh", "/api/settings/refresh", {"iterations": 1}),
    ("profile_test", "/api/settings/test-profile", {"fingerprint": "abc"}),
    ("profile_test", "/api/settings/test-settings", {"settings": {"quantum": 6000}, "iterations": 1}),
    ("explore", "/api/explore/test", {"settings": {"quantum": 6000}, "iterations": 1}),
    ("explore", "/api/explore/test-batch", {"count": 1, "iterations": 1}),
]

ENGINE_STARTS = [
    lambda: sweep.start({"quantum": [1000]}, 1, 0.0, True, None),
    lambda: challenger.start(60),
    lambda: refresh.start(1),
    lambda: baseline_test.start(1, 0),
    lambda: profile_test.start("abc", [], "x", 1),
]


@pytest.fixture(autouse=True)
def _stored_config_untouched():
    """Put the stored config back exactly, so the other files' tests see their own switches."""
    with session_scope() as session:
        row = session.get(AppConfig, CONFIG_KEY)
        before = copy.deepcopy(row.value) if row is not None else None
        if row is not None and "frozen_tools" in row.value:
            row.value = {k: v for k, v in row.value.items() if k != "frozen_tools"}
    yield
    with session_scope() as session:
        row = session.get(AppConfig, CONFIG_KEY)
        if row is not None and before is None:
            session.delete(row)
        elif row is not None:
            row.value = before


def _set(**switches) -> None:
    with session_scope() as session:
        save_config(session, {"frozen_tools": switches})


def test_every_switch_ships_on_and_every_tool_is_listed(client):
    assert set(FrozenTools.model_fields) == set(get_args(FrozenKind)) == set(frozen.LABELS)
    tools = client.get("/api/config/frozen").json()["tools"]
    assert {t["kind"] for t in tools} == set(FrozenTools.model_fields)
    assert all(t["frozen"] for t in tools)


@pytest.mark.parametrize("kind,path,body", START_ROUTES, ids=[r[1] for r in START_ROUTES])
def test_a_frozen_start_is_refused_with_the_reason(client, kind, path, body):
    resp = client.post(path, json=body)
    assert resp.status_code == 423, resp.text
    assert resp.json()["detail"] == frozen.reason(kind)


@pytest.mark.parametrize("start", ENGINE_STARTS)
def test_no_engine_starts_around_the_route(start):
    with pytest.raises(frozen.ToolFrozen):
        start()


def test_a_frozen_start_never_touches_the_firewall(monkeypatch):
    """Measured on the fault-injecting provider: no read, no write, no reload."""
    provider = FaultyProvider()
    provider.dark(10_000)  # any call at all would raise something other than ToolFrozen
    for engine in (sweep, challenger, refresh, baseline_test, profile_test):
        monkeypatch.setattr(engine, "get_provider", lambda: provider)
    for start in ENGINE_STARTS:
        with pytest.raises(frozen.ToolFrozen):
            start()
    assert provider.reconfigures == 0
    assert provider.calls == []


def test_a_busy_pipeline_does_not_queue_a_frozen_job():
    with coordinator.hold("duel#1"), pytest.raises(frozen.ToolFrozen):
        job_queue.submit("sweep", "x", spec={"spec": {}, "iterations": 1})
    assert not [t for t in job_queue.pending() if t["kind"] == "sweep"]


def test_the_duels_and_test_current_are_never_frozen():
    assert not frozen.is_frozen("duel")
    assert not frozen.is_frozen("current_test")


def test_work_queued_before_the_freeze_is_closed_with_the_reason():
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        job = QueuedJob(kind="sweep", label="old", spec={}, submitted_at=now, state="pending")
        test = ProfileTest(status=ProfileTestStatus.PENDING, fingerprint="abc", target_label="old",
                           iterations=1, target=[])
        session.add_all([job, test])
        session.flush()
        job_id, test_id = job.id, test.id
    job_queue.restore()
    assert profile_test.resume_queued() == 0
    with session_scope() as session:
        assert session.get(QueuedJob, job_id).state == "expired"
        assert "frozen" in session.get(QueuedJob, job_id).error
        assert session.get(ProfileTest, test_id).status == ProfileTestStatus.CANCELLED
        assert "frozen" in session.get(ProfileTest, test_id).stage


def test_an_armed_nightly_baseline_does_not_fire_and_is_not_announced(monkeypatch):
    started = []
    monkeypatch.setattr(baseline_test, "start", lambda *a, **k: started.append(a))
    monkeypatch.setattr(scheduler, "_schedule_due", lambda *a: True)
    monkeypatch.setitem(scheduler._state, "baseline_last_date", None)
    with session_scope() as session:
        cfg = save_config(session, {"baseline_test": {"enabled": True}})
    assert scheduler._maybe_run_baseline() is False
    entry = next(e for e in schedule.upcoming(cfg) if e["kind"] == "baseline_test")
    assert entry["enabled"] is False
    _set(baseline_test=False)
    assert scheduler._maybe_run_baseline() is True
    assert started


def test_a_running_experiment_is_stopped_and_restored_not_stranded():
    with session_scope() as session:
        save_config(session, {"experiment": {"enabled": True, "candidates": [1000]}})
        exp = Experiment(status=ExperimentStatus.RUNNING, param="quantum", candidates=["1000"],
                         dry_run=True, baseline_value="1514", baseline_settings=[])
        session.add(exp)
        session.flush()
        exp_id = exp.id
    assert experiment.step() is True
    with session_scope() as session:
        assert session.get(Experiment, exp_id).status != ExperimentStatus.RUNNING
    assert experiment.step() is False  # armed, and still starts nothing


def test_a_publish_does_not_queue_a_frozen_refresh(monkeypatch):
    plan = {"version": "v", "iterations": 5, "needed": [{"fingerprint": "abc"}]}
    monkeypatch.setattr(publish_followthrough, "plan_prior_winners", lambda *a, **k: dict(plan))
    with session_scope() as session:
        out = publish_followthrough.queue_prior_winners(session)
    assert out["submitted"] is False
    assert out["reason"] == frozen.reason("refresh")


def test_one_switch_turns_a_tool_back_on(client):
    client.put("/api/config", json={"frozen_tools": {"sweep": False}})
    assert not frozen.is_frozen("sweep")
    assert frozen.is_frozen("race")
    # Explore measures through profile tests, so it needs both switches.
    client.put("/api/config", json={"frozen_tools": {"explore": False}})
    assert frozen.is_frozen("explore")
    client.put("/api/config", json={"frozen_tools": {"profile_test": False}})
    assert not frozen.is_frozen("explore")


def test_past_results_stay_readable(client):
    for path in ("/api/sweep/current", "/api/experiments", "/api/settings/race",
                 "/api/settings/refresh", "/api/settings/test-profile/current", "/api/baseline/test",
                 "/api/explore/recommendations"):
        assert client.get(path).status_code == 200, path


def test_a_duel_window_spends_nothing_on_explore():
    """The ring builds its exploration share only when Explore is switched on."""
    import inspect

    from pathbrain import duel

    with session_scope() as session:
        assert frozen.frozen_in(get_config(session), "explore")
    source = inspect.getsource(duel)
    assert source.count("ExploreShare(duel_id") == 1
    assert 'not frozen.is_frozen("explore")' in source.split("ExploreShare(duel_id")[0][-400:]


def test_sqm_off_still_reaches_the_ring_from_its_stored_runs():
    """The nightly baseline is frozen, but its stored runs keep SQM off in the field however
    old they are, so the ring still puts it forward on its own cadence."""
    from pathbrain import duel
    from pathbrain.api.routes_settings import compute_profiles
    from pathbrain.methodology import ensure_current_methodology, overall_metrics
    from pathbrain.models import Duel, RingNomination, Run, RunStatus, Score
    from pathbrain.nominations import open_nominations
    from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

    with session_scope() as session:
        assert frozen.frozen_in(get_config(session), "baseline_test")
        session.query(Duel).delete()
        session.query(RingNomination).delete()
        meth = ensure_current_methodology(session, get_config(session))
        run = Run(status=RunStatus.COMPLETE, iterations=5, settings_fingerprint=SQM_OFF_FINGERPRINT,
                  created_at=datetime.now(timezone.utc) - timedelta(days=120),
                  settings=[{"pipe": "wan-download", "label": "wan-download", "enabled": False}])
        session.add(run)
        session.flush()
        run_id = run.id
        session.add(Score(run_id=run_id, methodology_version=meth.version, is_at_measure=False,
                          comparability="exact", subscores={m: 80.0 for m in overall_metrics(meth.definition)[0]},
                          axis_scores={"smoothness": 80.0, "overall": 80.0}, weights_used={}, metric_values={}))
    try:
        with session_scope() as session:
            field = duel._seeded_field(session, compute_profiles(session, include_weather=False))
        assert duel._nominate_sqm_off_if_due({}, field)
        with session_scope() as session:
            assert SQM_OFF_FINGERPRINT in [n.fingerprint for n in open_nominations(session)]
    finally:
        with session_scope() as session:
            session.query(RingNomination).delete()
            session.query(Score).filter(Score.run_id == run_id).delete()
            session.query(Run).filter(Run.id == run_id).delete()
