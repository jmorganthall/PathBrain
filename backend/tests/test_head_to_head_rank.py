"""Ranking by any measure (`head_to_head_rank`): the same stored pairs, read under whichever rule
is asked for. Nothing is measured again, nothing stored changes, and the crown never hears of it."""
from __future__ import annotations

from datetime import timedelta

import pytest

from pathbrain import head_to_head_rank as hr
from pathbrain import grade_rule, lab, pc_order, verdict
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.verdict import Verdict
from pathbrain.models import AppConfig, Duel, LabSample, Run, RunStatus, VerdictRecord

from tests.test_lab import NOW, _race, _window


@pytest.fixture(autouse=True)
def _own_the_data():
    """Other files' lab runs would be ranked too."""
    with session_scope() as s:
        s.query(Run).update({"status": RunStatus.FAILED})
        s.commit()


def _rank(*measures, **kw):
    with session_scope() as s:
        return hr.ranking(s, measures or hr.DEFAULT_RULE, days=5, **kw)


def _order(r):
    return [x.fingerprint for x in r.rows ]


def _row(r, fp):
    return next(x for x in r.rows if x.fingerprint == fp)


def test_another_rule_reorders_the_same_pairs_at_once():
    """``early`` paints first, ``full`` finishes first. Each rule names its own best."""
    _race("rk-early", "rk-full", 10, {"fcp": 200, "lcp": 1000}, {"fcp": 260, "lcp": 600})
    with session_scope() as s:
        before = [(x.id, x.record.model_dump()) for x in s.query(LabSample).order_by(LabSample.id)]
    assert _order(_rank("first_paint")) == ["rk-early", "rk-full"]
    assert _order(_rank("largest_paint")) == ["rk-full", "rk-early"]
    both = _rank("largest_paint", "first_paint")
    assert both.label == "FCP × LCP" and _order(both) == ["rk-full", "rk-early"]  # 156,000 against 200,000
    with session_scope() as s:
        assert [(x.id, x.record.model_dump()) for x in s.query(LabSample).order_by(LabSample.id)] == before


def test_a_product_is_the_product():
    _race("rk-a", "rk-b", 8, {"fcp": 200, "lcp": 1000}, {"fcp": 400, "lcp": 600})
    row = _row(_rank("first_paint", "largest_paint"), "rk-b")
    # 240,000 against 200,000: 1.2 times the product, so its root per measure. (Loads drift by a few ms.)
    # Eight pairs of each, and 16 more that put each in the middle: half the gap counts so far.
    assert row.behind_pct == pytest.approx(100 * (1.2 ** 0.25 - 1), abs=0.3)
    gap = {b.measure: b.gap for b in row.behind}
    assert gap["first_paint"] > 80 and gap["largest_paint"] < -150
    assert (row.against_best, row.against_best_pairs, row.lost_to) == ("loses", 8, [_row(_rank(), "rk-a").name])


def test_profiles_that_never_met_are_placed_through_one_both_met():
    _race("rk-mid", "rk-slow", 8, {"fcp": 200, "lcp": 500}, {"fcp": 200, "lcp": 600}, hours_ago=60)
    _race("rk-mid", "rk-fast", 8, {"fcp": 200, "lcp": 500}, {"fcp": 200, "lcp": 400}, hours_ago=30)
    r = _rank("largest_paint")
    assert _order(r) == ["rk-fast", "rk-mid", "rk-slow"]
    assert _row(r, "rk-slow").against_best is None  # placed, but never said to have lost to it


def test_the_more_pairs_the_more_its_own_results_decide():
    seen = []
    for n in (2, 40):
        _race("rk-a", "rk-b", n, {"fcp": 500, "lcp": 1000}, {"fcp": 550, "lcp": 1100}, hours_ago=60)
        with session_scope() as s:
            _met, (first, second) = hr.scale(s)
        assert first.fingerprint == "rk-a"
        seen.append(second.behind_pct - first.behind_pct)
    assert seen[0] < 0.25 * 9.5 and seen[1] > 0.75 * 9.5  # 10% is 9.5 on the log scale


def test_the_places_solve_the_pairs_exactly():
    """The quick solver against the equations it solves: every profile's pull, and every pair's gap."""
    from random import Random

    from pathbrain.domain.head_to_head_rank import MetPair

    r = Random(1)
    fps = [f"p{i:03}" for i in range(120)]
    pairs = [(*r.sample(fps, 2), r.choice((0.5, 1.0)), MetPair(runs=(0, 0), slower={"x": r.uniform(-5, 5)}, apart={}))
             for _ in range(400)]
    at = hr._System(pairs).places(lambda p: p.gap)
    for fp in at:
        left = hr.PULL * at[fp]
        for a, b, w, p in pairs:
            if fp in (a, b):
                left += w * (at[b] - at[a] - p.gap) * (1 if fp == b else -1)
        assert left == pytest.approx(0, abs=1e-6)


def test_one_stalled_page_cannot_carry_a_profile_to_the_front():
    """``rk-good`` beats the anchor by a little every time. ``rk-lucky`` is no faster than it, but once the
    anchor's page stalled for seconds. That pair still counts, for a usual gap or a few."""
    from pathbrain.domain.head_to_head_rank import MetPair

    def pair(gap):
        return MetPair(runs=(0, 0), slower={"x": gap}, apart={"x": 10 * gap})

    pairs = [("rk-anchor", "rk-good", 1.0, pair(-2.0)) for _ in range(20)]
    pairs += [("rk-anchor", "rk-lucky", 1.0, pair(gap)) for gap in (1.0, -1.0) * 10]
    calm = hr._System(pairs).places(lambda p: p.gap)
    stalled = hr._System([*pairs, ("rk-anchor", "rk-lucky", 1.0, pair(-85.0))])
    for places in (stalled.places(lambda p: p.gap), stalled.places(lambda p: p.apart["x"])):
        assert min(places, key=places.__getitem__) == "rk-good"
    assert stalled.places(lambda p: p.gap)["rk-lucky"] < calm["rk-lucky"]


def test_every_pair_alone_says_where_it_would_put_the_profile():
    _race("rk-a", "rk-b", 6, {"fcp": 500, "lcp": 1000}, {"fcp": 550, "lcp": 1100})
    with session_scope() as s:
        placed = hr.scale(s)[1]
        a, b = hr.each_pair(s)
        assert hr.each_pair(s, first=1) == [a]
    assert [x.profile for x in (a, b)] == placed and (a.place, b.place) == (1, 2)
    assert len(b.pairs) == 6 and all(p.against == "rk-a" and not p.light for p in b.pairs)
    for p in b.pairs:
        assert p.behind_pct == pytest.approx(a.profile.behind_pct + 9.53, abs=0.3)
        assert p.at["largest_paint"] == pytest.approx(1.1 * a.profile.at["largest_paint"], rel=0.01)
    assert 0 < b.unsure_pct < 2


def test_the_day_a_profile_ran_on_does_not_rank_it():
    """``rk-good`` met the anchor on a slow evening, so its own median is the worst of all."""
    _race("rk-anchor", "rk-good", 8, {"fcp": 900, "lcp": 2000}, {"fcp": 800, "lcp": 1700}, hours_ago=60)
    _race("rk-anchor", "rk-bad", 8, {"fcp": 200, "lcp": 500}, {"fcp": 230, "lcp": 600}, hours_ago=30)
    assert _order(_rank()) == ["rk-good", "rk-anchor", "rk-bad"]


def test_two_pairs_rank_a_profile_and_so_does_one_with_no_link_to_the_others():
    _race("rk-a", "rk-b", 8, {"fcp": 200, "lcp": 500}, {"fcp": 210, "lcp": 520}, hours_ago=80)
    _race("rk-a", "rk-new", 2, {"fcp": 200, "lcp": 500}, {"fcp": 100, "lcp": 200}, hours_ago=50)
    _race("rk-x", "rk-y", 7, {"fcp": 200, "lcp": 500}, {"fcp": 210, "lcp": 520}, hours_ago=30)
    r = _rank()
    assert set(_order(r)) == {"rk-new", "rk-x", "rk-b", "rk-y", "rk-a"}
    assert _order(r)[0] == "rk-new" and _row(r, "rk-x").pairs == 7


def test_a_close_match_still_has_a_leader():
    t0 = NOW - timedelta(hours=20)
    for i in range(8):
        _window("rk-a", t0 + timedelta(minutes=10 * i), lcp=500)
        _window("rk-b", t0 + timedelta(minutes=10 * i + 5), lcp=520 if i % 2 else 490)
    r = _rank("largest_paint")
    first, second = r.rows
    assert second.against_best == "loses" and second.lost_to == [first.name]


def test_busy_line_pairs_are_never_mixed_in():
    t0 = NOW - timedelta(hours=20)
    for i in range(8):
        for fp, lcp, probe, minute in (("rk-a", 400, None, 0), ("rk-b", 500, None, 3)):
            _window(fp, t0 + timedelta(minutes=20 * i + minute), lcp=lcp + i, probe=probe)
        for fp, lcp, probe, minute in (("rk-a", 900, 20.0, 10), ("rk-b", 500, 20.0, 13)):
            _window(fp, t0 + timedelta(minutes=20 * i + minute), lcp=lcp + i, probe=probe)
    assert _order(_rank("largest_paint")) == ["rk-a", "rk-b"]
    assert _order(_rank("largest_paint", condition="load:r1")) == ["rk-b", "rk-a"]


def test_looking_at_a_rule_never_moves_the_crown(client):
    _race("rk-a", "rk-b", 8, {"fcp": 200, "lcp": 1000}, {"fcp": 400, "lcp": 600})
    with session_scope() as s:
        crown, rows = verdict.crown_fingerprint(s), s.query(VerdictRecord).count()
    for rule in ("measure=first_paint", "measure=largest_paint", ""):
        assert client.get(f"/api/lab/ranking?{rule}").status_code == 200
    with session_scope() as s:
        assert (verdict.crown_fingerprint(s), s.query(VerdictRecord).count()) == (crown, rows)


def test_the_api_offers_every_measure_and_refuses_a_product_with_zeros(client):
    r = client.get("/api/lab/ranking").json()
    assert r["measures"] == ["first_paint", "largest_paint"] and r["rows"] == []
    assert {o["measure"] for o in r["options"]} == {*lab._FROM_RECORD, *lab.SLOW_PAINTS}
    assert client.get("/api/lab/ranking?measure=layout_shift").status_code == 200
    refused = client.get("/api/lab/ranking?measure=first_paint&measure=layout_shift")
    assert refused.status_code == 422 and "Layout shift can be 0" in refused.json()["detail"]
    assert client.get("/api/lab/ranking?measure=nonsense").status_code == 422


# ── A rule decides the crown only when a person presses for it ────────────────────────


@pytest.fixture()
def crowned():
    """``rk-early`` holds the crown and the PC decides. ``rk-full`` wins on LCP, loses on FCP."""
    with session_scope() as s:
        last = s.query(VerdictRecord.id).order_by(VerdictRecord.id.desc()).first()
        save_config(s, {"lab": {"decides_crown": True}})
        verdict.record(s, Verdict(fingerprint="rk-early", source="lab", policy="lab", detail="x"))
        s.commit()
    _race("rk-early", "rk-full", 10, {"fcp": 200, "lcp": 1000}, {"fcp": 300, "lcp": 900})
    yield
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": False}})
        s.query(AppConfig).filter(AppConfig.key == grade_rule.KEY).delete()
        s.query(VerdictRecord).filter(VerdictRecord.id > (last[0] if last else 0)).delete()
        s.commit()


def _crown():
    with session_scope() as s:
        return verdict.current(s, None).fingerprint


def test_choosing_a_rule_is_the_yes_to_its_winner(client, crowned):
    shown = client.get("/api/lab/grade-rule?measure=largest_paint").json()
    assert (shown["winner"]["fingerprint"], shown["now"]["fingerprint"]) == ("rk-full", "rk-early")
    assert shown["refused"] is None and not shown["in_use"] and _crown() == "rk-early"  # only shown

    stale = client.post("/api/lab/grade-rule", json={"measures": ["largest_paint"], "winner": "rk-early"})
    assert stale.status_code == 409 and _crown() == "rk-early"

    used = client.post("/api/lab/grade-rule", json={"measures": ["largest_paint"], "winner": "rk-full"})
    assert used.status_code == 200 and used.json()["in_use"] and _crown() == "rk-full"
    assert client.get("/api/lab/ranking").json()["decides_by"] == ["largest_paint"]

    back = client.post("/api/lab/grade-rule", json={"measures": [], "winner": "rk-early"})
    assert back.status_code == 200 and _crown() == "rk-early"


def test_daytime_results_are_told_in_the_measures_of_the_rule(crowned):
    from pathbrain import allday

    with session_scope() as s:
        h = lab.matchups(s, grade=["first_paint", "largest_paint"]).matchups[0]
    assert allday._in_ms(h, "rk-full") == "largest paint 100 ms faster, first paint 100 ms slower"


def test_a_rule_with_no_winner_yet_cannot_be_chosen(client, crowned):
    """Its first winner would reach the firewall later without anyone having been asked."""
    with session_scope() as s:
        s.query(Run).filter(Run.settings_fingerprint == "rk-full").update({"status": RunStatus.FAILED})
        s.commit()
    r = client.post("/api/lab/grade-rule", json={"measures": ["largest_paint"], "winner": "rk-early"})
    assert r.status_code == 409 and "has no winner" in r.json()["detail"]
    with session_scope() as s:
        assert grade_rule.current(s) == ()


def test_what_another_rule_settled_is_not_remembered(crowned):
    with session_scope() as s:
        by_lcp = lab.matchups(s, grade=["largest_paint"]).matchups[0]
        now = pc_order.standing(by_lcp, "rk-full")
        assert (now.result, now.grade) == ("won", ["largest_paint"])
        assert "LCP 10% better" in now.detail and "FCP" not in now.detail  # says what was judged
        s.add(Duel(status="complete", matchups=[{"challenger": "rk-old", "pc": now.model_dump(mode="json")}]))
        s.flush()
        assert "rk-old" in pc_order._remembered(s, ["largest_paint"], 0)
        assert "rk-old" not in pc_order._remembered(s, ["largest_paint"], 7)  # nor by another look-back
        assert "rk-old" not in pc_order._remembered(s, [], 0)
        s.rollback()


def test_a_new_lab_measure_can_be_ranked_by_at_once(client, monkeypatch):
    monkeypatch.setitem(lab._FROM_RECORD, "longest_wait", lambda r: r.lcp_ms - r.fcp_ms)
    monkeypatch.setitem(lab.METRIC_WORDS, "longest_wait", "longest wait")
    _race("rk-a", "rk-b", 8, {"fcp": 200, "lcp": 1000}, {"fcp": 400, "lcp": 600})
    option = client.get("/api/lab/ranking").json()["options"][-1]
    assert (option["label"], option["combines"]) == ("Longest wait", False)  # not known to be never 0
    assert client.get("/api/lab/ranking?measure=longest_wait&days=5").json()["rows"][0]["fingerprint"] == "rk-b"
