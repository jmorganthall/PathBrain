"""The desktop lab (`lab`): the extension asks for a window, posts a round against the run
whose profile was live, and only loads from completed runs, inside the run's window, count."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import lab
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabBatch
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
            "long_tasks": {"count": 0, "total_ms": 0, "tbt_ms": 0, "window_ms": 10000},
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
    body = client.get("/api/lab/window", headers=AUTH).json()
    assert body["open"] is True and body["window_id"] == rid and body["fingerprint"] == "fp-live"
    assert body["sites"] == ["wikipedia.org"] and body["loads_per_site"] == 3


def test_a_stale_or_unread_run_opens_nothing():
    cfg = {"lab": {"enabled": True, "max_window_minutes": 30}}
    stale = _run(started=NOW - timedelta(hours=2))
    with session_scope() as s:
        assert lab.current_window(s, cfg, now=NOW).reason == "run_too_old"
        s.get(Run, stale).status = RunStatus.FAILED
        s.commit()
    _run(fp=None)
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


def _window(fp, start, lcp, fcp, probe=None) -> int:
    """A completed run of profile ``fp`` with one counted load and, optionally, a probe."""
    from pathbrain.domain.background_load import LoadReport

    rid = _run(RunStatus.COMPLETE, fp, start, start + timedelta(minutes=4))
    with session_scope() as s:
        if probe is not None:
            s.get(Run, rid).background_load = LoadReport(enabled=True, recipe_id="r1", delivered=True,
                                                         probe_ms=[(1.0, probe), (2.0, probe)])
            s.commit()
        lab.store_batch(s, LabBatch(window_id=rid, records=[
            _rec(fcp=fcp, lcp=lcp, at=start + timedelta(minutes=1))]))
    return rid


def test_head_to_head_counts_each_metric_under_a_metric_order_rule():
    t0 = NOW - timedelta(hours=3)
    a, b = "h2h-a", "h2h-b"
    # Pair 1: a wins largest paint, b wins first paint and latency -> a wins the pair.
    _window(a, t0, lcp=500, fcp=300, probe=40)
    _window(b, t0 + timedelta(minutes=5), lcp=600, fcp=250, probe=20)
    # Pair 2: largest paint ties -> first paint decides, for b.
    _window(b, t0 + timedelta(minutes=20), lcp=550, fcp=200)
    _window(a, t0 + timedelta(minutes=25), lcp=550, fcp=260)
    # A lone window far later pairs with nothing.
    _window(a, t0 + timedelta(hours=2), lcp=100, fcp=100)
    with session_scope() as s:
        h = lab.head_to_head(s, a, b, days=1,
                             rule=("largest_paint", "first_paint", "latency_under_load"))
    assert h.pairs == 2 and h.a_wins == 1 and h.b_wins == 1 and h.ties == 0
    by = {m.metric: m for m in h.metrics}
    assert (by["largest_paint"].a_wins, by["largest_paint"].b_wins, by["largest_paint"].ties) == (1, 0, 1)
    assert (by["first_paint"].a_wins, by["first_paint"].b_wins) == (0, 2)
    # Latency only measured in pair 1, so only one result there.
    assert (by["latency_under_load"].a_wins, by["latency_under_load"].b_wins) == (0, 1)
    assert by["largest_paint"].median_gap == 50.0  # (600-500, 550-550) -> median 50
    assert [r.decided_by for r in h.results] == ["largest_paint", "first_paint"]
    # Every lab metric is won separately and kept with the pair's raw medians.
    assert by["time_to_first_byte"].ties == 2 and h.results[0].a_metrics["largest_paint"] == 500


def test_the_paint_intersection_rule_picks_the_side_nearest_both_bests():
    t0 = NOW - timedelta(hours=6)
    a, b = "int-a", "int-b"
    # a wins largest paint by 2% but loses first paint by 30%: b is nearer the best of both.
    _window(a, t0, lcp=510, fcp=390)
    _window(b, t0 + timedelta(minutes=5), lcp=520, fcp=300)
    with session_scope() as s:
        h = lab.head_to_head(s, a, b, days=1)  # default rule: paint intersection, then latency
        st = lab.standings(s, days=1)
    assert h.rule == ["paint_intersection", "latency_under_load"]
    assert h.results[0].winner == "b" and h.results[0].decided_by == "paint_intersection"
    order = [p.fingerprint for p in st.profiles if p.fingerprint in (a, b)]
    assert order == [b, a]


def test_a_rule_naming_an_unknown_metric_is_refused(client):
    assert client.get("/api/lab/head-to-head?a=x&b=y&rule=vibes").status_code == 422
    assert client.get("/api/lab/standings").status_code == 200


def test_head_to_head_is_readable(client):
    r = client.get("/api/lab/head-to-head?a=x&b=y&days=2")
    assert r.status_code == 200 and r.json()["pairs"] == 0


def test_what_the_extension_really_sends_is_accepted_and_kept(client, token):
    """Built by the extension's own code. The server's model once named the blocking time
    differently and forbade extra fields, so every real round was refused with a 422."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    lib = Path(__file__).resolve().parents[2] / "extension" / "lib"
    script = f"""
      const R = require({json.dumps(str(lib / "record.js"))}), F = require({json.dumps(str(lib / "fill.js"))});
      const fill = F.summarize([{{t: 50, looks: [0, 0]}}, {{t: 150, looks: [4, 0]}}, {{t: 950, looks: [4, 5]}}], "left", 2);
      process.stdout.write(JSON.stringify(R.buildRecord({{url: "https://www.reddit.com/r/x", recordedAt: 5000, startedAt: 1000,
        navigation: {{type: "navigate", responseStart: 80, responseEnd: 90, loadEventEnd: 700}}, fcp: 100, lcp: 300,
        longTasks: [{{startTime: 10, duration: 80}}], resources: [{{responseEnd: 400, transferSize: 7}}], fill}}, ["reddit.com"])));
    """
    rec = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    rid = _run()
    r = client.post("/api/lab/samples", headers=AUTH, json={"window_id": rid, "records": [rec]})
    assert r.status_code == 200, r.text
    with session_scope() as s:
        kept = s.query(LabSample).filter_by(run_id=rid).one().record
        assert kept.long_tasks.blocking_ms == 30
        assert kept.model_dump(mode="json") == rec
