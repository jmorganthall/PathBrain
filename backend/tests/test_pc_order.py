"""Old scores retired (`pc_order`): once the PC decides the crown, NAS scores only suggest who
the PC tests first. They never end a match, never drop a profile and never move the crown."""
from __future__ import annotations

from datetime import timedelta

import pytest

from pathbrain import challenger as challenger_mod
from pathbrain import duel as duel_mod
from pathbrain import lab, pc_order, verdict
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import HeadToHead, MetricMatch
from pathbrain.domain.verdict import Verdict
from pathbrain.models import Duel, DuelStatus, RingRoundMs, Run, RunStatus, VerdictRecord
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

from tests.test_duel import _no_settle, _score_by_profile, _wait_finish
from tests.test_lab import NOW, _race, _window

CROWN = "crown000000x"


@pytest.fixture(autouse=True)
def _own_data(monkeypatch):
    """These tests own the lab's windows, the duel ledger and the crown."""
    monkeypatch.setattr(duel_mod, "_reachable", lambda settings, baseline: True)
    with session_scope() as s:
        s.query(Run).filter(Run.status == RunStatus.COMPLETE).update({"status": RunStatus.FAILED})
        s.query(Duel).delete()
        s.query(RingRoundMs).delete()
        before = s.query(VerdictRecord.id).order_by(VerdictRecord.id.desc()).first()
        verdict.record(s, Verdict(fingerprint=CROWN, source="lab", policy="lab", detail="x"))
        # Other tests leave their own passes per turn behind, and the ones below count them.
        save_config(s, {"lab": {"decides_crown": True}, "duel": {"iterations_per_round": 5}})
        s.commit()
    yield
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": False}})
        q = s.query(VerdictRecord)
        (q.filter(VerdictRecord.id > before[0]) if before else q).delete()
        s.query(Duel).delete()
        s.query(RingRoundMs).delete()
        s.commit()


def _profile(fp: str, quantum: int, overall: float | None = None, **over) -> dict:
    return {"fingerprint": fp, "label": fp, "name": fp, "overall": overall, "iterations": 50,
            "settings": [{"label": "wan", "quantum": quantum}], **over}


def _line(field: list[dict], ratings=None, nominated=None):
    with session_scope() as s:
        return pc_order.line_up(s, lab.crown_matchups(s), CROWN, {p["fingerprint"]: p for p in field},
                                ratings or {}, nominated or {})


# ── The order ─────────────────────────────────────────────────────────────────────────


def _old_rounds(cha: str, metric: str, cha_ms: float, n: int = pc_order.MIN_OLD_ROUNDS):
    with session_scope() as s:
        for i in range(n):
            s.add(RingRoundMs(duel_id=1, round_index=i, methodology="v", incumbent=CROWN, challenger=cha,
                              metric=metric, challenger_ms=cha_ms, incumbent_ms=1000, challenger_run_id=1))
        s.commit()


def test_the_old_lists_take_turns_so_one_wrong_list_cannot_bury_a_profile():
    field = [_profile(CROWN, 1500, 99), _profile("overall-1", 1510, 90), _profile("overall-2", 1511, 89),
             _profile("overall-3", 1512, 88), _profile("fast-fcp", 1513, 10), _profile("fast-lcp", 1514, 11),
             _profile("rated", 1516, 12), _profile("odd", 9000)]
    _old_rounds("fast-fcp", "fcp", 700)
    _old_rounds("fast-lcp", "lcp", 700)
    line = _line(field, ratings={"rated": {"rating": 1700.0}})
    assert [c.fingerprint for c in line[:5]] == ["rated", "fast-fcp", "fast-lcp", "overall-1", "odd"]
    assert "old FCP" in line[1].why and "settings differ most" in line[4].why
    assert {c.fingerprint for c in line} == {p["fingerprint"] for p in field} - {CROWN}  # nobody is dropped


def test_a_prior_methodologys_overall_still_orders_a_profile_the_current_one_never_scored():
    field = [_profile(CROWN, 1500), _profile("a", 1501, None, prior_overall=40.0),
             _profile("b", 1502, None, prior_overall=80.0)]
    assert _line(field)[0].fingerprint == "b"


def test_sqm_off_and_nominated_profiles_go_first():
    field = [_profile(CROWN, 1500), _profile("top", 1501, 99), _profile("asked", 1502, 1),
             _profile(SQM_OFF_FINGERPRINT, 1503, 1)]
    line = _line(field, nominated={"asked": "Josh asked"})
    assert [c.fingerprint for c in line] == ["asked", SQM_OFF_FINGERPRINT, "top"]


def test_the_pcs_own_results_outrank_every_old_score():
    fast, same, slow = {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000}, {"fcp": 600, "lcp": 1200}
    _race("loser", CROWN, 10, slow, same, hours_ago=22)
    _race("started", CROWN, 2, fast, same, hours_ago=16)
    line = _line([_profile(CROWN, 1500), _profile("loser", 1501, 99), _profile("started", 1502, 1),
                  _profile("new", 1503, 50)])
    assert [(c.fingerprint, c.result) for c in line] == [("started", "open"), ("new", None), ("loser", "lost")]


def test_a_loss_is_remembered_after_its_page_loads_are_too_old_to_judge():
    with session_scope() as s:
        s.add(Duel(status="complete", matchups=[{
            "challenger": "loser", "incumbent": CROWN, "verdict": "incumbent",
            "pc": {"result": "lost", "pairs": 9, "detail": "slower"}}]))
        s.commit()
    line = _line([_profile(CROWN, 1500), _profile("loser", 1501, 99), _profile("new", 1502, 1)])
    assert [c.fingerprint for c in line] == ["new", "loser"]


# ── Where a match stands ──────────────────────────────────────────────────────────────


def _head(pairs: int, fcp_wins: int, lcp_wins: int, outcome="unclear") -> HeadToHead:
    """``b`` (the challenger) wins this many pairs on each paint."""
    return HeadToHead(a=CROWN, b="c", days=7, judged_on=["first_paint", "largest_paint"], pairs=pairs,
                      outcome=outcome, metrics=[
                          MetricMatch(metric=m, pairs=pairs, a_wins=pairs - w, b_wins=w, gap_pct=1.0)
                          for m, w in (("first_paint", fcp_wins), ("largest_paint", lcp_wins))])


@pytest.mark.parametrize("head, result", [
    (_head(5, 0, 0), "open"),  # too few pairs to say even that
    (_head(6, 1, 1), "behind"),
    (_head(6, 1, 3), "open"),  # behind on one paint only: it may be a trade worth knowing
    (_head(pc_order.CLOSE_PAIRS, 12, 12), "close"),
    (_head(10, 5, 5, "trade_off"), "close"),
])
def test_when_a_match_steps_aside(head, result):
    assert pc_order.standing(head, "c").result == result


# ── The ring ──────────────────────────────────────────────────────────────────────────


#: The profiles the running `_ring` has applied, in order.
_applied: list[str] = []


def _ring(monkeypatch, pc: dict[str, dict], nas: dict[str, float]):
    """Run a duel where each finished leg also stores a PC round (``pc``: per-profile paints)
    and the NAS scores ``nas``. Returns (the duel, the profiles applied in order)."""
    import pathbrain.api.routes_settings as rs

    field = {"best_fingerprint": CROWN, "profiles": [
        _profile(fp, 1500 + 100 * i, score) for i, (fp, score) in enumerate(nas.items())]}
    monkeypatch.setattr(rs, "compute_profiles", lambda session, **_: field)
    monkeypatch.setattr(rs, "_compute_heirs", lambda result, session, live=None: {"items": []})
    applied = _applied
    applied.clear()
    monkeypatch.setattr(challenger_mod, "_apply_profile", lambda p, s, fp: applied.append(fp))
    _no_settle()
    _score_by_profile(monkeypatch, applied, nas)
    scored = duel_mod.run_chunk

    def leg(*args, **kw):
        fp = applied[-1]
        if fp in pc:
            _window(fp, NOW - timedelta(hours=20) + timedelta(minutes=5 * len(applied)), **pc[fp])
        if len(applied) > 80:
            duel_mod.cancel()
        return scored(*args, **kw)

    monkeypatch.setattr(duel_mod, "run_chunk", leg)
    return _wait_finish(duel_mod.start(duration_minutes=10), timeout=60), applied


FAST, MID, SLOW = {"fcp": 400, "lcp": 800}, {"fcp": 500, "lcp": 1000}, {"fcp": 600, "lcp": 1200}


def test_the_pc_ends_the_match_even_when_the_nas_says_the_opposite(monkeypatch):
    d, _ = _ring(monkeypatch, {CROWN: MID, "pcfast00000x": FAST}, {CROWN: 90.0, "pcfast00000x": 50.0})
    first = d.matchups[0]
    assert (first["challenger"], first["verdict"], first["pc"]["result"]) == ("pcfast00000x", "challenger", "won")
    assert "the PC says it wins" in first["reason"]
    with session_scope() as s:
        assert verdict.current(s, None).fingerprint == "pcfast00000x"


def test_a_profile_the_nas_loved_is_set_aside_as_soon_as_the_pc_sees_it_trailing(monkeypatch):
    d, _ = _ring(monkeypatch, {CROWN: MID, "nasfast0000x": SLOW}, {CROWN: 50.0, "nasfast0000x": 90.0})
    first = d.matchups[0]
    assert first["pc"]["result"] in ("behind", "lost") and first["pc"]["pairs"] == pc_order.BEHIND_PAIRS
    with session_scope() as s:
        assert verdict.current(s, None).fingerprint == CROWN


def test_with_no_pc_results_the_match_waits_and_nothing_is_decided(monkeypatch):
    d, _ = _ring(monkeypatch, {}, {CROWN: 50.0, "nasfast0000x": 90.0})
    assert not d.matchups
    assert [m["challenger"] for m in d.open_matches] == ["nasfast0000x"]
    with session_scope() as s:
        v = verdict.current(s, None)
        assert (v.fingerprint, v.source) == (CROWN, "lab_hold")


def test_matches_left_open_against_an_old_defender_do_not_go_before_sqm_off(monkeypatch):
    """Two matches the NAS left open against last week's defender would fill both seats, and wait
    there for PC pairs, while SQM off sat out the night."""
    old, off = "olddefender0", SQM_OFF_FINGERPRINT
    left = ["leftopen000a", "leftopen000b"]
    with session_scope() as s:
        s.add(Duel(status=DuelStatus.CANCELLED, open_matches=[
            {"challenger": fp, "incumbent": old, "why": "x", "deltas": [1.0] * 9, "raw_deltas": [1.0] * 9,
             "sessions": [1]} for fp in left]))
    monkeypatch.setattr(duel_mod, "_apply_unshaped", lambda provider: _applied.append(off))
    d, applied = _ring(monkeypatch, {CROWN: MID, off: SLOW},
                       {CROWN: 60.0, old: 80.0, **dict.fromkeys(left, 70.0), off: 40.0})
    assert applied[0] == CROWN and off in applied[1:3], "SQM off runs in the first round"
    assert old not in applied[:10]
    closed = {m["challenger"]: m for m in d.matchups if m["incumbent"] == old}
    assert set(closed) == set(left) and all(m["pairs"] == 9 for m in closed.values())
    raced = next(m for m in d.matchups if m["challenger"] == off)
    assert raced["incumbent"] == CROWN and raced["pc"]["pairs"] >= pc_order.BEHIND_PAIRS


def test_with_the_pc_not_deciding_the_old_rule_ends_the_match(monkeypatch):
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": False}})
    d, _ = _ring(monkeypatch, {}, {CROWN: 50.0, "nasfast0000x": 90.0})
    assert d.matchups[0]["verdict"] == "challenger" and "pc" not in d.matchups[0]


def test_the_line_up_shows_the_pc_order_and_why(client, monkeypatch):
    import pathbrain.api.routes_settings as rs

    field = {"best_fingerprint": CROWN, "profiles": [_profile(CROWN, 1500, 60), _profile("old-best", 1501, 90)]}
    monkeypatch.setattr(rs, "compute_profiles", lambda session, **_: field)
    monkeypatch.setattr(rs, "_compute_heirs", lambda result, session, live=None: {"items": []})
    card = client.get("/api/duel/card").json()
    assert card["contenders"] == "pc" and card["incumbent"]["fingerprint"] == CROWN
    assert card["queue"][0]["fingerprint"] == "old-best"
    assert card["queue"][0]["ring_why"] == "#1 on the old Overall"
    assert card["queue"][0]["tier_name"] == "not tested on the PC yet"


# ── How long the NAS holds each turn ──────────────────────────────────────────────────


@pytest.mark.parametrize("decides, enabled, idle, passes", [
    (True, True, "idle", 1),
    (True, True, "active", 5),  # someone is using the PC
    (True, True, None, 5),  # no PC has checked in
    (True, False, "idle", 5),  # PC testing is off, so the PC gets no turn
    (False, True, "idle", 5),  # the NAS still decides
])
def test_the_nas_steps_back_only_while_a_pc_can_measure(monkeypatch, decides, enabled, idle, passes):
    from pathbrain import desktop

    desktop.reset()
    if idle:
        desktop.check_in(device="pc", idle=idle, measuring=None, version="1", clock=None)
    asked = []
    try:
        with session_scope() as s:
            save_config(s, {"lab": {"decides_crown": decides, "enabled": enabled}})
        monkeypatch.setattr(duel_mod, "leg_overrides", lambda n, _only: asked.append(n) or {})
        d, applied = _ring(monkeypatch, {CROWN: MID, "pcfast00000x": FAST}, {CROWN: 50.0, "pcfast00000x": 60.0})
    finally:
        desktop.reset()
        with session_scope() as s:
            save_config(s, {"lab": {"enabled": False}})
    assert d.iterations_run == passes * len(applied)
    assert asked[-1] == passes  # the browser's own cap moves with it


def test_the_nas_passes_can_be_changed(client):
    try:
        assert client.get("/api/duel/config").json()["nas_iterations_with_pc"] == 1
        assert client.put("/api/duel/config", json={"nas_iterations_with_pc": 3}).status_code == 200
        assert client.get("/api/duel/config").json()["nas_iterations_with_pc"] == 3
        assert client.put("/api/duel/config", json={"nas_iterations_with_pc": 0}).status_code == 422
    finally:
        with session_scope() as s:
            save_config(s, {"duel": {"nas_iterations_with_pc": 1}})
