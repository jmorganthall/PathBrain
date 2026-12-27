"""All-day testing (`allday`): off until turned on, two switches a pair, and the live settings
always put back, whatever goes wrong."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from tests.faults import FaultyProvider

from pathbrain import coordinator, allday, desktop, job_queue, lab, testing_hours
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.domain.testing_hours import TestingHours, TestingWindow
from pathbrain.models import AlldayPair, FirewallWrite, LabSample, Run, RunStatus, TestingHoursSetting
from pathbrain.providers import mock as mock_mod
from pathbrain.session_runtime import ResilientProvider
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT, fingerprint, normalize

BASE = 1514
ALWAYS = TestingWindow(days=list(range(7)), start="00:00", end="00:00")


@pytest.fixture()
def rig(monkeypatch):
    """A fault-injecting firewall, one stored rival, and a PC in its hours that measures at once."""
    mock_mod._OVERRIDES.clear()
    coordinator._reset_for_tests()
    job_queue._reset_for_tests()
    desktop.reset()
    allday.reset()
    fw = FaultyProvider()
    monkeypatch.setattr(allday, "get_provider", lambda: ResilientProvider(fw))
    monkeypatch.setattr(allday, "SETTLE_S", 0.0)
    settings = [{**p, "quantum": 3000} if i == 0 else p for i, p in enumerate(normalize(fw.discover()))]
    fw.rival, fw.home = fingerprint(settings), fingerprint(normalize(fw.discover()))
    with session_scope() as s:
        s.query(AlldayPair).delete()
        s.query(FirewallWrite).delete()
        s.query(LabSample).delete()
        s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
        s.add(Run(label="seed", status=RunStatus.COMPLETE, settings=settings, settings_fingerprint=fw.rival))
        save_config(s, {"lab": {"enabled": True, "device": None}, "duel": {"enabled": False},
                        "allday": {"enabled": True, "profiles": [fw.rival], "paused_until": None, "paused_because": None}})
        testing_hours.choose(s, "PC", TestingHours(windows=[ALWAYS]))
    desktop.check_in(device="PC", idle="idle", measuring=None, version="1", clock=None, can_force=True)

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

    monkeypatch.setattr(desktop, "give_turn", turn)
    yield fw
    allday.halt("test over")
    _until(lambda: not allday.active())
    mock_mod._OVERRIDES.clear()
    allday.reset()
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
    """Run one pair to its end and return its row."""
    allday._not_before = 0.0
    assert allday.step()
    _until(lambda: not allday.active())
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
    assert not allday.step()
    client.put("/api/allday", json={"enabled": True})
    assert client.post("/api/allday/pause", json={"timezone": "America/Chicago"}).json()["state"] == "paused"
    assert not allday.step()
    assert client.post("/api/allday/resume").json()["state"] == "waiting"
    assert rig.reconfigures == 0
    assert allday.step()


def test_a_pair_costs_two_switches_and_the_sides_take_turns(rig):
    row = _pair()
    assert rig.legs == [(rig.home, BASE), (rig.rival, 3000)]
    assert (row.measured, row.note, _quantum(), rig.reconfigures) == (True, None, BASE, 2)
    rig.legs.clear()
    _pair()
    assert rig.legs == [(rig.rival, 3000), (rig.home, BASE)]
    assert (_quantum(), rig.reconfigures) == (BASE, 4)


def test_the_lab_judges_its_pairs_and_the_nas_rankings_never_see_them(rig):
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
        soon = datetime.now(timezone.utc) + timedelta(minutes=20)
        with session_scope() as s:
            save_config(s, {"duel": {"enabled": True, "continuous": False, "hour": soon.hour, "minute": soon.minute, "timezone": "UTC"}})
    elif why == "lab off":
        with session_scope() as s:
            save_config(s, {"lab": {"enabled": False}})
    try:
        if why == "busy":
            with coordinator.hold("duel#1"):
                assert not allday.step()
        else:
            assert not allday.step()
    finally:
        with session_scope() as s:
            save_config(s, {"duel": {"enabled": False, "timezone": ""}})
    assert rig.reconfigures == 0 and not rig.legs


@pytest.mark.parametrize("press", ["pause", "off"])
def test_pausing_or_turning_it_off_mid_pair_puts_the_settings_back_at_once(client, rig, press):
    rig.on_leg = lambda n: "wait" if n == 2 else "measured"
    assert allday.step()
    _until(lambda: len(rig.legs) == 2)
    assert _quantum() == 3000 and _state(client)["state"] == "testing"
    if press == "pause":
        client.post("/api/allday/pause", json={"timezone": "America/Chicago"})
    else:
        client.put("/api/allday", json={"enabled": False})
    _until(lambda: not allday.active())
    assert _quantum() == BASE and rig.reconfigures == 2
    assert not _last().measured and _last().finished_at is not None


def test_a_pc_that_goes_away_mid_pair_puts_the_settings_back(rig):
    rig.on_leg = lambda n: "timed_out" if n == 2 else "measured"
    row = _pair()
    assert (_quantum(), row.measured, row.note) == (BASE, False, "The PC took too long.")
    rig.on_leg = lambda n: "abandoned"
    _pair()
    assert _quantum() == BASE
    assert allday._not_before - time.monotonic() > 50 * 60  # the tab was closed: not now


@pytest.mark.parametrize("lands", [True, False])
def test_a_switch_that_times_out_is_never_reissued(client, rig, lands):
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
        allday._owes = None
        assert _state(client)["state"] in ("paused", "restoring")
        allday.keep_promises()  # still dark
        assert _last().finished_at is None and allday._retry_at > time.monotonic()
        assert "not back yet" in _state(client)["says"]
        rig.dark(0)
        allday._retry_at = 0.0
        allday.keep_promises()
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
    allday.keep_promises()
    assert _quantum() == BASE and _last().finished_at is not None
    before = rig.reconfigures
    allday.keep_promises()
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
    allday.keep_promises()
    assert _quantum() == 3000 and rig.reconfigures == 0 and _last().finished_at is not None


def test_a_pair_that_lost_the_pipeline_writes_nothing_until_it_is_free(rig):
    def leg(n):
        if n == 2:
            coordinator.current_lease().revoked = True
        return "measured"

    rig.on_leg = leg
    row = _pair()
    assert _quantum() == 3000 and rig.reconfigures == 1 and row.finished_at is None
    allday.keep_promises()  # someone else still holds it
    assert _quantum() == 3000
    coordinator._reset_for_tests()
    allday.keep_promises()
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
        assert allday.step()
        _until(lambda: not allday.active())
        assert rig.reconfigures == before and not rig.legs
    finally:
        rig.set_pipe_enabled(uuid, True)


def test_one_pair_at_a_time_and_not_more_often_than_asked(rig):
    rig.on_leg = lambda n: "wait"
    assert allday.step() and not allday.step()
    allday.halt("enough")
    _until(lambda: not allday.active())
    assert not allday.step()
    assert 13 * 60 < allday._not_before - time.monotonic() <= 15 * 60


def test_the_details_show_results_and_choices(client, rig):
    _pair()
    got = client.get("/api/allday/detail").json()
    assert got["live"]["fingerprint"] == rig.home
    assert [(r["rival"]["fingerprint"], r["pairs"], r["in_use"]) for r in got["results"]] == [(rig.rival, 1, False)]
    assert "first paint 20 ms slower" in got["results"][0]["says"] and "largest paint even" in got["results"][0]["says"]
    assert rig.rival in [c["fingerprint"] for c in got["choices"]]
    view = _state(client)
    assert view["pairs_today"] == 1 and not view["automatic"]
