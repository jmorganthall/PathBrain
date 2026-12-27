"""The lab deciding the crown (`verdict._lab`): off by default; when on, whoever is in front on the PC's
pairs has it, by any margin. With no pairs nobody does: not the ring's pick, and not a crown from before."""
from __future__ import annotations

from datetime import timedelta

import pytest

from pathbrain import crowning, grade_rule, verdict
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.verdict import Verdict
from pathbrain.models import AppConfig, Run, RunStatus, VerdictRecord

from tests.test_lab import NOW, _race, _window


@pytest.fixture(autouse=True)
def _ring(monkeypatch):
    monkeypatch.setattr(crowning, "resolve", lambda _s, _p: {
        "fingerprint": "ring-pick", "source": "ring", "policy": "ring", "detail": "ring"})


@pytest.fixture(autouse=True)
def _isolate():
    """Other files' lab windows would count here; these tests own the lab's data."""
    with session_scope() as s:
        s.query(Run).update({"status": RunStatus.FAILED})
        s.commit()
    with session_scope() as s:
        before = s.query(VerdictRecord.id).order_by(VerdictRecord.id.desc()).first()
    yield
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": False}})
        # Leave no crown behind: later tests read the sitting crown from this history.
        q = s.query(VerdictRecord)
        if before is not None:
            q = q.filter(VerdictRecord.id > before[0])
        q.delete()
        s.commit()


def _sitting(fp: str, policy: str = "lab"):
    with session_scope() as s:
        verdict.record(s, Verdict(fingerprint=fp, source=policy, policy=policy, detail="x"))
        s.commit()


def test_off_by_default_the_ring_decides():
    with session_scope() as s:
        assert verdict.current(s, None).fingerprint == "ring-pick"


def _verdict():
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
        return verdict.current(s, None)


@pytest.mark.parametrize("policy", ["ring", "lab"])
def test_one_pair_is_enough_and_so_is_the_smallest_lead(policy):
    """Josh, 2026-12-27: "If a pair is 0.001% better, crown it. If that changes later, move it back."""
    _sitting("sitting-crown", policy)
    _race("better", "sitting-crown", 1, {"fcp": 299.99, "lcp": 600}, {"fcp": 300, "lcp": 600})
    v = _verdict()
    assert (v.fingerprint, v.source, v.policy) == ("better", "lab", "lab")
    assert v.lead.runner_up == "sitting-crown" and v.lead.pct > 0
    assert v.lead.behind == {"first_paint": 0.001, "largest_paint": 0}, "one pair is trusted little"
    _sitting("better")
    _race("sitting-crown", "better", 2, {"fcp": 299, "lcp": 600}, {"fcp": 300, "lcp": 600}, hours_ago=10)
    assert _verdict().fingerprint == "sitting-crown", "and it moves back"


def test_nothing_compared_names_nobody():
    _sitting("sitting-crown")
    v = _verdict()
    assert (v.fingerprint, v.source, v.lead) == (None, "lab_hold", None)


def test_only_pairs_count_not_the_day_a_profile_ran_on():
    """``winner`` beats the crown in every pair, but was also measured alone on a slow evening, so
    its plain median is the worse one."""
    _sitting("sitting-crown")
    _race("winner", "sitting-crown", 10, {"fcp": 500, "lcp": 800}, {"fcp": 600, "lcp": 960})
    for i in range(12):
        _window("winner", NOW - timedelta(hours=16, minutes=-10 * i), fcp=1500, lcp=3000)
    assert _verdict().fingerprint == "winner"


def test_a_profile_with_only_light_tests_can_win_and_loses_it_when_it_races():
    """Josh, 2026-12-27: the crown was "getting beaten badly" on the chart, because only profiles that had
    raced could have it. Every pair counts now, and the winner says what it rests on."""
    from tests.test_night import _raced

    _raced("mid", "slow", 5, 1, 1000)
    _raced("new", "mid", 200, 1, 900, light=True)
    v = _verdict()
    assert v.fingerprint == "new" and (v.lead.pairs, v.lead.unmet, v.lead.profiles) == (1, 2, 3)
    _raced("mid", "new", 60, 6, 300)
    v = _verdict()
    assert v.fingerprint == "mid" and (v.lead.pairs, v.lead.unmet) == (8, 0)


def test_many_pairs_beat_one_lucky_test():
    from tests.test_night import _raced

    _raced("steady", "mid", 40, 40, 2000)
    _raced("lucky", "mid", 60, 1, 900, light=True)
    assert _verdict().fingerprint == "steady"


def test_loaded_windows_never_move_the_crown():
    _sitting("sitting-crown")
    _race("rival", "sitting-crown", 10, {"fcp": 500, "lcp": 800, "probe": 20}, {"fcp": 600, "lcp": 960, "probe": 60})
    v = _verdict()
    assert (v.fingerprint, v.source) == (None, "lab_hold")


def test_profiles_are_placed_through_the_ones_both_met_and_a_circle_still_has_a_leader():
    fast, mid, slow = ({"fcp": f, "lcp": 2 * f} for f in (400, 500, 600))
    _race("b", "c", 10, mid, slow, hours_ago=22)
    _race("a", "b", 10, fast, mid, hours_ago=18)
    v = _verdict()
    assert v.fingerprint == "a" and v.lead.runner_up == "b" and v.lead.profiles == 3
    _race("c", "a", 10, {"fcp": 480, "lcp": 960}, mid, hours_ago=14)
    assert _verdict().fingerprint == "a", "it won by more than it lost"


def test_sqm_off_cannot_take_the_crown_unless_the_methodology_allows_it():
    from pathbrain.methodology import current_judgement
    from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

    _sitting("sitting-crown")
    _race(SQM_OFF_FINGERPRINT, "sitting-crown", 10, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000})
    with session_scope() as s:
        allowed = current_judgement(s).allow_unshaped_crown
    assert _verdict().fingerprint == (SQM_OFF_FINGERPRINT if allowed else "sitting-crown")


def test_the_crown_defends_in_the_ring_while_the_lab_decides():
    from pathbrain import duel

    _sitting("sitting-crown")
    field = {"best_fingerprint": "pooled-best", "profiles": [
        {"fingerprint": fp, "settings": [], "overall": 50.0} for fp in ("pooled-best", "sitting-crown")]}
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
        assert duel.select_incumbent(s, field, None, {}, fused=False)[0] == "sitting-crown"


def test_with_no_winner_the_settings_in_use_defend_in_the_ring_not_an_old_pick():
    from pathbrain import duel
    from pathbrain.settings_profile import fingerprint

    _sitting("old-pick", "ring")
    in_use = [{"name": "Download", "quantum": 1514}]
    field = {"best_fingerprint": "old-pick", "profiles": [
        {"fingerprint": fp, "settings": [], "overall": 50.0} for fp in ("old-pick", fingerprint(in_use))]}
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
        assert duel.select_incumbent(s, field, in_use, {}, fused=False)[0] == fingerprint(in_use)


def test_the_read_says_who_leads_and_by_how_much(client):
    _race("early", "sitting-crown", 2, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000})
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
    now = client.get("/api/verdict").json()["verdict"]
    assert now["fingerprint"] == "early" and now["lead"]["behind"]["largest_paint"] == pytest.approx(2 * now["lead"]["behind"]["first_paint"], abs=0.01)
    assert now["lead"]["behind"]["first_paint"] > 0 and now["lead"]["pairs"] == 2 and now["lead"]["unmet"] == 0
    assert [h["leader"] for h in client.get("/api/lab/matchups").json()["matchups"]] == ["a"]


def test_the_matchups_read_covers_the_crowns_days_and_names_who_met(client):
    """The standings page shows these beside the crown, so they must be the ones that decided it."""
    _race("named-a", "named-b", 1, {"fcp": 500, "lcp": 800}, {"fcp": 600, "lcp": 960}, hours_ago=24 * 9)
    _race("named-a", "named-b", 3, {"fcp": 500, "lcp": 800}, {"fcp": 600, "lcp": 960})
    found = client.get("/api/lab/matchups").json()
    assert (found["days"], [h["pairs"] for h in found["matchups"]]) == (0, [4])  # every pair, however old
    with session_scope() as s:
        s.add(AppConfig(key=grade_rule.KEY, value={"measures": [], "days": 3}))
        s.commit()
    try:
        found = client.get("/api/lab/matchups").json()
    finally:
        with session_scope() as s:
            s.query(AppConfig).filter_by(key=grade_rule.KEY).delete()
    assert (found["days"], [h["pairs"] for h in found["matchups"]]) == (3, [3])
    assert set(found["names"]) == {"named-a", "named-b"} and all(found["names"].values())
