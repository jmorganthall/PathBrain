"""The night (`night`): head-to-heads among the best on the PC, with no profile to beat. A PC that has
compared too few to pick from gives every profile a light test first."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import pairwise

import pytest
from sqlalchemy import func, select

from pathbrain import duel, first_look, lab, lab_pairs, matchmaking, night, scheduler, test_queue
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.models import LabPair, LabSample, Run, RunStatus
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

from tests.test_allday import _until, rig  # noqa: F401 — the fixture
from tests.test_first_look import _is_home, _owed, looks  # noqa: F401 — the fixture


def _hours(start: timedelta, minutes: int = 360) -> None:
    at = datetime.now(timezone.utc) + start
    with session_scope() as s:
        save_config(s, {"duel": {"enabled": True, "continuous": False, "hour": at.hour, "minute": at.minute,
                                 "duration_minutes": minutes, "timezone": "UTC"}})


@pytest.fixture()
def tonight(looks, monkeypatch):  # noqa: F811
    """The night's hours are on, and the PC's pairs decide."""
    monkeypatch.setattr(first_look, "_field", lambda session: {fp: {"settings": None} for fp in looks.fps})
    night.reset()
    with session_scope() as s:
        s.query(LabSample).delete()
        save_config(s, {"lab": {"decides_crown": True}, "night": {"stopped_until": None}})
    _hours(timedelta(hours=-1))
    looks.stop_after = lambda n: setattr(looks, "on_leg", lambda i: "measured" if i < n else _stop_now())
    yield looks
    night.reset()
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": False}, "duel": {"enabled": False}, "night": {"stopped_until": None}})


def _stop_now() -> str:
    with session_scope() as s:
        night.stop(s)
    return "measured"


def _tick() -> bool:
    test_queue._not_before = 0.0
    if not test_queue.step():
        return False
    _until(lambda: not test_queue.active(), 30)
    return True


def _next(s, able):
    return matchmaking.next_match(s, lambda fp: fp in able)[0]


def _raced(a: str, b: str, gap_ms: int, pairs: int, start: int = 600, light: bool = False) -> None:
    """``pairs`` head-to-heads in which ``a`` painted ``gap_ms`` sooner, a few percent up and down."""
    with session_scope() as s:
        for i in range(pairs):
            ran = []
            for j, fp in enumerate((a, b)):
                at = datetime.now(timezone.utc) - timedelta(minutes=start - 20 * i - 5 * j)
                run = Run(label="x", status=RunStatus.FIRST_LOOK if light else RunStatus.PC_ONLY, settings_fingerprint=fp, started_at=at,
                          finished_at=at + timedelta(minutes=2))
                s.add(run)
                s.flush()
                ms = 500 + (gap_ms + i if j else 0)
                s.add(LabSample(run_id=run.id, device="PC", seq=0, received_at=at, record=LabRecord(
                    v=2, host="wikipedia.org", recorded_at=(at + timedelta(minutes=1)).isoformat(), fcp_ms=ms, lcp_ms=2 * ms)))
                ran.append(run.id)
            s.flush()
            assert lab_pairs.record(s, *ran, "first_look" if light else "night")


def test_every_profile_gets_one_light_test_before_any_gets_a_second(client, tonight):
    assert _tick()
    order = [fp for fp, _q in tonight.legs]
    assert sorted(order) == sorted([tonight.home, *tonight.fps, SQM_OFF_FINGERPRINT])
    assert _is_home(tonight) and _owed() == 0
    with session_scope() as s:
        assert not lab.crown_matchups(s).matchups, "a light test never picks a winner"
        assert s.query(Run).filter(Run.status == RunStatus.FIRST_LOOK).count() == 5
        assert [p.pairs for p in matchmaking.standings(s)] and {p.fingerprint for p in matchmaking.standings(s)} == set(order)
    got = client.get("/api/night").json()
    assert (got["tested"], got["untried"]) == (5, 0) and got["playing"] == []


def test_then_the_fastest_meet_back_to_back_and_everyone_gets_a_turn(client, tonight):
    assert _tick() and _tick()  # the light tests; then there are none left
    tonight.legs.clear()
    tonight.stop_after(24)
    assert _tick()
    sets = [tuple(fp for fp, _q in tonight.legs[i:i + 4]) for i in range(0, 24, 4)]
    assert all(a == d and b == c and a != b for a, b, c, d in sets)
    assert max(Counter(frozenset(x) for x in sets).values()) <= 2, "no matchup is worked on while others wait"
    assert _is_home(tonight) and _owed() == 0
    with session_scope() as s:
        met = {frozenset((h.a, h.b)): h.pairs for h in lab.crown_matchups(s).matchups}
    # Two sets on end can also leave their neighboring tests as a fair pair, so there may be more.
    assert sum(met.values()) >= 12 and len(met) >= 6
    assert client.get("/api/night").json()["state"] == "stopped" and not _tick()


@pytest.mark.parametrize("light", [False, True])
def test_the_nights_pairs_can_decide_the_winner_and_its_light_tests_cannot(tonight, light):
    a, b, _c = tonight.fps
    _raced(a, b, 100, 9, light=light)
    with session_scope() as s:
        assert [h.winner is not None for h in lab.crown_matchups(s).matchups] == ([] if light else [True])
        assert matchmaking.standings(s)[0].fingerprint == a, "both say where to look"


def test_what_the_night_measures_is_written_down_as_its_own(tonight):
    with session_scope() as s:
        last = s.scalar(select(func.max(Run.id))) or 0
    assert _tick() and _tick()
    tonight.legs.clear()
    tonight.stop_after(4)
    assert _tick()
    with session_scope() as s:
        whys = Counter(s.scalars(select(LabPair.why).where(LabPair.first_run_id > last)))
    assert whys["night"] == 2 and whys["first_look"] >= 4 and set(whys) == {"night", "first_look"}


def test_a_profile_whose_loads_do_not_count_is_tried_again_but_not_forever(tonight, monkeypatch):
    monkeypatch.setattr(night.lab_pairs, "record", lambda *a: False)
    for _ in range(first_look.TRIES):
        assert _tick() and night._light
    assert set(Counter(fp for fp, _q in tonight.legs).values()) == {first_look.TRIES}
    assert _tick() and not night._light


def test_once_the_pc_has_enough_to_pick_from_it_goes_straight_to_duels(client, tonight):
    a, b, c = tonight.fps
    _raced(a, b, 10, 1, 900, light=True)
    _raced(b, tonight.home, 10, 1, 800, light=True)
    _raced(tonight.home, "gone", 10, 1, 700, light=True)  # this firewall can't be put on it, so it doesn't count
    _raced(tonight.home, SQM_OFF_FINGERPRINT, 10, 1, 600, light=True)
    tonight.stop_after(4)
    assert _tick() and _tick()  # the first turn only finds that no light tests are needed
    assert len(tonight.legs) == 4 and c not in {fp for fp, _q in tonight.legs}, "the untried one waits for a first look"
    with session_scope() as s:
        assert s.query(LabPair).filter(LabPair.why == "night").count() == 2
    got = client.get("/api/night").json()
    assert (got["tested"], got["untried"]) == (0, 0) and len(got["playing"]) == 4
    assert _is_home(tonight) and _owed() == 0


def test_the_live_profile_has_no_special_place(tonight):
    a, b, c = tonight.fps
    _raced(a, tonight.home, 100, 9)
    _raced(a, b, 5, 1, 300)
    _raced(b, c, 5, 1, 200)
    with session_scope() as s:
        assert tonight.home not in _next(s, [tonight.home, a, b, c])


def test_a_settled_field_lets_the_next_one_in(tonight, monkeypatch):
    monkeypatch.setattr(matchmaking, "FIELD", 2)
    a, b, c = tonight.fps
    _raced(a, b, 100, 9)
    _raced(b, c, 100, 2, 200)
    with session_scope() as s:
        assert set(_next(s, [a, b, c])) == {a, c}


def test_one_that_wins_meets_the_current_winner_next(tonight, monkeypatch):
    """Only a profile that beat the winner replaces it, so that match has to be played."""
    monkeypatch.setattr(matchmaking, "FIELD", 2)
    a, b, slow = tonight.fps
    able = [tonight.home, a, b, slow]
    _raced(a, b, 100, 9)
    _raced(a, tonight.home, 1, 1, 200)
    _raced(b, slow, 100, 1, 100)
    with session_scope() as s:
        assert set(_next(s, able)) == {a, tonight.home}
        monkeypatch.setattr(matchmaking.verdict, "crown_fingerprint", lambda session: slow)
        assert _next(s, able) == (a, slow)
    _raced(a, slow, 100, 9, 2000)
    with session_scope() as s:
        assert set(_next(s, able)) == {a, tonight.home}, "settled, so on with the rest"


def test_a_restart_goes_on_with_what_is_left(tonight):
    tonight.on_leg = lambda n: "measured" if n < 3 else "timed_out"
    assert _tick()
    first = [fp for fp, _q in tonight.legs[:2]]
    night.reset()
    test_queue.reset()
    test_queue.keep_promises()
    tonight.legs.clear()
    tonight.on_leg = lambda n: "measured"
    assert _tick()
    again = [fp for fp, _q in tonight.legs]
    assert again[0] == tonight.home, "so this chain hangs together with the one before"
    assert len(again) == 4 and not set(first) & set(again[1:])


def test_it_only_runs_in_its_hours_and_only_when_the_pcs_pairs_decide(client, tonight):
    _hours(timedelta(hours=2))
    assert not _tick() and client.get("/api/night").json()["state"] == "booked"
    _hours(timedelta(hours=-2), minutes=60)
    assert not _tick()
    _hours(timedelta(hours=-1))
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": False}})
    assert not _tick() and client.get("/api/night").json()["state"] == "off"


def test_the_old_race_is_one_switch_away(client, tonight, monkeypatch):
    raced = []
    monkeypatch.setattr(duel, "start", lambda *a, **k: raced.append(1))
    monkeypatch.setattr(scheduler, "_schedule_due", lambda *a: True)
    monkeypatch.setitem(scheduler._state, "duel_last_date", None)
    tonight.on_leg = lambda n: "wait" if n == 2 else "measured"
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: len(tonight.legs) == 2)
    try:
        client.put("/api/night", json={"light_first": False})
        _until(lambda: not test_queue.active())
        assert _is_home(tonight) and _owed() == 0 and not _tick()
        got = client.get("/api/night").json()
        assert got["state"] == "race" and got["light_first"] is False and got["starts_at"]
        assert scheduler._maybe_run_duel() and raced
    finally:
        assert client.put("/api/night", json={"light_first": True}).json()["state"] != "race"


@pytest.mark.parametrize("decides", [True, False])
def test_the_old_race_starts_only_when_the_night_is_not_the_queues(tonight, monkeypatch, decides):
    raced = []
    monkeypatch.setattr(duel, "start", lambda *a, **k: raced.append(1))
    monkeypatch.setattr(scheduler, "_schedule_due", lambda *a: True)
    monkeypatch.setitem(scheduler._state, "duel_last_date", None)
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": decides}})
    assert scheduler._maybe_run_duel() is not decides and bool(raced) is not decides


def test_a_booked_first_look_has_the_night(client, tonight):
    client.post("/api/first-look", json={"tonight": True})
    assert test_queue._sources()[0] is first_look
    with session_scope() as s:
        assert test_queue._pick(s, datetime.now(timezone.utc))[0] is first_look


def test_stop_in_the_middle_puts_the_settings_back(client, tonight):
    tonight.on_leg = lambda n: "wait" if n == 3 else "measured"
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: len(tonight.legs) == 3)
    assert client.get("/api/night").json()["state"] == "testing"
    assert client.post("/api/night/stop").json()["state"] in ("restoring", "stopped")
    _until(lambda: not test_queue.active())
    assert _is_home(tonight) and _owed() == 0 and not _tick()


def test_one_bad_switch_costs_a_test_and_three_in_a_row_the_night(tonight, monkeypatch):
    writes = lambda: tonight.calls.count("apply_many")
    monkeypatch.setattr(night.random, "shuffle", lambda fps: fps.sort(key=lambda fp: fp not in tonight.fps))
    for n in range(1, 4):
        # The first switch of each try times out and doesn't land.
        tonight.fail_next("timeout", land=False)
        before = writes()
        assert _tick() and _is_home(tonight) and _owed() == 0
        assert writes() - before <= 3, "never sent again"
        with session_scope() as s:
            assert night._stopped(s, datetime.now(timezone.utc)) is (n == 3)
    assert {fp for fp, _q in tonight.legs} == {tonight.home}


def test_a_pc_that_leaves_pauses_the_night(tonight):
    tonight.on_leg = lambda n: "stopped" if n == 2 else "measured"
    assert _tick() and _is_home(tonight) and _owed() == 0
    assert test_queue.seconds_to_wait() > 200
    with session_scope() as s:
        assert not night._stopped(s, datetime.now(timezone.utc))


def test_no_two_neighbors_are_the_same_profile(tonight):
    assert _tick()
    order = [fp for fp, _q in tonight.legs]
    assert all(a != b for a, b in pairwise(order)) and max(Counter(order).values()) == 1
