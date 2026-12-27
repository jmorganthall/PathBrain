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
from pathbrain.domain.matchmaking import TestingTime
from pathbrain.models import LabPair, LabSample, Run, RunStatus
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

from tests.test_allday import MET_LATELY, _until, rig  # noqa: F401 — the fixture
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
    matchmaking.reset()
    monkeypatch.setattr(matchmaking, "met_lately", MET_LATELY)  # `rig` lets the same two play on and on
    with session_scope() as s:
        s.query(LabPair).delete()
        s.query(LabSample).delete()
        save_config(s, {"testing_time": TestingTime().model_dump()})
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
    """One turn. When it only finds that the other kind of test is due, that one's turn too."""
    was = night._light
    test_queue._not_before = 0.0
    if not test_queue.step():
        return False
    _until(lambda: not test_queue.active(), 30)
    with session_scope() as s:
        over = night._stopped(s, datetime.now(timezone.utc))
    return True if night._light is was or over or test_queue.seconds_to_wait() > 0 else _tick()


def _start() -> None:
    """Begin a turn of light tests, and don't wait for it."""
    night._light = True
    test_queue._not_before = 0.0
    assert test_queue.step()


def _share(s, **shares) -> None:
    save_config(s, {"testing_time": {"night": {"top": 0, "challengers": 0, "untested": 0, **shares}}})


def _next(s, able, when="day", **kw):
    turn = matchmaking.next_turn(s, lambda fp: fp in able, when, **kw)
    return turn and (turn.group, turn.match)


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


def test_with_nothing_compared_yet_everyone_gets_one_light_test_first(client, tonight):
    tonight.stop_after(5)
    assert _tick()
    order = [fp for fp, _q in tonight.legs]
    assert sorted(order) == sorted([tonight.home, *tonight.fps, SQM_OFF_FINGERPRINT])
    assert _is_home(tonight) and _owed() == 0
    with session_scope() as s:
        assert not lab.crown_matchups(s).matchups, "a light test is no head-to-head"
        assert s.query(Run).filter(Run.status == RunStatus.FIRST_LOOK).count() == 5
        assert {p.fingerprint for p in matchmaking.standings(s)} == set(order)
    got = client.get("/api/night").json()
    assert (got["tested"], got["untried"]) == (5, 0)


def test_then_every_two_meet_once_and_the_night_waits_for_them_to_rest(client, tonight):
    assert _tick()
    legs = [fp for fp, _q in tonight.legs][5:]
    sets = [tuple(legs[i:i + 4]) for i in range(0, len(legs), 4)]
    assert all(a == d and b == c and a != b for a, b, c, d in sets)
    assert len(sets) == len({frozenset(x) for x in sets}) == 10, "five profiles, each two once"
    assert _is_home(tonight) and _owed() == 0 and test_queue.seconds_to_wait() > 200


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
    tonight.stop_after(9)
    assert _tick()
    with session_scope() as s:
        whys = Counter(s.scalars(select(LabPair.why).where(LabPair.first_run_id > last)))
    assert whys["night"] == 2 and whys["first_look"] >= 4 and set(whys) == {"night", "first_look"}


def test_a_profile_whose_loads_do_not_count_is_tried_again_but_not_forever(tonight, monkeypatch):
    monkeypatch.setattr(night.lab_pairs, "record", lambda *a: False)
    assert _tick()
    tried = Counter(fp for fp, _q in tonight.legs)
    assert set(tried.values()) == {first_look.TRIES} and set(tried) == {tonight.home, *tonight.fps, SQM_OFF_FINGERPRINT}


def test_number_one_plays_the_others_the_closest_first_and_nobody_twice_in_eight_hours(tonight):
    a, b, c = tonight.fps
    _raced(a, b, 60, 1, 900, light=True)
    _raced(b, c, 60, 1, 860, light=True)
    seen = []
    with session_scope() as s:
        for _ in range(3):
            group, match = _next(s, [a, b, c])
            seen.append((group, set(match)))
            matchmaking.begin(match)
        assert seen == [("top", {a, b}), ("top", {a, c}), ("top", {b, c})], "number one against each, then number two"
        assert _next(s, [a, b, c]) is None
    matchmaking.reset()
    _raced(a, b, 60, 1, 7 * 60)
    with session_scope() as s:
        assert set(_next(s, [a, b, c])[1]) == {a, c}, "a and b met seven hours ago"
        matchmaking.begin((a, c))
        assert set(_next(s, [a, b, c])[1]) == {b, c}
        save_config(s, {"testing_time": {"rest_hours": 6}})
        assert set(_next(s, [a, b, c])[1]) == {a, b}


def test_number_one_meets_everyone_before_any_other_two_meet(tonight):
    """Josh, 2026-12-27: "Is there any value to racing #4 vs #5? Shouldn't it constantly be #1 vs the other 11?"""
    a, b, c = tonight.fps
    home, off = tonight.home, SQM_OFF_FINGERPRINT
    for i, two in enumerate(pairwise((a, b, c, home, off))):
        _raced(*two, 60, 1, 1500 - 40 * i, light=True)
    everyone = [a, b, c, home, off]
    met = []
    with session_scope() as s:
        save_config(s, {"testing_time": {"top": 3}})
        while (turn := _next(s, everyone)) is not None:
            met.append(turn)
            matchmaking.begin(turn[1])
    assert {group for group, _m in met[:4]} == {"top", "challengers"}
    assert {frozenset(m) for _g, m in met[:4]} == {frozenset((a, x)) for x in everyone if x != a}
    assert {frozenset(m) for _g, m in met[4:7]} == {frozenset((b, x)) for x in (c, home, off)}, "then number two does"
    assert len(met) == 10


def test_a_new_number_one_starts_its_own_run_at_once(tonight):
    a, b, c = tonight.fps
    _raced(a, b, 60, 1, 1500, light=True)
    _raced(b, c, 60, 1, 1400, light=True)
    with session_scope() as s:
        assert _next(s, [a, b, c]) == ("top", (a, b))
        assert _next(s, [b, c]) == ("top", (b, c)), "one that can't be used now is passed over"
    _raced(c, a, 200, 3, 1300)
    with session_scope() as s:
        assert _next(s, [a, b, c])[1][0] == c


def test_sqm_off_is_met_but_never_leads_the_field(tonight):
    a, b, _c = tonight.fps
    _raced(SQM_OFF_FINGERPRINT, b, 200, 3, 1500, light=True)
    _raced(a, b, 60, 1, 1300, light=True)
    with session_scope() as s:
        assert _next(s, [a, b, SQM_OFF_FINGERPRINT]) == ("top", (a, SQM_OFF_FINGERPRINT))


def test_the_time_is_shared_not_the_turns_and_a_group_with_nothing_left_gives_its_share_away(tonight):
    shares = TestingTime().night
    minutes, turn = Counter(), {"top": 5, "challengers": 5, "untested": 1}
    for _ in range(400):
        group = matchmaking._whose_turn("night", shares, turn)
        matchmaking.spend("night", group, turn[group])
        minutes[group] += turn[group]
    total = sum(minutes.values())
    assert {g: round(100 * n / total) for g, n in minutes.items()} == {"top": 30, "challengers": 30, "untested": 40}
    for _ in range(100):  # no untested ones left: their share is the others'
        group = matchmaking._whose_turn("night", shares, ["top", "challengers"])
        assert group != "untested"
        matchmaking.spend("night", group, 5)
    after = [g for _ in range(20) if matchmaking.spend("night", g := matchmaking._whose_turn("night", shares, turn), turn[g]) is None]
    assert {"top", "challengers"} & set(after), "and they don't get it back later"
    assert matchmaking._whose_turn("day", TestingTime().day, ["untested"]) is None, "never by day"


def test_the_shares_can_be_changed_and_a_wrong_one_is_refused(client, tonight):
    got = client.get("/api/testing-time").json()
    assert got["day"] == {"top": 40, "challengers": 60} and got["night"] == {"top": 30, "challengers": 30, "untested": 40}
    assert (got["rest_hours"], got["top"]) == (8, 12)
    with session_scope() as s:
        save_config(s, {"testing_time": {"challengers": 20}})  # saved before number one raced everyone
    assert client.get("/api/testing-time").json() == got
    new = {**got, "rest_hours": 4, "day": {"top": 80, "challengers": 20}}
    assert client.put("/api/testing-time", json=new).json() == new == client.get("/api/testing-time").json()
    assert client.put("/api/testing-time", json={**got, "day": {"top": 0, "challengers": 0}}).status_code == 422
    assert client.put("/api/testing-time", json={**got, "rest_hours": 0}).status_code == 422


def test_a_restart_goes_on_with_what_is_left(tonight):
    with session_scope() as s:
        _share(s, untested=100)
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
    _start()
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
    _start()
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
    tonight.stop_after(5)
    assert _tick()
    order = [fp for fp, _q in tonight.legs]
    assert all(a != b for a, b in pairwise(order)) and max(Counter(order).values()) == 1
