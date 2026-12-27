"""The desktop lab (`lab`): the extension asks for a window, posts a round against the run
whose profile was live, and only loads from completed runs, inside the run's window, count."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from pathbrain import desktop, lab, lab_pairs
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabBatch, LabTurn
from pathbrain.models import LabSample, Run, RunStatus

TOKEN = "lab-test-token-3c1d"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
EXT = "chrome-extension://ocfdagedpmcnfecmanjblkkjejeoakkf"
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _no_running_runs():
    """Runs left RUNNING by earlier tests would hold the window; this file owns its runs."""
    with session_scope() as s:
        s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
        s.commit()
    desktop.reset()
    yield
    desktop.reset()


def _turn(run_id):
    """It is the desktop's turn in this run."""
    desktop._turn = LabTurn(run_id=run_id)


@pytest.fixture()
def token(monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))


def _lab_on(**over):
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True, **over}})


def _run(status=RunStatus.RUNNING, fp="fp-a", started=None, finished=None) -> int:
    with session_scope() as s:
        run = Run(label="lab", status=status, settings_fingerprint=fp,
                  started_at=started or NOW - timedelta(minutes=1), finished_at=finished)
        s.add(run)
        s.commit()
        return run.id


def _rec(host="www.wikipedia.org", fcp=200.0, lcp=400.0, at=None, hidden=False) -> dict:
    return {"v": 1, "host": host, "recorded_at": (at or NOW).isoformat(), "nav_type": "navigate",
            "ttfb_ms": 50.0, "fcp_ms": fcp, "lcp_ms": lcp, "cls": 0.0,
            "long_tasks": {"count": 0, "total_ms": 0, "blocking_ms": 0, "window_ms": 10000},
            "hidden_before_paint": hidden}


def test_the_window_is_closed_while_the_lab_is_off(client, token):
    _run()
    r = client.get("/api/lab/window", headers=AUTH)
    assert r.status_code == 200 and r.json()["open"] is False and r.json()["reason"] == "lab_off"


def test_the_window_needs_the_token(client, token):
    assert client.get("/api/lab/window").status_code == 401
    assert client.get("/api/lab/window", headers={"Authorization": "Bearer nope"}).status_code == 403


def test_a_running_run_opens_a_window_with_its_profile(client, token):
    _lab_on(sites=["wikipedia.org"], loads_per_site=3)
    rid = _run(fp="fp-live")
    waiting = client.get("/api/lab/window", headers=AUTH).json()
    assert waiting["open"] is False and waiting["reason"] == "nas_measuring"
    assert waiting["sites"] == ["wikipedia.org"]  # known before its turn, for its own test
    assert client.get("/api/lab/status").json()["sites"] == ["wikipedia.org"]
    _turn(rid)
    body = client.get("/api/lab/window", headers=AUTH).json()
    assert body["open"] is True and body["window_id"] == rid and body["fingerprint"] == "fp-live"
    assert body["sites"] == ["wikipedia.org"] and body["loads_per_site"] == 3


def test_a_stale_or_unread_run_opens_nothing():
    cfg = {"lab": {"enabled": True, "max_window_minutes": 30}}
    stale = _run(started=NOW - timedelta(hours=2))
    _turn(stale)
    with session_scope() as s:
        assert lab.current_window(s, cfg, now=NOW).reason == "run_too_old"
        s.get(Run, stale).status = RunStatus.FAILED
        s.commit()
    _turn(_run(fp=None))
    with session_scope() as s:
        assert lab.current_window(s, cfg, now=NOW).reason == "profile_unknown"


def test_a_round_is_stored_unchanged_and_needs_a_real_run(client, token):
    rid = _run()
    r = client.post("/api/lab/samples", headers={**AUTH, "Origin": EXT},
                    json={"window_id": rid, "device": "JM-HPDT", "records": [_rec(), _rec(fcp=None)]})
    assert r.status_code == 200 and r.json()["stored"] == 2
    assert r.headers["access-control-allow-origin"] == EXT
    with session_scope() as s:
        rows = s.query(LabSample).filter_by(run_id=rid).order_by(LabSample.seq).all()
        assert [x.seq for x in rows] == [0, 1]
        assert rows[1].record.fcp_ms is None  # unmeasurable stays absent, never 0
    assert client.post("/api/lab/samples", headers=AUTH,
                       json={"window_id": 999999, "records": [_rec()]}).status_code == 422
    # A URL in place of a hostname is refused by the record shape.
    bad = client.post("/api/lab/samples", headers=AUTH,
                      json={"window_id": rid, "records": [_rec(host="https://x.com/a?b")]})
    assert bad.status_code == 422


def test_only_completed_runs_inside_their_window_count():
    start, end = NOW - timedelta(minutes=10), NOW - timedelta(minutes=5)
    good = _run(RunStatus.COMPLETE, "fp-a", start, end)
    failed = _run(RunStatus.FAILED, "fp-a", start, end)
    other = _run(RunStatus.COMPLETE, "fp-b", start, end)
    inside = start + timedelta(minutes=2)
    with session_scope() as s:
        lab.store_batch(s, LabBatch(window_id=good, records=[
            _rec(fcp=100, lcp=300, at=inside), _rec(fcp=300, lcp=500, at=inside),
            _rec(fcp=9999, at=end + timedelta(minutes=1)),        # after the run: dropped
            _rec(fcp=9999, at=inside, hidden=True)]))             # painted hidden: dropped
        lab.store_batch(s, LabBatch(window_id=failed, records=[_rec(fcp=9999, at=inside)]))
        lab.store_batch(s, LabBatch(window_id=other, records=[_rec(fcp=150, lcp=350, at=inside)]))
        rows = {r.fingerprint: r for r in lab.summary(s, days=1).rows}
    assert rows["fp-a"].loads == 2 and rows["fp-a"].fcp_ms_median == 200.0
    assert rows["fp-a"].lcp_ms_median == 400.0 and rows["fp-a"].condition is None
    assert rows["fp-b"].fcp_ms_median == 150.0


def test_the_summary_is_readable(client):
    r = client.get("/api/lab/summary?days=3")
    assert r.status_code == 200 and r.json()["days"] == 3


def _window(fp, start, lcp=400, fcp=200, cls=0.0, probe=None, sites=None) -> int:
    """A completed run of profile ``fp``. ``sites`` maps a host to (fcp, lcp, cls); without it,
    one wikipedia load. ``probe`` makes it a run under the household load."""
    from pathbrain.domain.background_load import LoadReport

    rid = _run(RunStatus.COMPLETE, fp, start, start + timedelta(minutes=4))
    with session_scope() as s:
        if probe is not None:
            s.get(Run, rid).background_load = LoadReport(enabled=True, recipe_id="r1", delivered=True,
                                                         probe_ms=[(1.0, probe), (2.0, probe)])
            s.commit()
        loads = sites or {"www.wikipedia.org": (fcp, lcp, cls)}
        lab.store_batch(s, LabBatch(window_id=rid, records=[
            {**_rec(host=host, fcp=f, lcp=lc, at=start + timedelta(minutes=1)), "cls": shift}
            for host, (f, lc, shift) in loads.items()]))
        ran = s.scalars(select(Run.id).where(Run.status == RunStatus.COMPLETE, Run.started_at <= start)
                        .order_by(Run.started_at, Run.id)).all()
        lab_pairs.record_race(s, ran)  # as if one race ran them all
        s.commit()
    return rid


def _race(a, b, n, a_kw, b_kw, hours_ago=20):
    """n back-to-back pairs, 10 minutes apart, each a little different, as real loads are."""
    t0 = NOW - timedelta(hours=hours_ago)
    for i in range(n):
        for fp, kw, minute in ((a, a_kw, 0), (b, b_kw, 5)):
            moved = {k: v + i if k in ("fcp", "lcp") else v * (1 + i / 100) if k == "cls" and fp == a else v
                     for k, v in kw.items()}
            _window(fp, t0 + timedelta(minutes=10 * i + minute), **moved)


def _h2h(a, b, **kw):
    with session_scope() as s:
        return lab.head_to_head(s, a, b, days=2, **kw)


def _by(h):
    return {m.metric: m for m in h.metrics}


def test_what_the_extension_really_sends_is_accepted(client, token):
    """The recorder names a page's blocking time ``blocking_ms``. PathBrain knew it only as
    ``tbt_ms`` and refused every upload; the real extension code writes this record."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    record_js = Path(__file__).resolve().parents[2] / "extension" / "lib" / "record.js"
    made = subprocess.run(["node", "-e", (
        f"const R=require({json.dumps(str(record_js))});"
        "console.log(JSON.stringify(R.buildRecord({url:'https://www.reddit.com/',"
        "navigation:{type:'navigate',responseStart:40},fcp:200,lcp:400,shifts:[],"
        "longTasks:[{startTime:10,duration:120}],hiddenBeforePaint:false},['reddit.com'])))")],
        capture_output=True, text=True, check=True)
    rid = _run()
    r = client.post("/api/lab/samples", headers=AUTH,
                    json={"window_id": rid, "records": [json.loads(made.stdout)]})
    assert r.status_code == 200, r.text
    with session_scope() as s:
        assert s.query(LabSample).filter_by(run_id=rid).one().record.long_tasks.blocking_ms == 70


def test_each_metric_is_judged_on_its_own_and_a_split_is_a_trade_off():
    # Faster first paint against steadier layout: each clearly better on something.
    _race("tr-a", "tr-b", 10, {"fcp": 500, "lcp": 800, "cls": 0.2}, {"fcp": 600, "lcp": 800, "cls": 0.1})
    h = _h2h("tr-a", "tr-b")
    m = _by(h)
    assert (m["first_paint"].call, m["largest_paint"].call, m["layout_shift"].call) == ("a", "unclear", "b")
    assert h.outcome == "trade_off" and h.winner is None
    said = lab.describe(h, "tr-a")
    assert "first paint 18% better (10 of 10)" in said and "layout shift 71% worse" in said


def test_a_paint_split_goes_to_the_side_clearly_nearer_both_bests():
    # b gives up 2% on largest paint and gains 30% on first paint.
    _race("int-a", "int-b", 10, {"fcp": 390, "lcp": 510}, {"fcp": 300, "lcp": 520})
    h = _h2h("int-a", "int-b")
    m = _by(h)
    assert (m["first_paint"].call, m["largest_paint"].call) == ("b", "a")
    assert h.outcome == "won" and h.winner == "b" and h.paint_distance_pct < 0


def test_a_site_is_only_compared_with_itself():
    """a loads both sites faster, but skipped the slow one half the time. Pooled medians call
    b faster; site by site a wins every pair."""
    _lab_on(sites=["wikipedia.org", "youtube.com"])
    t0 = NOW - timedelta(hours=20)
    for i in range(10):
        both = {"www.wikipedia.org": (100 + i, 200 + i, 0), "www.youtube.com": (900 + i, 1900 + i, 0)}
        slower = {"en.wikipedia.org": (120 + i, 240 + i, 0), "www.youtube.com": (990 + i, 2090 + i, 0)}
        _window("site-a", t0 + timedelta(minutes=10 * i),
                sites=both if i % 2 else {"www.youtube.com": both["www.youtube.com"]})
        _window("site-b", t0 + timedelta(minutes=10 * i + 5), sites=slower)
    h = _h2h("site-a", "site-b")
    lcp = _by(h)["largest_paint"]
    assert h.winner == "a" and (lcp.a_wins, lcp.b_wins) == (10, 0)
    assert set(lcp.sites) == {"wikipedia.org", "youtube.com"} and all(g > 0 for g in lcp.sites.values())
    assert h.results[0].sites == ["youtube.com"]  # only the site both sides loaded


def test_loaded_and_ordinary_windows_never_mix():
    _race("cond-a", "cond-b", 10, {"fcp": 200, "lcp": 400}, {"fcp": 260, "lcp": 520})
    _race("cond-a", "cond-b", 10, {"fcp": 900, "lcp": 1900, "probe": 90},
          {"fcp": 700, "lcp": 1500, "probe": 40}, hours_ago=10)
    # An ordinary window next to a loaded one is not a pair.
    _window("cond-a", NOW - timedelta(hours=3), lcp=1)
    _window("cond-b", NOW - timedelta(hours=3) + timedelta(minutes=5), lcp=2, probe=40)
    ordinary, loaded = _h2h("cond-a", "cond-b"), _h2h("cond-a", "cond-b", condition="load:r1")
    assert (ordinary.winner, ordinary.pairs) == ("a", 10)
    assert (loaded.winner, loaded.pairs) == ("b", 10)
    assert _by(loaded)["latency_under_load"].b_wins == 10
    assert _by(ordinary)["latency_under_load"].pairs == 0


def test_the_smoothness_measure_is_swapped_by_one_setting(client):
    _race("sm-a", "sm-b", 10, {"cls": 0.3}, {"cls": 0.1})
    assert _h2h("sm-a", "sm-b").judged_on == ["first_paint", "largest_paint", "layout_shift"]
    assert _h2h("sm-a", "sm-b").winner == "b"
    assert _h2h("sm-a", "sm-b", smoothness="none").winner is None
    with session_scope() as s:
        save_config(s, {"lab": {"smoothness_metric": "blocking_time"}})
    try:
        h = _h2h("sm-a", "sm-b")  # the same pairs, re-judged
        assert h.judged_on[-1] == "blocking_time" and h.winner is None
    finally:
        with session_scope() as s:
            save_config(s, {"lab": {"smoothness_metric": "layout_shift"}})
    assert client.get("/api/lab/head-to-head?a=x&b=y&smoothness=vibes").status_code == 422


def test_the_lab_reads_answer(client):
    r = client.get("/api/lab/head-to-head?a=x&b=y&days=2")
    assert r.status_code == 200 and r.json()["pairs"] == 0 and r.json()["outcome"] == "too_few_pairs"
    assert client.get("/api/lab/matchups?condition=load:r1").json()["condition"] == "load:r1"


def test_an_undecided_match_says_the_fewest_pairs_that_could_settle_it():
    _race("few-a", "few-b", 2, {"fcp": 200, "lcp": 400}, {"fcp": 260, "lcp": 520})
    h = _h2h("few-a", "few-b")
    assert h.outcome == "too_few_pairs" and (_by(h)["first_paint"].a_wins, h.pairs) == (2, 2)
    # A clean sweep settles it at that number and not one pair sooner.
    n = h.enough_pairs
    assert n > h.pairs
    _race("short-a", "short-b", n - 1, {"fcp": 200, "lcp": 400}, {"fcp": 260, "lcp": 520})
    _race("full-a", "full-b", n, {"fcp": 200, "lcp": 400}, {"fcp": 260, "lcp": 520})
    assert _h2h("short-a", "short-b").outcome == "too_few_pairs"
    assert _h2h("full-a", "full-b").winner == "a"


def test_the_running_score_follows_the_rule_not_the_test():
    """The same stored pairs, scored on another rule: other wins, another number to go."""
    _race("rule-a", "rule-b", 3, {"fcp": 200, "lcp": 520}, {"fcp": 260, "lcp": 400})
    with session_scope() as s:
        def under(grade):
            return next(h for h in lab.matchups(s, days=2, grade=grade).matchups if h.a == "rule-a")
        standard, fcp, lcp = under([]), under(["first_paint"]), under(["largest_paint"])
    assert [(_by(h)[h.judged_on[0]].a_wins, _by(h)[h.judged_on[0]].b_wins) for h in (fcp, lcp)] == [(3, 0), (0, 3)]
    assert fcp.pairs == lcp.pairs == standard.pairs == 3
    assert fcp.enough_pairs == lab._enough_pairs(1) < standard.enough_pairs
