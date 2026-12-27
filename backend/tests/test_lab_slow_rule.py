"""The "typical_and_slow" rule: the slowest loads are judged beside the typical one, and a
profile clearly worse on any one site cannot win. Off until chosen (``lab.rule``)."""
from __future__ import annotations

from datetime import timedelta

from pathbrain import lab, lab_pairs
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabBatch, LabConfig
from pathbrain.models import Run

from tests.test_lab import NOW, _h2h, _rec, _run

SITES = ("wikipedia.org", "news.google.com", "reddit.com", "youtube.com", "slickdeals.net")


def _round(fp, start, loads: dict[str, list[float]]) -> int:
    """One completed run with these largest paints per site; first paint is half of each."""
    rid = _run(fp=fp, started=start)
    with session_scope() as s:
        run = s.get(Run, rid)
        run.status, run.finished_at = "complete", start + timedelta(minutes=4)
        s.commit()
        lab.store_batch(s, LabBatch(window_id=rid, records=[
            _rec(host=h, fcp=v / 2, lcp=v, at=start + timedelta(minutes=1)) for h, vs in loads.items() for v in vs]))
    return rid


def _race(a, b, make_a, make_b, n=12):
    t0 = NOW - timedelta(hours=20)
    for i in range(n):
        first = _round(a, t0 + timedelta(minutes=10 * i), make_a(i))
        second = _round(b, t0 + timedelta(minutes=10 * i + 5), make_b(i))
        with session_scope() as s:
            assert lab_pairs.record(s, first, second, "race")


def test_the_rule_is_off_until_chosen_and_a_round_loads_each_site_three_times():
    assert LabConfig().rule == "typical" and LabConfig().loads_per_site == 3
    assert _h2h("off-a", "off-b").rule == "typical"


def test_equal_typical_loads_with_worse_slow_ones_lose_only_under_the_new_rule():
    """Medians match, but one side's slowest load of every site is twice as slow."""
    _race("slow-a", "slow-b", lambda i: {s: [500, 501 + i % 2, 520 + i] for s in SITES},
          lambda i: {s: [500, 501 + (i + 1) % 2, 1040 + 3 * i] for s in SITES})
    assert _h2h("slow-a", "slow-b").winner is None
    h = _h2h("slow-a", "slow-b", rule="typical_and_slow")
    assert h.winner == "a" and "slowest largest paint" in lab.describe(h, "slow-a")


def test_a_clearly_worse_site_blocks_the_win():
    """b is 10% faster on four sites and twice as slow on the fifth. The median over sites
    never sees the fifth, so the typical rule crowns b."""
    _race("site-x", "site-y", lambda i: {s: [600 + i, 601 + i, 602 + i] for s in SITES},
          lambda i: {s: [k * (600 + i) for k in ((2.0, 2.01, 2.02) if s == "reddit.com" else (0.9, 0.91, 0.92))]
                     for s in SITES})
    assert _h2h("site-x", "site-y").winner == "b"
    h = _h2h("site-x", "site-y", rule="typical_and_slow")
    assert h.winner is None and h.outcome == "trade_off"
    assert {c.site for c in h.site_calls if c.better == "a"} == {"reddit.com"}
    assert "clearly worse on reddit.com" in lab.describe(h, "site-y")


def test_a_site_loaded_once_has_no_slow_side():
    _race("one-a", "one-b", lambda i: {"reddit.com": [500 + i]}, lambda i: {"reddit.com": [900 + i]})
    h = _h2h("one-a", "one-b", rule="typical_and_slow")
    assert {m.metric: m.pairs for m in h.metrics}["largest_paint_slowest"] == 0 and h.winner == "a"


def test_the_reads_take_the_rule(client):
    assert client.get("/api/lab/matchups?rule=typical_and_slow").status_code == 200
    assert client.get("/api/lab/head-to-head?a=x&b=y&rule=typical_and_slow").json()["rule"] == "typical_and_slow"
    assert client.get("/api/lab/matchups?rule=vibes").status_code == 422
