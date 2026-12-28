"""The results table (`results_table`): plain medians per profile and site, with a gap to SQM
off called better or worse only when it holds on the days both were tested."""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from pathbrain import coordinator, results_table
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.domain.results import Load
from pathbrain.models import BenchmarkResult, LabSample, Run, RunSiteLoads, RunStatus
from pathbrain.results_table import rows_from
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT

D0 = date(2026, 12, 1)
OFF = SQM_OFF_FINGERPRINT


def _tests(fp, day, lcp, *, sites=("a.com", "b.com"), n=10, first_run=0, noise=5.0, seed=0):
    rng = random.Random(f"{fp}{day}{seed}")
    return [
        Load(fp, site, first_run + i, D0 + timedelta(days=day),
              {"largest_paint": lcp + rng.gauss(0, noise), "first_paint": 300 + rng.gauss(0, noise)})
        for i in range(n) for site in sites
    ]


def _by(loads):
    _sites, rows = rows_from(loads)
    return {r.fingerprint: r for r in rows}


def test_better_and_worse_than_sqm_off_are_called_and_noise_is_not():
    got = _by(_tests(OFF, 0, 600) + _tests("fast", 0, 500, first_run=100) + _tests("slow", 0, 700, first_run=200))
    lcp = {fp: r.readings["largest_paint"] for fp, r in got.items()}
    assert (lcp["fast"].call, lcp["slow"].call, lcp[OFF].call) == ("better", "worse", None)
    assert lcp["fast"].vs_off == pytest.approx(-100, abs=8)
    assert {got[fp].readings["first_paint"].call for fp in ("fast", "slow")} == {"unclear"}


def test_a_slow_day_for_everyone_is_not_a_slow_profile():
    """AP News moves between 0.5 s and 7 s by day. "late" only ran on the slow day."""
    loads = (_tests(OFF, 0, 500) + _tests("early", 0, 500, first_run=100)
             + _tests(OFF, 1, 2000, first_run=200) + _tests("late", 1, 2000, first_run=300))
    got = _by(loads)
    late, early = got["late"].readings["largest_paint"], got["early"].readings["largest_paint"]
    assert late.value > 1900 and early.value < 600  # shown as measured
    assert (late.call, early.call) == ("unclear", "unclear")


def test_a_profile_never_tested_on_the_same_day_as_sqm_off_is_not_compared():
    got = _by(_tests(OFF, 0, 500) + _tests("other", 1, 900, first_run=100))
    assert got["other"].readings["largest_paint"].call is None and got["other"].readings["largest_paint"].value


def test_a_slower_pc_or_wifi_is_not_a_slower_profile():
    """"laptop" was only tested on a slower machine, on the same day SQM off ran on both."""
    loads = _tests(OFF, 0, 500, n=60) + _tests("desk", 0, 500, first_run=100)
    for fp, first in ((OFF, 200), ("laptop", 300)):
        loads += [replace(x, machine="AIR|wifi") for x in _tests(fp, 0, 900, first_run=first)]
    got = _by(loads)
    assert {got[fp].readings["largest_paint"].call for fp in ("desk", "laptop")} == {"unclear"}


def test_forced_loads_count_but_are_compared_only_with_forced_ones():
    """Someone may be using the PC during a forced test, which slows every profile alike."""
    forced = [replace(x, forced=True) for x in _tests("mine", 0, 900, first_run=100)]
    got = _by(_tests(OFF, 0, 500) + forced)["mine"]
    assert (got.loads, got.forced_loads, got.sites[0].forced_loads) == (20, 20, 10)
    lcp = got.readings["largest_paint"]
    assert lcp.value == pytest.approx(900, abs=10) and lcp.call is None, "shown, not called slower"
    off = [replace(x, forced=True) for x in _tests(OFF, 0, 1000, first_run=200)]
    assert _by(_tests(OFF, 0, 500) + forced + off)["mine"].readings["largest_paint"].call == "better"


def test_a_profile_equal_to_sqm_off_is_rarely_called():
    called = 0
    for seed in range(60):
        loads = _tests(OFF, 0, 600, noise=60, n=12, seed=seed)
        for p in range(10):
            loads += _tests(f"p{p}", 0, 600, noise=60, n=12, first_run=100 + p * 100, seed=seed)
        called += sum(r.readings["largest_paint"].call in ("better", "worse") for r in _by(loads).values())
    assert called / 600 < 0.03


def test_a_profile_that_missed_a_site_gets_no_average_but_keeps_its_sites():
    got = _by(_tests("full", 0, 500) + _tests("full2", 0, 500, first_run=50)
              + _tests("part", 0, 100, sites=("a.com",), first_run=99))
    assert got["part"].readings["largest_paint"].value is None
    assert [s.site for s in got["part"].sites] == ["a.com"]
    assert got["part"].sites[0].readings["largest_paint"].value == pytest.approx(100, abs=10)


# ── Through the API ───────────────────────────────────────────────────────────────────


@pytest.fixture
def _clean():
    def wipe():
        with session_scope() as s:
            for model in (LabSample, RunSiteLoads):
                s.query(model).delete()
            s.query(Run).filter(Run.label == "rt").delete()
    wipe()
    yield
    wipe()


def _run(s, fp, status=RunStatus.COMPLETE, **kw):
    now = datetime.now(timezone.utc)
    run = Run(label="rt", status=status, settings_fingerprint=fp, started_at=now - timedelta(minutes=30),
              finished_at=now - timedelta(minutes=20), **kw)
    s.add(run)
    s.flush()
    return run


def _desktop(s, run, lcp):
    for i in range(3):
        s.add(LabSample(run_id=run.id, seq=i, record=LabRecord(
            v=1, host="rt-news.example", recorded_at=(run.started_at + timedelta(minutes=1, seconds=i)).isoformat(),
            fcp_ms=200, lcp_ms=lcp, cls=0.1)))


def test_the_desktop_table_and_the_test_in_progress(client, _clean):
    with session_scope() as s:
        for fp, lcp in (("rt-one", 400), ("rt-two", 600)):
            _desktop(s, _run(s, fp), lcp)
        live = _run(s, "rt-two", RunStatus.RUNNING, iterations=5, iterations_completed=2)
        _desktop(s, live, 9000)
        live_id = live.id
    body = client.get("/api/results-table").json()
    assert body["source"] == "desktop" and body["sites"] == ["rt-news.example"]
    assert {r["fingerprint"]: (r["loads"], r["readings"]["largest_paint"]["value"]) for r in body["rows"]} == {
        "rt-one": (3, 400), "rt-two": (3, 600)}  # the unfinished test is not counted yet
    now = client.get("/api/results-table/running").json()
    assert (now["run_id"], now["done"], now["total"], now["desktop_loads"]) == (live_id, 2, 5, 3)
    assert body["running"] == now


def test_a_finished_test_is_read_once_and_again_when_it_changes(client, _clean, monkeypatch):
    """Josh's table took 6 to 12 s, because every view read every page load again, once per measure."""
    def loads():
        with session_scope() as s:
            return {r.fingerprint: r.loads for r in results_table.build(s, source="desktop").rows}

    with session_scope() as s:
        one, two = _run(s, "rt-once"), _run(s, "rt-again", RunStatus.PC_ONLY)
        _desktop(s, one, 400)
        _desktop(s, two, 500)
        two_id = two.id
    assert loads() == {"rt-once": 3, "rt-again": 3}
    read, really = [], results_table._load
    monkeypatch.setattr(results_table, "_load", lambda sample, *a: read.append(sample.run_id) or really(sample, *a))
    assert loads() == {"rt-once": 3, "rt-again": 3} and read == []
    with session_scope() as s:
        s.add(LabSample(run_id=two_id, seq=9, record=LabRecord(
            v=1, host="rt-news.example", recorded_at=(s.get(Run, two_id).started_at + timedelta(minutes=1, seconds=9)).isoformat(),
            fcp_ms=200, lcp_ms=700, cls=0.1)))
    assert loads() == {"rt-once": 3, "rt-again": 4} and set(read) == {two_id}
    with session_scope() as s:
        s.get(Run, two_id).status = RunStatus.FAILED
    assert loads() == {"rt-once": 3}


def test_a_runs_raw_is_read_in_once_and_never_while_measuring(client, _clean, monkeypatch):
    raw = {"iterations": [{"urls": {"https://www.reddit.com/": {
        "nav": {"startTime": 0, "responseStart": 50, "loadEventEnd": 900},
        "paint": {"fcp": 210, "lcp": 430}}}}] * 2}
    with session_scope() as s:
        ids = []
        for _ in range(3):
            run = _run(s, "rt-nas")
            s.add(BenchmarkResult(run_id=run.id, plugin="browser", raw=raw))
            ids.append(run.id)
    monkeypatch.setattr(coordinator, "busy", lambda: True)
    with session_scope() as s:
        assert results_table.read_in(s, ids) == {}
    monkeypatch.setattr(coordinator, "busy", lambda: False)
    with session_scope() as s:
        got = results_table.read_in(s, ids)
    assert [(x.site, x.first_paint, x.largest_paint) for x in got[ids[0]].loads] == [("reddit.com", 210, 430)] * 2
    monkeypatch.setattr(results_table, "site_loads", lambda *_a: pytest.fail("read twice"))
    with session_scope() as s:
        assert len(results_table.read_in(s, ids)) == 3
        s.query(BenchmarkResult).filter(BenchmarkResult.run_id.in_(ids)).delete()


def test_a_profile_only_the_pc_measured_is_named_here(client, _clean):
    """The NAS's profile list never sees a PC-only run, so this table has to say who it is."""
    with session_scope() as s:
        _desktop(s, _run(s, "rt-pc", RunStatus.PC_ONLY, settings=[{"label": "wan", "quantum": 1514}]), 400)
        _desktop(s, _run(s, "rt-off", RunStatus.PC_ONLY, settings=[{"label": "wan", "enabled": False}]), 600)
    rows = {r["fingerprint"]: r for r in client.get("/api/results-table?source=desktop").json()["rows"]}
    assert rows["rt-pc"]["name"] and "1514" in rows["rt-pc"]["label"]
    assert not rows["rt-pc"]["is_sqm_off"] and rows["rt-off"]["is_sqm_off"]
    assert "rt-pc" not in {p["fingerprint"] for p in client.get("/api/settings/profiles").json()["profiles"]}


def test_the_table_the_chart_and_the_winner_read_one_scale(client, _clean):
    """Josh, 2026-12-27: the crown sat behind most dots on the chart. ``good`` was tested only in a slow hour,
    so its plain median is the worst of the three, and it wins."""
    from pathbrain.config_store import save_config
    from tests.test_lab import _race

    _race("one-mid", "one-good", 8, {"fcp": 900, "lcp": 2000}, {"fcp": 800, "lcp": 1700}, hours_ago=60)
    _race("one-mid", "one-bad", 8, {"fcp": 200, "lcp": 500}, {"fcp": 230, "lcp": 600}, hours_ago=30)
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
    try:
        rows = {r["fingerprint"]: r for r in client.get("/api/results-table?source=desktop").json()["rows"]}
        winner = client.get("/api/verdict").json()["verdict"]["fingerprint"]
    finally:
        with session_scope() as s:
            save_config(s, {"lab": {"decides_crown": False}})
    by_place = sorted(rows, key=lambda fp: rows[fp]["on_scale"]["place"])
    assert by_place == ["one-good", "one-mid", "one-bad"] and winner == by_place[0]
    assert max(rows, key=lambda fp: rows[fp]["readings"]["largest_paint"]["value"]) == "one-good"
    for m in ("first_paint", "largest_paint"):
        assert min(rows, key=lambda fp: rows[fp]["on_scale"][m]) == winner
