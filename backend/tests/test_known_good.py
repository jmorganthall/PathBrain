"""Known good profiles (`known_good`): who is tested at any hour, and who the night keeps."""
from __future__ import annotations

import pytest

from pathbrain import allday, duel, known_good, pc_order
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import Matchups, NextTest, PcStanding

from tests.test_pc_order import CROWN, FAST, MID, SLOW, _own_data, _ring  # noqa: F401 — the fixture

NAS = {CROWN: 60.0, "old-best": 90.0, "new-a": 50.0}


@pytest.fixture()
def switched_on(monkeypatch):
    monkeypatch.setattr(allday, "_settings_of", lambda fp: [{"label": "wan", "quantum": 2000}])
    monkeypatch.setattr(duel, "ring_order", lambda session: ["old-best"])
    with session_scope() as s:
        save_config(s, {"allday": {"enabled": True, "profiles": []}})
    yield
    with session_scope() as s:
        save_config(s, {"allday": {"enabled": False, "profiles": []}})


def test_who_is_known_good_and_in_what_order(monkeypatch):
    def pc(result, pairs):
        return PcStanding(result=result, pairs=pairs, detail="")

    said = {"few": pc("open", 5), "tried": pc("open", 6), "nearly": pc("open", 20), "lost": pc("lost", 9),
            "behind": pc("behind", 6), "close": pc("close", 24)}
    monkeypatch.setattr(pc_order, "results", lambda *_: said)
    monkeypatch.setattr(duel, "ring_order", lambda _s: ["lost", "old", *[f"old-{i}" for i in range(20)]])
    with session_scope() as s:
        got = known_good.best_first(s, Matchups(days=7), CROWN)
    assert got == ["nearly", "tried", "old", *[f"old-{i}" for i in range(8)], "close"]


def test_the_night_puts_untried_profiles_first_and_is_never_left_empty():
    def up(fp, tier):
        return NextTest(fingerprint=fp, tier=tier, tier_name="", why="")

    line = [up("asked", pc_order.FIRST), up("open", pc_order.UNSETTLED), up("new", pc_order.NEW), up("beaten", pc_order.BEATEN)]
    order = known_good.night_order(line, {"asked", "open"})
    assert [c.fingerprint for c in order] == ["asked", "new", "open", "beaten"]
    assert known_good.night_order(line[1:2], {"open"}) == line[1:2]


def test_the_night_hands_a_profile_over_after_six_pairs_that_dont_show_it_behind(monkeypatch, switched_on):
    d, _ = _ring(monkeypatch, {fp: MID for fp in NAS}, NAS)
    first = d.matchups[0]
    assert (first["challenger"], first["pc"]["result"], first["pc"]["pairs"]) == ("new-a", "open", 6)
    assert first["verdict"] == "draw" and "all-day testing carries on" in first["reason"]


def test_the_night_still_ends_a_clear_loss_itself(monkeypatch, switched_on):
    d, _ = _ring(monkeypatch, {CROWN: MID, "old-best": MID, "new-a": SLOW}, NAS)
    assert d.matchups[0]["challenger"] == "new-a" and d.matchups[0]["pc"]["result"] in ("behind", "lost")


def test_switched_off_the_night_is_as_it_was(monkeypatch):
    d, _ = _ring(monkeypatch, {CROWN: MID, "old-best": FAST, "new-a": MID}, NAS)
    assert d.matchups[0]["challenger"] == "old-best" and d.matchups[0]["pc"]["result"] == "won"


def test_a_list_a_person_chose_takes_only_those_off_the_night(switched_on):
    with session_scope() as s:
        save_config(s, {"allday": {"profiles": ["new-a"]}})
        assert allday.night_leaves(s, Matchups(days=7), CROWN, []) == ({"new-a"}, False)
