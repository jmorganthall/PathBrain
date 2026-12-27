"""All-day testing (`allday`): off until turned on, two switches a pair, and the live settings
always put back, whatever goes wrong."""
from __future__ import annotations

import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest
from tests.faults import FaultyProvider

from pathbrain import allday, coordinator, desktop, duel, job_queue, lab, matchmaking, scheduler, test_queue, testing_hours, update_gate, updates
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.domain.update import PressResult
from pathbrain.domain.testing_hours import TestingHours, TestingWindow
from pathbrain.models import AlldayPair, FirewallWrite, LabPair, LabSample, Run, RunStatus, TestingHoursSetting
from pathbrain.providers import mock as mock_mod
from pathbrain.session_runtime import ResilientProvider
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT, fingerprint, normalize

BASE = 1514
MET_LATELY = matchmaking.met_lately
ALWAYS = TestingWindow(days=list(range(7)), start="00:00", end="00:00")


@pytest.fixture()
def rig(monkeypatch):
    """A fault-injecting firewall, one stored rival, and a PC in its hours that measures at once."""
    mock_mod._OVERRIDES.clear()
    coordinator._reset_for_tests()
    job_queue._reset_for_tests()
    desktop.reset()
    allday.reset()
    test_queue.reset()
    matchmaking.reset()
    # Set after set of the same two, so the queue can be watched. `picking` lets them rest.
    monkeypatch.setattr(matchmaking, "met_lately", lambda session: Counter())
    monkeypatch.setattr(allday, "SESSION_S", 0.0)  # one set at a time
    fw = FaultyProvider()
    monkeypatch.setattr(test_queue, "get_provider", lambda: ResilientProvider(fw))
    monkeypatch.setattr(test_queue, "SETTLE_S", 0.0)
    settings = [{**p, "quantum": 3000} if i == 0 else p for i, p in enumerate(normalize(fw.discover()))]
    fw.rival, fw.home = fingerprint(settings), fingerprint(normalize(fw.discover()))
    with session_scope() as s:
        s.query(AlldayPair).delete()
        s.query(FirewallWrite).delete()
        s.query(LabPair).delete()
        s.query(LabSample).delete()
        s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
        s.add(Run(label="seed", status=RunStatus.COMPLETE, settings=settings, settings_fingerprint=fw.rival))
        save_config(s, {"lab": {"enabled": True, "device": None}, "duel": {"enabled": False},
                        "allday": {"enabled": True, "profiles": [fw.rival], "paused_until": None, "paused_because": None}})
        testing_hours.choose(s, "PC", TestingHours(windows=[ALWAYS]))
    desktop.check_in(device="PC", idle="idle", measuring=None, version="1", clock=None, can_force=True)
    test_queue.keep_promises()  # as at every start: nothing is owed

    fw.legs = []  # (fingerprint, quantum live while the PC measured)
    fw.on_leg = lambda n: "measured"

    def turn(run_id, cfg, *, stopped, beat, **_kw):
        with session_scope() as s:
            fp = s.get(Run, run_id).settings_fingerprint
            fw.legs.append((fp, _quantum()))
        got = fw.on_leg(len(fw.legs))
        if got == "wait":
            while not stopped():
                time.sleep(0.005)
            return "stopped"
        if got == "measured":
            with session_scope() as s:
                s.add(LabSample(run_id=run_id, device="PC", seq=0, record=LabRecord(
                    v=2, host="wikipedia.org", recorded_at=datetime.now(timezone.utc).isoformat(),
                    fcp_ms=500 if fp == fw.home else 520, lcp_ms=900)))
        return got

    fw.give_turn = desktop.give_turn
    monkeypatch.setattr(desktop, "give_turn", turn)
    yield fw
    test_queue.halt(allday.NAME, "test over")
    _until(lambda: not test_queue.active())
    mock_mod._OVERRIDES.clear()
    allday.reset()
    test_queue.reset()
    desktop.reset()
    with session_scope() as s:
        s.query(TestingHoursSetting).delete()
        s.query(AlldayPair).delete()
        save_config(s, {"lab": {"enabled": False}, "allday": {"enabled": False, "profiles": [], "paused_until": None,
                                                              "paused_because": None}})


def _until(ready, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if ready():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting")


def _quantum() -> int:
    return int(mock_mod._OVERRIDES.get("quantum", BASE))


def _pair() -> AlldayPair:
    """Run one set to its end and return its last pair."""
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    return _last()


def _last() -> AlldayPair:
    with session_scope() as s:
        row = s.query(AlldayPair).order_by(AlldayPair.id.desc()).first()
        s.expunge(row)
        return row


def _state(client) -> dict:
    return client.get("/api/allday").json()


def test_it_ships_off_and_off_or_paused_means_nothing_starts(client, rig):
    from pathbrain.config_store import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["allday"]["enabled"] is False
    assert client.put("/api/allday", json={"enabled": False}).json()["state"] == "off"
    assert not test_queue.step()
    client.put("/api/allday", json={"enabled": True})
    assert client.post("/api/allday/pause", json={"timezone": "America/Chicago"}).json()["state"] == "paused"
    assert not test_queue.step()
    assert client.post("/api/allday/resume").json()["state"] == "waiting"
    assert rig.reconfigures == 0
    assert test_queue.step()


def _only_one(monkeypatch):
    """Something is waiting, so a set ends after its first pair."""
    monkeypatch.setattr(test_queue, "_may_go_on", lambda *_a: False)


def test_a_set_is_two_pairs_for_two_switches_and_ends_on_the_live_settings(rig):
    row = _pair()
    live, rival = (rig.home, BASE), (rig.rival, 3000)
    assert rig.legs == [live, rival, rival, live]
    assert (_quantum(), rig.reconfigures) == (BASE, 2)
    with session_scope() as s:
        pairs = s.query(AlldayPair).all()
        assert len(pairs) == 2 and all(p.measured and p.finished_at and p.note is None for p in pairs)
        assert row.baseline == pairs[0].baseline
        assert lab.head_to_head(s, rig.home, rig.rival).pairs == 2
    assert test_queue.step()  # the next set follows at once
    _until(lambda: not test_queue.active())
    assert rig.reconfigures == 4


@pytest.mark.parametrize("why", ["job", "session", "race", "update", "off"])
def test_a_set_ends_after_its_first_pair_when_something_is_waiting(rig, monkeypatch, why):
    def leg(n):
        if n == 2:
            if why == "job":
                monkeypatch.setattr(job_queue, "pending", lambda: [{"ticket_id": 1}])
            elif why == "session":
                monkeypatch.setattr(coordinator, "waiting", lambda: 1)
            elif why == "race":
                monkeypatch.setattr(duel, "active", lambda: True)
            elif why == "update":
                monkeypatch.setattr(update_gate, "waiting", lambda: True)
            else:
                desktop.check_in(device="PC", idle="active", measuring=None, version="1", clock=None, can_force=True)
        return "measured"

    rig.on_leg = leg
    row = _pair()
    assert len(rig.legs) == 2 and row.measured and row.finished_at is not None
    assert (_quantum(), rig.reconfigures, coordinator.owner()) == (BASE, 2, None)
    assert not test_queue.step()


def test_the_race_reads_the_live_settings_and_not_a_rival_when_it_takes_over(rig):
    """The race takes what is on the firewall when it gets the pipeline as the settings to restore."""
    found = []

    def race():
        with coordinator.hold("duel#1"):
            found.append(_quantum())

    waiter = threading.Thread(target=race)

    def leg(n):
        if n == 2:
            waiter.start()
            _until(lambda: coordinator.waiting() == 1)
        return "measured"

    rig.on_leg = leg
    assert _pair().measured
    waiter.join(5)
    assert found == [BASE] and len(rig.legs) == 2


def test_a_waiting_update_gets_in_after_the_pair_with_the_live_settings_on(rig, monkeypatch):
    found = []

    def press():
        found.append(_quantum())
        return PressResult(triggered=True)

    monkeypatch.setattr(update_gate, "POLL_S", 0.01)
    monkeypatch.setattr(update_gate, "HOLD_S", 0.05)
    monkeypatch.setattr(update_gate, "_press", press)
    monkeypatch.setattr(updates, "self_update_config", lambda: {"configured": True})
    rig.on_leg = lambda n: "measured" if n != 2 or update_gate.request("when_idle").waiting else "timed_out"
    try:
        assert _pair().measured and len(rig.legs) == 2
        _until(lambda: found)
        assert found == [BASE]
        _until(lambda: coordinator.owner() is None)
    finally:
        update_gate._reset_for_tests()


def _one_tick(monkeypatch) -> list[str]:
    """What one scheduler tick starts while the NAS's own hourly check is due."""
    stop, order = threading.Event(), []
    monkeypatch.setattr(scheduler, "_monitoring_config", lambda: (True, 60))
    monkeypatch.setitem(scheduler._state, "last_run_at", None)
    monkeypatch.setattr(scheduler, "_active_run_exists", lambda: False)
    monkeypatch.setattr(scheduler, "create_run", lambda **_kw: 1)
    monkeypatch.setattr(scheduler, "execute_run", lambda _id: order.append("monitoring"))

    def step(*, hold=False):
        order.append("all-day")
        stop.set()
        return True

    monkeypatch.setattr(test_queue, "step", step)
    scheduler._loop(stop)
    return order


def test_monitoring_gets_its_turn_between_sets(rig, monkeypatch):
    assert _one_tick(monkeypatch) == ["monitoring", "all-day"]


def test_while_the_pc_decides_monitoring_waits_for_its_tests(rig, monkeypatch):
    """The NAS's scores decide nothing then, and its check kept the PC from testing for 4 minutes an hour."""
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True, "decides_crown": True}})
    monkeypatch.setattr(test_queue, "_pick", lambda *_: (allday, None, "PC"))
    try:
        assert _one_tick(monkeypatch) == ["all-day"]
        assert scheduler._state["last_run_at"] is None, "it stays due"
        monkeypatch.setattr(test_queue, "_pick", lambda *_: None)  # no PC is free, or nothing is wanted
        assert _one_tick(monkeypatch) == ["monitoring", "all-day"]
    finally:
        with session_scope() as s:
            save_config(s, {"lab": {"decides_crown": False}})


def test_a_set_cut_short_is_evened_out_by_the_next(rig, monkeypatch):
    with monkeypatch.context() as m:
        _only_one(m)
        _pair()
    rig.legs.clear()
    _pair()
    assert rig.legs == [(rig.rival, 3000), (rig.home, BASE)]
    assert (_quantum(), rig.reconfigures) == (BASE, 4)


def test_stopping_anywhere_in_the_second_pair_puts_the_settings_back(client, rig):
    rig.on_leg = lambda n: "wait" if n == 3 else "measured"
    assert test_queue.step()
    _until(lambda: len(rig.legs) == 3)
    with session_scope() as s:  # the firewall is on the rival, and exactly one pair says so
        assert s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count() == 1
    detail = client.get("/api/allday/detail").json()
    assert detail["live"]["fingerprint"] == rig.home  # never the profile it is on for a moment
    client.put("/api/allday", json={"enabled": False})
    _until(lambda: not test_queue.active())
    assert _quantum() == BASE and rig.reconfigures == 2 and _last().finished_at is not None


def test_nothing_starts_until_it_is_known_that_nothing_is_owed(rig):
    test_queue._owes = None
    assert not test_queue.step()


def test_somebody_starting_to_use_the_pc_ends_the_turn_before_its_page_loads(rig):
    cfg = lab.LabConfig(enabled=True, device="PC")
    seen = []

    def stopped():
        seen.append(desktop.taken_back("PC"))
        desktop.check_in(device="PC", idle="active", measuring=None, version="1", clock=None, can_force=True)
        return seen[-1]

    assert rig.give_turn(1, cfg, stopped=stopped, poll_s=0.01) == "stopped"
    assert seen == [False, True]


def test_the_lab_judges_its_pairs_and_the_nas_rankings_never_see_them(rig, monkeypatch):
    _only_one(monkeypatch)
    _pair()
    with session_scope() as s:
        h = lab.head_to_head(s, rig.home, rig.rival)
        assert h.pairs == 1 and h.condition is None
        runs = s.query(Run).filter(Run.label.like("All-day%")).order_by(Run.id.desc()).limit(2).all()
        assert {r.status for r in runs} == {RunStatus.PC_ONLY}


@pytest.mark.parametrize("why", ["no PC", "in use", "busy", "queue", "night", "lab off"])
def test_nothing_is_written_unless_a_pc_is_ready_and_the_pipeline_is_free(rig, monkeypatch, why):
    if why == "no PC":
        desktop.forget("PC")
    elif why == "in use":
        desktop.check_in(device="PC", idle="active", measuring=None, version="1", clock=None, can_force=True)
    elif why == "queue":
        monkeypatch.setattr(job_queue, "pending", lambda: [{"ticket_id": 1}])
    elif why == "night":
        soon = datetime.now(timezone.utc) + timedelta(minutes=8)
        with session_scope() as s:
            save_config(s, {"duel": {"enabled": True, "continuous": False, "hour": soon.hour, "minute": soon.minute, "timezone": "UTC"}})
    elif why == "lab off":
        with session_scope() as s:
            save_config(s, {"lab": {"enabled": False}})
    try:
        if why == "busy":
            with coordinator.hold("duel#1"):
                assert not test_queue.step()
        else:
            assert not test_queue.step()
    finally:
        with session_scope() as s:
            save_config(s, {"duel": {"enabled": False, "timezone": ""}})
    assert rig.reconfigures == 0 and not rig.legs


@pytest.mark.parametrize("press", ["pause", "off"])
def test_pausing_or_turning_it_off_mid_pair_puts_the_settings_back_at_once(client, rig, press):
    rig.on_leg = lambda n: "wait" if n == 2 else "measured"
    assert test_queue.step()
    _until(lambda: len(rig.legs) == 2)
    assert _quantum() == 3000 and _state(client)["state"] == "testing"
    if press == "pause":
        client.post("/api/allday/pause", json={"timezone": "America/Chicago"})
    else:
        client.put("/api/allday", json={"enabled": False})
    _until(lambda: not test_queue.active())
    assert _quantum() == BASE and rig.reconfigures == 2
    assert not _last().measured and _last().finished_at is not None


def test_a_pc_that_goes_away_mid_pair_puts_the_settings_back(rig):
    rig.on_leg = lambda n: "timed_out" if n == 2 else "measured"
    row = _pair()
    assert (_quantum(), row.measured, row.note) == (BASE, False, "The PC took too long.")
    rig.on_leg = lambda n: "abandoned"
    _pair()
    assert _quantum() == BASE
    assert test_queue._not_before - time.monotonic() > 50 * 60  # the tab was closed: not now


@pytest.mark.parametrize("lands", [True, False])
def test_a_switch_that_times_out_is_never_reissued(client, rig, monkeypatch, lands):
    _only_one(monkeypatch)
    rig.fail_next("timeout", land=lands)
    _pair()
    assert _quantum() == BASE
    # Landed: read back, found, and the pair goes on. Not landed: nothing left to put back.
    assert rig.calls.count("apply_many") == (2 if lands else 1)
    assert _state(client)["state"] == ("waiting" if lands else "paused")
    assert _last().measured is lands


def test_a_firewall_that_reboots_before_the_settings_are_back_gets_them_when_it_returns(client, rig):
    rig.on_leg = lambda n: rig.dark(500) or "measured" if n == 2 else "measured"
    import pathbrain.session_runtime as rt

    rt_backoff, rt.FIREWALL_BACKOFF_S = rt.FIREWALL_BACKOFF_S, (0.0, 0.0)
    try:
        _pair()
        assert _quantum() == 3000 and _last().finished_at is None
        test_queue._owes = None
        assert _state(client)["state"] in ("paused", "restoring")
        test_queue.keep_promises()  # still dark
        assert _last().finished_at is None and test_queue._retry_at > time.monotonic()
        assert "not back yet" in _state(client)["says"]
        rig.dark(0)
        test_queue._retry_at = 0.0
        test_queue.keep_promises()
    finally:
        rt.FIREWALL_BACKOFF_S = rt_backoff
    assert _quantum() == BASE and _last().finished_at is not None
    assert _state(client)["state"] == "paused"


def test_a_restart_mid_pair_puts_the_settings_back(rig):
    baseline = normalize(rig.discover())
    with session_scope() as s:
        s.add(AlldayPair(device="PC", home_fingerprint=rig.home, rival_fingerprint=rig.rival, baseline=baseline))
    mock_mod._OVERRIDES["quantum"] = 3000
    allday.reset()
    test_queue.reset()
    test_queue.keep_promises()
    assert _quantum() == BASE and _last().finished_at is not None
    before = rig.reconfigures
    test_queue.keep_promises()
    assert rig.reconfigures == before


def test_settings_someone_changed_meanwhile_are_left_alone(rig):
    def leg(n):
        if n == 2:
            mock_mod._OVERRIDES["quantum"] = 4242
        return "measured"

    rig.on_leg = leg
    row = _pair()
    assert _quantum() == 4242 and rig.reconfigures == 1
    assert "left as they are" in row.note and not row.measured


def test_a_write_by_another_job_since_is_left_alone(rig):
    with session_scope() as s:
        s.add(AlldayPair(device="PC", home_fingerprint=rig.home, rival_fingerprint=rig.rival,
                          baseline=normalize(rig.discover()), unsure=True,
                          started_at=datetime.now(timezone.utc) - timedelta(minutes=5)))
        s.add(FirewallWrite(op="apply_many", owner="crown-follow", outcome="ok", reconfigures=1))
    mock_mod._OVERRIDES["quantum"] = 3000
    test_queue._owes = None
    test_queue.keep_promises()
    assert _quantum() == 3000 and rig.reconfigures == 0 and _last().finished_at is not None


def test_a_pair_that_lost_the_pipeline_writes_nothing_until_it_is_free(rig):
    def leg(n):
        if n == 2:
            coordinator.current_lease().revoked = True
        return "measured"

    rig.on_leg = leg
    row = _pair()
    assert _quantum() == 3000 and rig.reconfigures == 1 and row.finished_at is None
    test_queue.keep_promises()  # someone else still holds it
    assert _quantum() == 3000
    coordinator._reset_for_tests()
    test_queue.keep_promises()
    assert _quantum() == BASE
    with session_scope() as s:
        lost = s.query(Run).filter(Run.label.like("All-day%")).order_by(Run.id.desc()).first()
        assert lost.status == RunStatus.FAILED


def test_a_pc_with_no_hours_is_used_whenever_it_is_idle(rig):
    with session_scope() as s:
        testing_hours.choose(s, "PC", TestingHours())
    assert _pair().measured


def test_a_switch_that_could_interrupt_traffic_stays_in_the_night(rig):
    """CoDel's target has no clean writes on record here, so a rival that changes it isn't used.
    Three watched writes without an outage make it one."""
    settings = [{**p, "target": 7} if i == 0 else p for i, p in enumerate(normalize(rig.discover()))]
    fp = fingerprint(settings)
    with session_scope() as s:
        s.add(Run(label="seed", status=RunStatus.COMPLETE, settings=settings, settings_fingerprint=fp))
        save_config(s, {"allday": {"profiles": [fp]}})

    def used() -> bool:
        with session_scope() as s:
            return fp in allday._rivals(s, rig.discover(), rig.home)

    def write(field, gap_ms, outcome="ok"):
        with session_scope() as s:
            s.add(FirewallWrite(op="apply", field=field, outcome=outcome, gap_ms=gap_ms))

    assert not used()
    write("quantum,target", 0.0)
    write("target", 300.0)
    write("target", None)  # nothing was watching, so it proves nothing
    assert not used()
    write("target", 0.0)
    assert used()
    write("target", 31_000.0)  # one may be the line's own
    assert used()
    write("target", None, "failed")
    assert not used()


def test_sqm_off_is_never_used_and_nothing_runs_while_it_is_off(client, rig):
    r = client.put("/api/allday", json={"profiles": [SQM_OFF_FINGERPRINT]})
    assert r.status_code == 422
    assert client.put("/api/allday", json={"profiles": ["nope"]}).status_code == 422
    uuid = rig.pipe_states()[0]["uuid"]
    rig.set_pipe_enabled(uuid, False)
    before = rig.reconfigures
    try:
        assert test_queue.step()
        _until(lambda: not test_queue.active())
        assert rig.reconfigures == before and not rig.legs
    finally:
        rig.set_pipe_enabled(uuid, True)


def test_one_set_at_a_time_and_a_pc_that_fails_is_given_a_few_minutes(rig):
    rig.on_leg = lambda n: "wait"
    assert test_queue.step() and not test_queue.step()
    test_queue.halt(allday.NAME, "enough")
    _until(lambda: not test_queue.active())
    rig.on_leg = lambda n: "not_started"
    _pair()
    assert not test_queue.step() and 4 * 60 < test_queue._not_before - time.monotonic() <= 5 * 60


def test_the_details_show_results_and_choices(client, rig, monkeypatch):
    _only_one(monkeypatch)
    _pair()
    got = client.get("/api/allday/detail").json()
    assert got["live"]["fingerprint"] == rig.home
    assert [(r["rival"]["fingerprint"], r["pairs"], r["in_use"]) for r in got["results"]] == [(rig.rival, 1, False)]
    assert "first paint 20 ms slower" in got["results"][0]["says"] and "largest paint even" in got["results"][0]["says"]
    assert rig.rival in [c["fingerprint"] for c in got["choices"]]
    view = _state(client)
    assert view["pairs_today"] == 1 and not view["automatic"]


# ── PathBrain picks who plays ─────────────────────────────────────────────────────────────


@pytest.fixture()
def picking(rig, monkeypatch):
    """Nobody chose a list, and light tests put fast and next ahead of the live settings and slow."""
    from tests.test_night import _raced

    monkeypatch.setattr(matchmaking, "met_lately", MET_LATELY)
    monkeypatch.setattr(duel, "ring_order", lambda session: [rig.fps["slow"]])  # the old race's favorite
    rig.fps = {}
    with session_scope() as s:
        for name, quantum in (("fast", 3000), ("next", 4000), ("slow", 5000)):
            settings = [{**p, "quantum": quantum} if i == 0 else p for i, p in enumerate(normalize(rig.discover()))]
            fp = rig.fps[name] = fingerprint(settings)
            s.add(Run(label="seed", status=RunStatus.COMPLETE, settings=settings, settings_fingerprint=fp))
        save_config(s, {"allday": {"profiles": []}})
    rig.fast, rig.next, rig.slow = rig.fps.values()
    _raced(rig.fast, rig.next, 10, 1, 900, light=True)
    _raced(rig.next, rig.home, 100, 1, 800, light=True)
    _raced(rig.home, rig.slow, 100, 1, 700, light=True)
    _raced(SQM_OFF_FINGERPRINT, rig.fast, 300, 1, 600, light=True)
    return rig


def test_by_day_the_best_on_the_pc_play_each_other_and_the_settings_go_back(client, picking, monkeypatch):
    _pair()
    assert [fp for fp, _q in picking.legs] == [picking.fast, picking.next, picking.next, picking.fast]
    assert _quantum() == BASE and coordinator.owner() is None
    with session_scope() as s:
        assert lab.head_to_head(s, picking.fast, picking.next).pairs == 2, "these can pick a winner"
    view = _state(client)
    assert view["automatic"] and view["pairs_today"] == 2
    assert [p["fingerprint"] for p in view["profiles"]] == [picking.fast, picking.next]
    (duel_now,) = client.get("/api/allday/detail").json()["duels"]
    assert {duel_now["a"]["fingerprint"], duel_now["b"]["fingerprint"]} == {picking.fast, picking.next}
    assert (duel_now["pairs"], duel_now["winner"]) == (2, None)  # both the same speed here


def test_the_day_takes_turns_and_never_uses_sqm_off(picking):
    for _ in range(6):
        _pair()
    sets = [frozenset(fp for fp, _q in picking.legs[i:i + 4]) for i in range(0, 24, 4)]
    assert len(set(sets)) == 6 and SQM_OFF_FINGERPRINT not in frozenset().union(*sets)
    assert _quantum() == BASE


def test_one_matchup_follows_the_other_without_going_back_in_between(picking, monkeypatch):
    monkeypatch.setattr(allday, "SESSION_S", 3600.0)
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active(), 30)
    fps = [fp for fp, _q in picking.legs]
    sets = [frozenset(fps[i:i + 4]) for i in range(0, len(fps), 4)]
    assert len(sets) == len(set(sets)) == 6, "four profiles, each two once"
    switches = sum(a != b for a, b in zip([picking.home, *fps], [*fps, picking.home]))
    assert picking.reconfigures == switches and _quantum() == BASE and coordinator.owner() is None
    with session_scope() as s:
        assert s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count() == 0


@pytest.mark.parametrize("how", ["stopped", "timeout"])
def test_a_stop_or_a_write_that_times_out_later_in_the_row_puts_the_settings_back(picking, monkeypatch, how):
    monkeypatch.setattr(allday, "SESSION_S", 3600.0)

    def leg(n):
        if n == 6 and how == "timeout":
            picking.fail_next("timeout", land=True)
        if n == 6 and how == "stopped":
            test_queue.halt(allday.NAME, "enough")
            return "stopped"
        return "measured" if n < 8 else "timed_out"

    picking.on_leg = leg
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active(), 30)
    assert _quantum() == BASE and not test_queue.owes() and coordinator.owner() is None


def test_with_every_two_resting_the_day_waits_and_says_why(client, picking):
    for _ in range(6):
        _pair()
    picking.legs.clear()
    before = picking.reconfigures
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    assert not picking.legs and picking.reconfigures == before
    test_queue._not_before = 0.0
    assert "in the last 8 hours" in _state(client)["says"]


def test_a_duel_cut_short_starts_with_the_other_side_next(picking, monkeypatch):
    monkeypatch.setattr(matchmaking, "met_lately", lambda session: Counter())
    _only_one(monkeypatch)
    _pair()
    _pair()
    assert [fp for fp, _q in picking.legs] == [picking.fast, picking.next, picking.next, picking.fast]


def test_pairs_from_a_pc_in_use_settle_nothing_but_take_their_turn(picking, monkeypatch):
    monkeypatch.setattr(lab, "load_condition", lambda run, sample: lab.IN_USE if run.status == RunStatus.PC_ONLY else None)
    for _ in range(3):
        _pair()
    assert len({frozenset(fp for fp, _q in picking.legs[i:i + 4]) for i in range(0, 12, 4)}) == 3


def test_a_duelist_whose_switch_could_interrupt_traffic_waits_for_the_night(picking, monkeypatch):
    monkeypatch.setattr(allday.known_good, "quiet_fields", lambda session: frozenset())
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    assert not picking.legs and picking.reconfigures == 0


@pytest.mark.parametrize("lands", [True, False])
def test_a_switch_between_duelists_that_times_out_is_not_sent_again(picking, monkeypatch, lands):
    """A duel is four writes: to the first, across, back across, and home."""

    def leg(n):
        if n == 1:
            picking.fail_next("timeout", land=lands)  # the switch across
        return "measured"

    picking.on_leg = leg
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    assert _quantum() == BASE and coordinator.owner() is None
    assert picking.calls.count("apply_many") == (4 if lands else 3) and len(picking.legs) == (4 if lands else 1)
