"""The lab deciding the crown (`verdict._lab`): off by default; when on, a profile takes the
crown only by beating another back to back. Until one has, nobody holds it: not the ring's pick, and
not a crown from before."""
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
        s.query(Run).filter(Run.status == RunStatus.COMPLETE).update({"status": RunStatus.FAILED})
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
def test_with_too_little_lab_data_nobody_wins_whoever_sat_there_before(policy):
    _sitting("sitting-crown", policy)
    _race("better", "sitting-crown", 3, {"fcp": 200, "lcp": 400}, {"fcp": 300, "lcp": 600})
    v = _verdict()
    assert (v.fingerprint, v.source, v.policy) == (None, "lab_hold", "lab")
    assert v.detail.startswith("no winner yet")


def test_a_profile_that_wins_its_paired_matches_wins_the_crown():
    """The case the old rule got wrong: ``winner`` beats the crown in every pair, but was also
    measured alone on a slow evening, so its 7-day median is the worse one."""
    _sitting("sitting-crown")
    _race("winner", "sitting-crown", 10, {"fcp": 500, "lcp": 800}, {"fcp": 600, "lcp": 960})
    for i in range(12):
        _window("winner", NOW - timedelta(hours=16, minutes=-10 * i), fcp=1500, lcp=3000)
    v = _verdict()
    assert (v.fingerprint, v.source, v.policy) == ("winner", "lab", "lab")
    assert "largest paint 18% better (10 of 10)" in v.detail
    # Now that it holds the crown, the same evidence keeps it there.
    _sitting("winner")
    assert (_verdict().fingerprint, _verdict().source) == ("winner", "lab")


def test_a_tie_is_reported_as_a_tie_with_its_size():
    _sitting("sitting-crown")
    _race("sitting-crown", "beaten", 10, {"fcp": 500, "lcp": 800}, {"fcp": 600, "lcp": 960}, hours_ago=30)
    t0 = NOW - timedelta(hours=20)
    for i in range(12):  # 20% apart every time, but it goes both ways
        fast, slow = {"fcp": 500 + i, "lcp": 800 + i}, {"fcp": 610 + i, "lcp": 980 + i}
        a, b = (fast, slow) if i % 2 else (slow, fast)
        _window("rival", t0 + timedelta(minutes=10 * i), **a)
        _window("sitting-crown", t0 + timedelta(minutes=10 * i + 5), **b)
    v = _verdict()
    assert (v.fingerprint, v.source) == ("sitting-crown", "lab_tie")
    assert "not settled against" in v.detail and "6 of 12, not settled" in v.detail


def test_a_trade_off_moves_nothing_and_says_what_each_side_gives_up():
    _sitting("sitting-crown")
    _race("sitting-crown", "beaten", 10, {"fcp": 500, "lcp": 800}, {"fcp": 600, "lcp": 960}, hours_ago=30)
    _race("rival", "sitting-crown", 10, {"fcp": 500, "lcp": 800, "cls": 0.2}, {"fcp": 600, "lcp": 800, "cls": 0.1})
    v = _verdict()
    assert (v.fingerprint, v.source) == ("sitting-crown", "lab_tie")
    assert "trades off with" in v.detail
    assert "first paint 18% worse" in v.detail and "layout shift 71% better" in v.detail


def test_loaded_windows_never_move_the_crown():
    _sitting("sitting-crown")
    _race("rival", "sitting-crown", 10, {"fcp": 500, "lcp": 800, "probe": 20}, {"fcp": 600, "lcp": 960, "probe": 60})
    v = _verdict()
    assert (v.fingerprint, v.source) == (None, "lab_hold")


def test_the_crown_passes_along_a_chain_and_stays_put_in_a_circle():
    _sitting("c")
    fast, mid, slow = ({"fcp": f, "lcp": 2 * f} for f in (400, 500, 600))
    _race("b", "c", 10, mid, slow, hours_ago=22)
    _race("a", "b", 10, fast, mid, hours_ago=18)
    assert _verdict().fingerprint == "a"  # a beat b, who beat the crown
    _race("c", "a", 10, fast, mid, hours_ago=14)
    v = _verdict()
    assert (v.fingerprint, v.source) == ("c", "lab_tie") and "circle" in v.detail
    _sitting("never-met")  # with no winner before it, a circle names nobody
    v = _verdict()
    assert (v.fingerprint, v.source) == (None, "lab_hold") and "also lost one" in v.detail


def test_a_first_win_names_the_winner_but_only_to_a_lone_unbeaten_winner():
    _sitting("sitting-crown")
    _race("x", "y", 10, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000})
    assert _verdict().fingerprint == "x"
    _race("p", "q", 10, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000}, hours_ago=15)
    v = _verdict()  # x and p are both unbeaten and never met
    assert (v.fingerprint, v.source) == (None, "lab_hold") and "2 profiles won" in v.detail


def test_sqm_off_cannot_take_the_crown_unless_the_methodology_allows_it():
    from pathbrain.methodology import current_judgement
    from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

    _sitting("sitting-crown")
    _race(SQM_OFF_FINGERPRINT, "sitting-crown", 10, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000})
    with session_scope() as s:
        allowed = current_judgement(s).allow_unshaped_crown
    assert _verdict().fingerprint == (SQM_OFF_FINGERPRINT if allowed else None)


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


def test_with_no_winner_the_read_names_the_early_favorites_and_nobody_as_winner(client):
    _sitting("sitting-crown", "ring")
    _race("early", "sitting-crown", 2, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000})
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
    now = client.get("/api/verdict").json()["verdict"]
    assert now["fingerprint"] is None and now["looks_best"][0]["fingerprint"] == "early"
    assert now["looks_best"][0]["pairs"] == 2
    _race("early", "sitting-crown", 10, {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000}, hours_ago=14)
    now = client.get("/api/verdict").json()["verdict"]
    assert (now["fingerprint"], now["looks_best"]) == ("early", [])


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
