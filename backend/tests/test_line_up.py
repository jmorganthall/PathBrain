"""The line-up (`line_up`): very different profiles all race each other in rounds, the slow ones nowhere
else, and the person's settings are back after every round whatever happens."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from pathbrain import coordinator, first_look, lab_pairs, line_up, matchmaking, session_runtime, test_queue
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.models import AlldayPair, AppConfig, FirewallWrite, LabPair
from pathbrain.providers import mock as mock_mod
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT as OFF, fingerprint, normalize

from tests.test_allday import MET_LATELY, _until, rig  # noqa: F401 — the fixture


@pytest.fixture()
def one_pipe(monkeypatch):
    """A firewall PathBrain can write all of. The mock's second pipe can't be addressed."""
    both = mock_mod.MockProvider.discover
    monkeypatch.setattr(mock_mod.MockProvider, "discover", lambda self: both(self)[:1])


@pytest.fixture()
def up(one_pipe, rig, monkeypatch):  # noqa: F811
    """Number one is the stored rival. Two profiles are written: one at the live speed and a slow one."""
    def clean(s):
        s.query(AppConfig).filter(AppConfig.key == line_up.KEY).delete()
        save_config(s, {"allday": {"enabled": False}})

    with session_scope() as s:
        clean(s)
    first_look._known.clear()
    monkeypatch.setattr(matchmaking, "met_lately", MET_LATELY)
    monkeypatch.setattr(matchmaking, "standings", lambda session: [SimpleNamespace(fingerprint=fp) for fp in (OFF, rig.rival, rig.home)])
    monkeypatch.setattr(line_up, "MADE", (line_up.Made("Strict", 900, 300, 2, 20, 1024), line_up.Made("Slow", 300, 300, 5, 100, 1024)))
    monkeypatch.setattr(line_up, "ROUNDS", 2)
    yield rig
    test_queue.halt(line_up.NAME, "test over")
    _until(lambda: not test_queue.active())
    mock_mod._PIPE_ENABLED.clear()
    with session_scope() as s:
        clean(s)


def _go():
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: not test_queue.active())


def _is_back(rig):  # noqa: F811
    assert fingerprint(normalize(rig.discover())) == rig.home and coordinator.owner() is None
    with session_scope() as s:
        assert s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count() == 0


def _start(client):
    got = client.post("/api/line-up")
    assert got.status_code == 200, got.text
    return got.json()


def _view(client):
    return client.get("/api/line-up").json()


def _rested(monkeypatch):
    """Hours later: everybody may meet again."""
    monkeypatch.setattr(matchmaking, "met_lately", lambda session: Counter())
    matchmaking.reset()


def test_everyone_meets_everyone_once_a_round_and_rests_before_the_next(client, up, monkeypatch):
    assert _view(client)["state"] == "none"
    _start(client)
    assert client.post("/api/line-up").status_code == 422
    _go()
    got = _view(client)
    fps = [e["fingerprint"] for e in got["entrants"]]
    assert [e["name"] for e in got["entrants"]] == ["SQM off", "Number one at the start", "Strict", "Slow"]
    assert fps[:2] == [OFF, up.rival]
    met = Counter(frozenset((a[0], b[0])) for a, b in zip(up.legs[::2], up.legs[1::2]))
    assert len(up.legs) == 24 and len(met) == 6 and set(met.values()) == {2}
    assert (got["state"], got["round"], got["matchups"], got["matchups_planned"]) == ("waiting", 2, 0, 6)
    assert {e["compared"] for e in got["entrants"]} == {6}
    _is_back(up)
    assert not test_queue.step(), "the same two rest first"

    first = [fp for fp, _q in up.legs]
    _rested(monkeypatch)
    _go()
    assert _view(client)["state"] == "done"
    assert [fp for fp, _q in up.legs[24:28]] == [first[1], first[0], first[0], first[1]], "the other goes first"
    _is_back(up)
    assert not test_queue.step()


def test_its_pairs_count_but_nothing_else_races_the_profiles_it_wrote(client, up, monkeypatch):
    _start(client)
    _go()
    with session_scope() as s:
        assert {p.why for p in s.query(LabPair)} == {"line_up"}
        assert len(lab_pairs.stored(s)) == 12
        made = line_up.kept_apart(s)
        assert len(made) == 2 and up.rival not in made
        fps = [*made, up.rival, up.home]
        monkeypatch.setattr(matchmaking, "standings", lambda session: [SimpleNamespace(fingerprint=fp) for fp in fps])
        for when in ("day", "night"):
            turn = matchmaking.next_turn(s, lambda fp: True, when)
            assert turn is not None and set(turn.match) == {up.rival, up.home}


def test_it_carries_on_in_the_middle_of_a_matchup(client, up):
    up.on_leg = lambda n: "timed_out" if n == 4 else "measured"  # in the second pair
    _start(client)
    _go()
    _is_back(up)
    assert _view(client)["matchups"] == 0
    test_queue.reset()  # PathBrain restarts
    test_queue.keep_promises()
    _go()
    legs = [fp for fp, _q in up.legs]
    assert legs[4:6] == [legs[1], legs[0]] and len(legs) == 4 + 2 + 20
    with session_scope() as s:
        assert s.query(LabPair).count() == 12
    _is_back(up)


@pytest.mark.parametrize("which,out", [(0, True), (10, False)])
def test_slower_profiles_are_out_if_a_first_speed_change_cuts_the_connection(client, up, which, out):
    """One break among the first is enough. Later, one may be the line's own."""
    def leg(n):
        with session_scope() as s:
            rows = s.query(FirewallWrite).filter(FirewallWrite.field.contains("download_bandwidth")).order_by(FirewallWrite.id).all()
            for i, row in enumerate(rows):
                row.gap_ms = 1500.0 if i == which else 0.0
        return "measured"

    up.on_leg = leg
    _start(client)
    _go()
    slow = _view(client)["entrants"][3]
    assert bool(slow["skipped"]) is out
    assert slow["compared"] == (2 if out else 6)
    assert all(not e["skipped"] for e in _view(client)["entrants"][:3])
    _is_back(up)


def test_stopping_puts_everything_back_and_starting_carries_on(client, up):
    up.on_leg = lambda n: "wait" if n == 6 else "measured"
    _start(client)
    test_queue._not_before = 0.0
    assert test_queue.step()
    _until(lambda: len(up.legs) == 6)
    assert client.post("/api/line-up/stop").json()["state"] == "stopped"
    _until(lambda: not test_queue.active())
    _is_back(up)
    assert not test_queue.step()
    assert (_start(client)["state"], _view(client)["matchups"]) == ("waiting", 1)


@pytest.mark.parametrize("land", [False, True])
def test_a_write_that_times_out_is_not_sent_again(client, up, land):
    up.fail_next("timeout", land=land)
    _start(client)
    _go()
    _is_back(up)
    got = _view(client)
    assert (got["state"], len(up.legs)) == (("waiting", 24) if land else ("stopped", 0))
    assert bool(got["says"])


def test_a_firewall_that_reboots_stops_it_and_gets_its_settings_back(client, up, monkeypatch):
    monkeypatch.setattr(session_runtime, "FIREWALL_BACKOFF_S", (0.0, 0.0))
    up.on_leg = lambda n: (up.dark(500) if n == 2 else None) or "measured"  # gone while on the slow one
    _start(client)
    _go()
    assert test_queue.owes() and _view(client)["state"] == "stopped"
    up.dark(0)
    test_queue._retry_at = 0.0
    test_queue.keep_promises()
    _is_back(up)
    assert not test_queue.step()


def test_it_never_runs_a_pipe_faster_than_now(client, up, monkeypatch):
    monkeypatch.setattr(line_up, "MADE", (line_up.Made("Too fast", 1000, 300, 5, 100, 1024),))
    _start(client)
    _go()
    assert [e["name"] for e in _view(client)["entrants"]] == ["SQM off", "Number one at the start"]


