"""Trial nights of the NAS's Edge (`nas_trial`): the PC and the NAS take turns on the same profiles,
nothing measured can reach the crown, and the live settings go back whatever happens."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pathbrain import coordinator, desktop, first_look, lab, lab_loads, matchmaking, nas_trial, scheduler, test_queue
from pathbrain import session_runtime as rt
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.domain.night import Placed
from pathbrain.domain.test_queue import Home
from pathbrain.models import AlldayPair, LabSample, NasTrialNight, NasTrialPair, PcKey, Run, RunStatus
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT, normalize

from tests.test_allday import BASE, _quantum, _until, rig  # noqa: F401 — the fixture

NAS = "NAS Edge"
SITES = ("wikipedia.org", "reddit.com")


def _check_in_nas():
    desktop.check_in(device=NAS, idle="active", measuring=None, version="1", clock=None, can_force=True, trial=True)


@pytest.fixture()
def nas(rig, monkeypatch):  # noqa: F811
    """The rival is 40 ms faster than the live settings on the PC, and `rig.nas_gap` ms on the NAS."""
    monkeypatch.setattr(rt, "FIREWALL_BACKOFF_S", (0.0, 0.0))
    rig.baseline, rig.turns, rig.nas_gap, rig.open = normalize(rig.discover()), [], 40, 0

    def clean(s):
        s.query(NasTrialPair).delete()
        s.query(NasTrialNight).delete()
        s.query(PcKey).filter(PcKey.device == NAS).delete()
        s.query(Run).filter(Run.status == RunStatus.NAS_TRIAL).update({"status": RunStatus.FAILED})
        save_config(s, {"allday": {"enabled": False}, "duel": {"enabled": False}})

    with session_scope() as s:
        clean(s)
        s.add(PcKey(device=NAS, key_hash="x", trial=True))
        save_config(s, {"duel": {"enabled": True, "continuous": False, "timezone": "UTC", "minute": 0,
                                 "hour": (datetime.now(timezone.utc).hour + 12) % 24, "duration_minutes": 360}})
    _check_in_nas()

    def turn(run_id, cfg, *, stopped, beat, forced=None, **_kw):
        rig.open += 1
        assert rig.open == 1, "two devices were asked to load pages at once"
        device = forced.device if forced else cfg.device
        with session_scope() as s:
            fp = s.get(Run, run_id).settings_fingerprint
        rig.turns.append((device, _quantum()))
        got = rig.on_leg(len(rig.turns))
        if got == "wait":
            _until(stopped)
            got = "stopped"
        if got == "measured":
            faster = (rig.nas_gap if forced else 40) if fp == rig.rival else 0
            with session_scope() as s:
                for i, site in enumerate(SITES):
                    s.add(LabSample(run_id=run_id, device=device, seq=i, trial=forced is not None, record=LabRecord(
                        v=2, host=site, recorded_at=datetime.now(timezone.utc).isoformat(),
                        fcp_ms=500 - faster + 3 * (len(rig.turns) % 3), lcp_ms=900 - faster + 5 * (len(rig.turns) % 2))))
        rig.open -= 1
        return got

    monkeypatch.setattr(desktop, "give_turn", turn)
    yield rig
    test_queue.halt(nas_trial.NAME, "test over")
    _until(lambda: not test_queue.active())
    with session_scope() as s:
        clean(s)


def _apart(monkeypatch, rig):  # noqa: F811
    monkeypatch.setattr(nas_trial, "_far_apart", lambda session, home: [(rig.rival, rig.home)])


def _tonight(client):
    got = client.post("/api/nas-trial")
    assert got.status_code == 200, got.text
    assert got.json()["state"] == "booked"
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        night = s.query(NasTrialNight).one()
        night.starts_at, night.ends_at = now - timedelta(minutes=1), now + timedelta(hours=1)


def _go(rig, monkeypatch, pairs):  # noqa: F811
    """One scheduler tick; the night ends by itself after this many pairs."""
    real, begun = nas_trial._next, []

    def counted(*args):
        begun.append(1)
        if len(begun) == pairs:
            ends = len(rig.turns) + 4
            monkeypatch.setattr(test_queue, "_may_go_on", lambda *_: len(rig.turns) < ends)
        return real(*args)

    monkeypatch.setattr(nas_trial, "_next", counted)
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    assert normalize(rig.discover()) == rig.baseline and coordinator.owner() is None
    with session_scope() as s:
        assert s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count() == 0


def test_the_night_starts_with_one_profile_against_itself_on_each_device_in_turn(client, nas, monkeypatch):
    _tonight(client)
    with session_scope() as s:  # left by a restart part-way through
        s.add(NasTrialPair(night_id=s.query(NasTrialNight).one().id, a=nas.home, b=nas.home))
    _go(nas, monkeypatch, 2)
    assert nas.turns == [("PC", BASE), (NAS, BASE)] * 4
    assert nas.reconfigures == 0  # nothing to switch
    got = client.get("/api/nas-trial").json()
    here, pc = got["sides"]
    assert (here["device"], here["loads"], here["usable"], here["same_pairs"]) == ("nas", 8, 8, 2)
    assert (pc["device"], pc["loads"], pc["usable"], pc["same_pairs"]) == ("pc", 8, 8, 2)
    assert here["first_paint_ms"] is not None and got["matches"] == [] and got["unfinished"] == 1


@pytest.mark.parametrize("gap, says", [(40, "same"), (-40, "opposite"), (0, "unclear")])
def test_then_profiles_far_apart_and_whether_the_nas_names_the_same_winner(client, nas, monkeypatch, gap, says):
    nas.nas_gap = gap
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    _go(nas, monkeypatch, 12)
    assert {d for d, _q in nas.turns[::2]} == {"PC"} and {d for d, _q in nas.turns[1::2]} == {NAS}
    # Each switch is followed by both devices, and two pairs in a row share the profile between them.
    halves = [q for _d, q in nas.turns[::2]]
    assert halves == [q for _d, q in nas.turns[1::2]]
    assert halves[:4] in ([BASE, 3000, 3000, BASE], [3000, BASE, BASE, 3000])
    [match] = client.get("/api/nas-trial").json()["matches"]
    assert match["winner"]["fingerprint"] == nas.rival
    assert (match["pairs"], match["enough"], match["pc_says"], match["nas_says"]) == (12, True, "same", says)
    assert match["pc_first_paint"]["ms"] == pytest.approx(40, abs=8) and match["pc_first_paint"]["wins"] == 12
    assert match["nas_first_paint"]["ms"] == pytest.approx(gap, abs=8)


@pytest.mark.parametrize("profiles, wanted", [
    (["p1", "p2", "stuck", "p4", "p5", "p6", "p7"], [("p1", "p7"), ("p2", "p6")]),  # the one in the middle meets nobody
    (["p1", "stuck"], []), (["p1"], []), ([], [])])
def test_the_fastest_on_the_pc_meet_the_slowest_it_can_switch_to(monkeypatch, profiles, wanted):
    monkeypatch.setattr(nas_trial, "MATCHUPS", 2)
    monkeypatch.setattr(matchmaking, "standings", lambda session: [
        Placed(fingerprint=fp, behind_pct=i, pairs=9) for i, fp in enumerate([*profiles, SQM_OFF_FINGERPRINT])])
    monkeypatch.setattr(first_look, "_settings_to_reach", lambda fp, home: ([], "no" if fp == "stuck" else None))
    home = Home(live=[], baseline=[], fingerprint="p1", sqm_off=False)
    with session_scope() as s:
        assert nas_trial._far_apart(s, home) == wanted


def test_nothing_from_a_trial_night_reaches_a_head_to_head(client, nas, monkeypatch):
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    _go(nas, monkeypatch, 2)
    with session_scope() as s:
        assert lab.window_readings(s, None) == [] and lab.crown_matchups(s).matchups == []
        # The PC's own loads still count for the profiles they ran on; the NAS's never do.
        assert sum(r.loads for r in lab.summary(s).rows) == 8
        assert {x.device for r in lab_loads.every_load(s, "first_paint").rows for x in r.loads} == {"PC"}


def test_a_failure_part_way_puts_the_settings_back_and_shows_as_unfinished(client, nas, monkeypatch):
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    nas.on_leg = lambda n: "not_started" if n == 4 else "measured"
    _go(nas, monkeypatch, 5)
    assert len(nas.turns) == 4
    got = client.get("/api/nas-trial").json()
    assert got["unfinished"] == 1 and got["matches"] == [] and got["state"] in ("waiting", "testing")


def test_a_stop_ends_the_night_and_a_booking_can_be_cancelled(client, nas):
    _tonight(client)
    nas.on_leg = lambda n: "wait"
    assert test_queue.step()
    _until(lambda: nas.turns)
    assert client.post("/api/nas-trial/stop").json()["state"] == "done"
    _until(lambda: not test_queue.active())
    test_queue._not_before = 0.0
    assert not test_queue.step() and normalize(nas.discover()) == nas.baseline
    assert client.post("/api/nas-trial").json()["state"] == "booked"
    assert client.post("/api/nas-trial/stop").json()["state"] == "done"


def test_the_race_sits_out_only_when_the_nas_is_there(client, nas, monkeypatch):
    _tonight(client)
    monkeypatch.setattr(scheduler, "_schedule_due", lambda *a: True)
    monkeypatch.setitem(scheduler._state, "duel_last_date", None)
    started = []
    monkeypatch.setattr("pathbrain.duel.start", lambda *a, **k: started.append(a))
    assert not scheduler._maybe_run_duel() and started == []
    desktop.forget(NAS)
    monkeypatch.setitem(scheduler._state, "duel_last_date", None)
    assert scheduler._maybe_run_duel() and len(started) == 1
    assert not test_queue.step()
    # PathBrain restarted during the trial: the race doesn't slip in before the NAS is back.
    with session_scope() as s:
        s.add(NasTrialPair(night_id=s.query(NasTrialNight).one().id, a=nas.home, b=nas.home))
    monkeypatch.setitem(scheduler._state, "duel_last_date", None)
    assert not scheduler._maybe_run_duel() and len(started) == 1


def test_it_says_why_it_cannot_be_booked(client, nas):
    desktop.forget(NAS)
    got = client.get("/api/nas-trial").json()
    assert (got["state"], got["cannot"], got["night_from"]) == ("none", "The NAS's Edge isn't connected.", None)
    assert client.post("/api/nas-trial").status_code == 422


def test_a_matchup_that_keeps_breaking_off_is_left_for_the_night(client, nas, monkeypatch):
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    a, b = sorted((nas.home, nas.rival))
    with session_scope() as s:
        night = s.query(NasTrialNight).one().id
        live = nas.discover()
        home = Home(live=live, baseline=normalize(live), fingerprint=nas.home, sqm_off=False)
        ask = lambda: nas_trial._next(s, night, home)[0]  # noqa: E731
        assert ask() == (a, b, nas.rival)
        s.add_all([NasTrialPair(night_id=night, a=a, b=b, pc_winner=nas.rival, note="broke off") for _ in range(3)])
        s.flush()
        assert ask() == (nas.home, nas.home, None)


def test_the_real_turn_goes_to_the_nas_only_when_it_is_named(nas, monkeypatch):
    """`desktop.give_turn` itself: PathBrain never picks the trial device, and gives it the turn it is asked for."""
    with session_scope() as s:
        cfg = lab.lab_config({"lab": {"enabled": True}})
        assert desktop.next_up(NAS) is None and nas_trial._nas(s).device == NAS
    seen = []

    def stopped():
        seen.append(desktop.turn().device)
        return True

    assert nas.give_turn(1, cfg, forced=desktop.seen(NAS), stopped=stopped) == "stopped"
    assert seen == [NAS]


@pytest.mark.parametrize("lands", [False, True])
def test_a_switch_that_times_out_ends_with_the_live_settings(client, nas, monkeypatch, lands):
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    nas.on_leg = lambda n: nas.fail_next("timeout", land=lands) or "measured" if n == 2 else "measured"
    _go(nas, monkeypatch, 1)


def test_a_firewall_that_reboots_gets_the_settings_when_it_returns(client, nas, monkeypatch):
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    nas.on_leg = lambda n: nas.dark(500) or "measured" if n == 4 else "measured"
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    test_queue._retry_at = 0.0
    test_queue.keep_promises()  # still dark
    assert not test_queue.step()
    nas.dark(0)
    test_queue._retry_at = 0.0
    test_queue.keep_promises()
    _until(lambda: not test_queue.active())
    assert normalize(nas.discover()) == nas.baseline
    with session_scope() as s:
        assert s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count() == 0


def test_a_night_gives_way_inside_a_pair_and_does_not_blame_the_matchup(client, nas, monkeypatch):
    monkeypatch.setattr(nas_trial, "SAME_PAIRS", 0)
    _apart(monkeypatch, nas)
    _tonight(client)
    monkeypatch.setattr(test_queue, "_may_go_on", lambda *_: len(nas.turns) < 2)
    test_queue.hurry()
    assert test_queue.step()
    _until(lambda: not test_queue.active())
    assert len(nas.turns) == 2 and normalize(nas.discover()) == nas.baseline
    with session_scope() as s:
        assert [p.note for p in s.query(NasTrialPair)] == [nas_trial.GAVE_WAY]
