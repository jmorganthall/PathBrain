"""The self-test (`lab_selftest`): one profile's rounds against each other, in milliseconds,
beside the spread between profiles; a match called only past that noise; and an account of
every desktop page load that was planned."""
from __future__ import annotations

import importlib.util
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

import pytest

from pathbrain import lab, lab_selftest
from pathbrain.config_store import get_config
from pathbrain.database import session_scope
from pathbrain.domain.background_load import LoadReport
from pathbrain.domain.lab import LabBatch
from pathbrain.methodology import ensure_current_methodology, overall_metrics
from pathbrain.models import LabSample, Run, RunStatus, Score

# A stretch of time no other test writes to, so the shared database can't leak in.
NOW = datetime(2031, 5, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _own_rows():
    yield
    with session_scope() as s:
        ids = [r for (r,) in s.query(Run.id).filter(Run.started_at >= NOW - timedelta(days=60))]
        s.query(LabSample).filter(LabSample.run_id.in_(ids)).delete()
        s.query(Score).filter(Score.run_id.in_(ids)).delete()
        s.query(Run).filter(Run.id.in_(ids)).delete()


def _version() -> str:
    with session_scope() as s:
        return ensure_current_methodology(s, get_config(s)).version


def _run(s, fp, start, values=None, *, version=None, minutes=4.0, status=RunStatus.COMPLETE,
         lab_on=False, load=None, comparability="exact") -> int:
    cfg = {"lab": {"enabled": True, "sites": ["a.com", "b.com"], "loads_per_site": 2}} if lab_on else {}
    run = Run(label="self-test", status=status, settings_fingerprint=fp, started_at=start,
              finished_at=start + timedelta(minutes=minutes), config_used=cfg, background_load=load)
    s.add(run)
    s.flush()
    if values is not None:
        s.add(Score(run_id=run.id, methodology_version=version, metric_values=values,
                    comparability=comparability))
        s.flush()
    return run.id


def _rec(at, fcp=200.0, lcp=400.0, hidden=False) -> dict:
    return {"v": 1, "host": "a.com", "recorded_at": at.isoformat(), "fcp_ms": fcp, "lcp_ms": lcp,
            "cls": 0.0, "hidden_before_paint": hidden}


def _by(report, instrument="nas"):
    return {m.metric: m for m in report.metrics if m.instrument == instrument}


def _corners(rng, rounds=40, noise=12.0, load=None):
    """x paints first soonest, y finishes soonest: the two corners of the scatter, alternating."""
    version = _version()
    with session_scope() as s:
        for i in range(rounds):
            t = NOW - timedelta(days=2) + timedelta(minutes=10 * i)
            for j, (fp, fcp, lcp) in enumerate((("st-x", 530, 1010), ("st-y", 640, 680))):
                _run(s, fp, t + timedelta(minutes=5 * j),
                     {"fcp": fcp + rng.gauss(0, noise), "lcp": lcp + rng.gauss(0, noise),
                      "cadence_cov": 1.5 + rng.gauss(0, 0.05)}, version=version, load=load)


def test_noise_is_in_milliseconds_and_the_corners_are_told_apart():
    _corners(random.Random(4))
    with session_scope() as s:
        r = lab_selftest.report(s, days=5, now=NOW)
    m = _by(r)
    # Two runs with 12 ms of noise each: 19 of 20 gaps fall under about 1.96 * 12 * sqrt(2).
    assert m["fcp"].unit == "ms" and 25 < m["fcp"].same_profile_gap_p95 < 42
    assert m["fcp"].pairs == 78 and m["fcp"].status == "ok"
    assert 100 < m["fcp"].spread < 120 and 315 < m["lcp"].spread < 345
    assert m["fcp"].best_fingerprint == "st-x" and m["lcp"].best_fingerprint == "st-y"
    assert m["fcp"].spread_is_real and m["lcp"].spread_is_real
    ladder = [d.detectable for d in m["fcp"].detectable]
    assert ladder == sorted(ladder, reverse=True)
    # The match defaults to the two corners, and each side wins its own paint.
    assert (r.match.a, r.match.b) == ("st-x", "st-y")
    calls = {x.metric: x for x in r.match.metrics if x.instrument == "nas"}
    assert calls["fcp"].call == "a" and calls["lcp"].call == "b" and calls["fcp"].pairs == 40
    assert calls["cadence_cov"].call == "within_noise"


def test_loaded_and_incomparable_runs_are_left_out():
    version = _version()
    _corners(random.Random(5), rounds=5, load=LoadReport(enabled=True, recipe_id="r", delivered=True))
    with session_scope() as s:
        _run(s, "st-x", NOW - timedelta(hours=1), {"fcp": 9.0}, version=version,
             comparability="incomparable")
        r = lab_selftest.report(s, days=5, now=NOW)
    assert _by(r)["fcp"].typical is None and r.match is None


def test_too_few_rounds_say_so_instead_of_guessing():
    _corners(random.Random(6), rounds=4)
    with session_scope() as s:
        r = lab_selftest.report(s, days=5, a="st-x", b="st-y", now=NOW)
    m = _by(r)["fcp"]
    assert m.status == "thin" and m.same_profile_gap_p95 is None and m.detectable == []
    assert {x.call for x in r.match.metrics} == {"unknown"}


@pytest.mark.parametrize("tails", [False, True], ids=["normal", "one-in-ten-rounds-bad"])
def test_the_stated_rates_hold_in_simulation(tails):
    """No true gap: called at most about 1 time in 20. A gap of the stated size: called at
    least about 9 times in 10. Checked with the noise itself estimated from 60 rounds."""
    rng = random.Random(11)

    def gap():
        return rng.gauss(0, 60 if tails and rng.random() < 0.1 else 20)

    for k in (1, 5, 20):
        false = seen = 0
        trials = 1500
        for _ in range(trials):
            p95 = lab_selftest._p95([abs(gap()) for _ in range(60)])
            got = median(gap() for _ in range(k))
            need = lab_selftest.needed_gap(p95, k)
            false += abs(got) > need
            seen += got + lab_selftest.detectable_gap(p95, k) > need
        assert false / trials < 0.08, k
        assert seen / trials > 0.87, k


def test_a_spread_made_by_days_is_not_credited_to_the_profiles():
    """Identical profiles, a site that slows down between two stretches of days, and each
    profile measured mostly in one of them: a wide scatter that means nothing."""
    rng, version = random.Random(9), _version()
    with session_scope() as s:
        for day in range(6):
            early = day < 3
            for i in range(20):
                fp = ("st-old" if early else "st-new") if i % 10 else "st-both"
                _run(s, fp, NOW - timedelta(days=8 - day) + timedelta(minutes=5 * i),
                     {"lcp": (660 if early else 1040) + rng.gauss(0, 15)}, version=version)
        r = lab_selftest.report(s, days=10, now=NOW)
    m = _by(r)["lcp"]
    assert m.spread > 350 and m.spread_is_real is False


def test_every_planned_load_is_accounted_for():
    t = NOW - timedelta(days=1)
    ok = t + timedelta(minutes=1)
    with session_scope() as s:
        whole = _run(s, "st-d", t, lab_on=True, minutes=5)
        late = _run(s, "st-d", t + timedelta(minutes=10), lab_on=True, minutes=1)
        _run(s, "st-d", t + timedelta(minutes=20), lab_on=True)  # the desktop never came
        failed = _run(s, "st-d", t + timedelta(minutes=30), lab_on=True, status=RunStatus.FAILED)
        _run(s, "st-d", t + timedelta(minutes=40))  # lab off: not a window
        s.commit()
        lab.store_batch(s, LabBatch(window_id=whole, records=[_rec(ok), _rec(ok), _rec(ok), _rec(ok, lcp=None)]))
        in_late, past = ok + timedelta(minutes=9, seconds=30), ok + timedelta(minutes=12)
        lab.store_batch(s, LabBatch(window_id=late, records=[
            _rec(in_late), _rec(in_late, hidden=True), _rec(past)]))  # the fourth never arrived
        lab.store_batch(s, LabBatch(window_id=failed, records=[_rec(ok + timedelta(minutes=30))] * 4))
        # store_batch stamps the real clock; the summary filters on it, so move it to this era.
        s.query(LabSample).filter(LabSample.run_id.in_([whole, late, failed])).update({"received_at": ok})
        s.commit()
        d = lab_selftest.dropped_loads(s, since=NOW - timedelta(days=2))
        counted = sum(r.loads for r in lab.summary(s, days=2, now=NOW).rows if r.fingerprint == "st-d")
    assert (d.windows, d.planned) == (4, 12)
    assert d.counted == counted == 5  # the same loads the lab itself counts
    assert (d.after_run_ended, d.hidden_before_paint, d.run_did_not_complete) == (1, 1, 4)
    assert d.never_arrived == 1 and d.counted_without_a_paint == 1
    assert d.counted + d.after_run_ended + d.hidden_before_paint + d.run_did_not_complete + d.never_arrived == d.planned
    assert (d.windows_with_no_loads, d.windows_short) == (1, 2)
    assert d.full_window_minutes == 5.0 and d.short_window_minutes == 2.5


def test_the_desktop_is_read_on_its_own():
    with session_scope() as s:
        for i in range(25):
            start = NOW - timedelta(days=1) + timedelta(minutes=5 * i)
            rid = _run(s, "st-desk", start, lab_on=True)
            s.commit()
            lab.store_batch(s, LabBatch(window_id=rid, records=[
                _rec(start + timedelta(minutes=1), fcp=300 + (i % 2) * 8)]))
            s.query(LabSample).filter_by(run_id=rid).update({"received_at": start})
        s.commit()
        r = lab_selftest.report(s, days=5, now=NOW)
    m = _by(r, "desktop")
    assert m["first_paint"].pairs == 24 and m["first_paint"].same_profile_gap_p95 == 8.0
    assert m["layout_shift"].status == "no_variation"  # never moved: no claim about its noise
    assert _by(r)["fcp"].typical is None


def test_desktop_rounds_are_compared_site_by_site():
    """A slow site missing from every other round must not read as a gap or a fast run."""
    with session_scope() as s:
        for i in range(24):
            start = NOW - timedelta(days=1) + timedelta(minutes=5 * i)
            rid = _run(s, "st-site", start, lab_on=True)
            s.commit()
            at = start + timedelta(minutes=1)
            recs = [{**_rec(at, fcp=300 + i % 2), "host": "www.wikipedia.org"}]
            if i % 2:
                recs.append({**_rec(at, fcp=2000), "host": "www.reddit.com"})
            lab.store_batch(s, LabBatch(window_id=rid, records=recs))
            s.query(LabSample).filter_by(run_id=rid).update({"received_at": start})
        s.commit()
        m = _by(lab_selftest.report(s, days=5, now=NOW), "desktop")["first_paint"]
        levels = [r.values["first_paint"] for r in lab_selftest._desktop_readings(s, 5, NOW)]
    assert m.pairs == 23 and m.same_profile_gap_p95 == 1.0
    assert max(levels) - min(levels) <= 1.0


def test_two_pcs_are_never_compared_with_each_other():
    with session_scope() as s:
        for i in range(48):
            start = NOW - timedelta(days=1) + timedelta(minutes=5 * i)
            rid = _run(s, "st-pcs", start, lab_on=True)
            s.commit()
            slow = i % 2  # the laptop is 300 ms slower than the desktop
            lab.store_batch(s, LabBatch(window_id=rid, device="laptop" if slow else "desktop", records=[
                _rec(start + timedelta(minutes=1), fcp=300 + 300 * slow + (i // 2) % 2)]))
            s.query(LabSample).filter_by(run_id=rid).update({"received_at": start})
        s.commit()
        m = _by(lab_selftest.report(s, days=5, now=NOW), "desktop")["first_paint"]
    assert m.pairs == 46 and m.same_profile_gap_p95 == 1.0


def test_the_report_is_readable_and_prints(client):
    assert client.get("/api/lab/self-test?days=3").status_code == 200
    assert client.get("/api/lab/self-test?a=only").status_code == 422
    _corners(random.Random(7))
    path = Path(__file__).resolve().parents[1] / "scripts" / "lab_self_test.py"
    spec = importlib.util.spec_from_file_location("lab_self_test_script", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    with session_scope() as s:
        text = script.format_report(lab_selftest.report(s, days=5, now=NOW))
    assert "19 of 20 rounds differ by under" in text and "a is better" in text
    assert "Desktop page loads" in text


def test_the_crown_legs_come_from_the_methodology():
    with session_scope() as s:
        definition = ensure_current_methodology(s, get_config(s)).definition
        r = lab_selftest.report(s, days=1, now=NOW)
    assert [m.metric for m in r.metrics if m.instrument == "nas"] == list(overall_metrics(definition)[0])
