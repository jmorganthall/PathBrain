"""The SQM off match (`off_match`): SQM off meets each profile in front once, its pairs count, it stops
by itself, and shaping is back on whatever happens."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from pathbrain import coordinator, first_look, lab_pairs, matchmaking, off_match, session_runtime, test_queue
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.models import AlldayPair, AppConfig, LabPair
from pathbrain.providers import mock as mock_mod
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT as OFF, fingerprint, normalize

from tests.test_allday import MET_LATELY, _until, rig  # noqa: F401 — the fixture


@pytest.fixture()
def match(rig, monkeypatch):  # noqa: F811
    """The live settings and the rival are in front. The live ones load 20 ms faster than the rest."""
    def clean(s):
        s.query(AppConfig).filter(AppConfig.key == off_match.KEY).delete()
        save_config(s, {"allday": {"enabled": False}})

    with session_scope() as s:
        clean(s)
    first_look._known.clear()
    front = [rig.home, OFF, rig.rival]
    monkeypatch.setattr(matchmaking, "standings", lambda session: [SimpleNamespace(fingerprint=fp) for fp in front])
    rig.baseline, rig.front = normalize(rig.discover()), front
    yield rig
    test_queue.halt(off_match.NAME, "test over")
    _until(lambda: not test_queue.active())
    mock_mod._PIPE_ENABLED.clear()
    with session_scope() as s:
        clean(s)


def _go():
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())


def _is_back(rig):  # noqa: F811
    assert normalize(rig.discover()) == rig.baseline and coordinator.owner() is None
    with session_scope() as s:
        assert s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count() == 0


def _start(client):
    got = client.post("/api/sqm-off-match")
    assert got.status_code == 200, got.text
    return got.json()


def _view(client):
    return client.get("/api/sqm-off-match").json()


def test_sqm_off_meets_everyone_in_front_once_and_then_it_ends(client, match):
    assert _view(client)["state"] == "none"
    assert _start(client)["state"] == "waiting"
    assert client.post("/api/sqm-off-match").status_code == 422
    _go()
    home, rival = match.home, match.rival
    assert [fp for fp, _q in match.legs] == [OFF, home, home, OFF, OFF, rival, rival, OFF]
    assert match.reconfigures == 14, "two pipes off or on six times, and the rival's one setting there and back"
    _is_back(match)
    got = _view(client)
    assert (got["state"], got["pairs"], got["pairs_planned"], got["compared"]) == ("done", 4, 4, 4)
    assert got["gaps"] == [{"measure": "first_paint", "slower_ms": 10.0, "faster_in": 0},
                           {"measure": "largest_paint", "slower_ms": 0.0, "faster_in": 0}]
    assert not test_queue.step()


def test_its_pairs_count_like_any_other_head_to_head(client, match):
    _start(client)
    _go()
    with session_scope() as s:
        assert {p.why for p in s.query(LabPair)} == {"sqm_off"}
        assert len(lab_pairs.stored(s)) == 4
        assert MET_LATELY(s) == Counter({frozenset((OFF, match.home)): 2, frozenset((OFF, match.rival)): 2})


def test_it_carries_on_where_it_was_cut_short(client, match):
    match.on_leg = lambda n: "timed_out" if n == 4 else "measured"  # in the second pair
    _start(client)
    _go()
    _is_back(match)
    assert (_view(client)["state"], _view(client)["pairs"]) == ("waiting", 1)
    test_queue.reset()  # PathBrain restarts
    test_queue.keep_promises()
    _go()
    assert [fp for fp, _q in match.legs[4:]] == [match.home, OFF, OFF, match.rival, match.rival, OFF]
    assert (_view(client)["state"], _view(client)["pairs"]) == ("done", 4)
    _is_back(match)


def test_stopping_turns_shaping_back_on(client, match):
    match.on_leg = lambda n: "wait"  # on SQM off
    _start(client)
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: len(match.legs) == 1)
    assert fingerprint(normalize(match.discover())) == OFF
    assert client.post("/api/sqm-off-match/stop").json()["state"] == "done"
    _until(lambda: not test_queue.active())
    _is_back(match)


@pytest.mark.parametrize("land", [False, True])
def test_a_write_that_times_out_is_not_sent_again_and_shaping_comes_back(client, match, land):
    match.fail_next("timeout", land=land)
    _start(client)
    _go()
    _is_back(match)
    got = _view(client)
    assert got["state"] == "done"
    assert (got["pairs"], bool(got["says"])) == ((4, False) if land else (0, True))
    assert len(match.legs) == (8 if land else 0)


def test_a_firewall_that_reboots_ends_the_match_and_gets_its_settings_back(client, match, monkeypatch):
    monkeypatch.setattr(session_runtime, "FIREWALL_BACKOFF_S", (0.0, 0.0))
    match.on_leg = lambda n: match.dark(500) or "measured"  # gone while the PC measures SQM off
    _start(client)
    _go()
    assert test_queue.owes() and _view(client)["state"] == "done"
    match.dark(0)
    test_queue._retry_at = 0.0
    test_queue.keep_promises()
    _is_back(match)
    assert not test_queue.step()


def test_a_profile_the_firewall_cannot_take_is_never_an_opponent(client, match, monkeypatch):
    match.front.append("nosuchprofile")
    monkeypatch.setattr(off_match, "OPPONENTS", 2)
    match.front.insert(0, "gone")
    _start(client)
    _go()
    assert {fp for fp, _q in match.legs} == {OFF, match.home, match.rival}


def test_it_starts_nothing_while_sqm_is_off(client, match):
    test_queue.unshape(match)
    before = match.reconfigures
    _start(client)
    _go()
    assert match.legs == [] and match.reconfigures == before
    assert "SQM is off" in _view(client)["says"]
    test_queue.reshape(match, match.baseline)
