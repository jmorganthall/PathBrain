"""Every load behind the lab's medians (`lab_loads`): nothing averaged away, outliers marked
but counted, and loads that were left out reported with the reason."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pathbrain import lab
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.models import LabSample, Run, RunStatus

NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _clean():
    with session_scope() as s:
        s.query(LabSample).delete()


def _loads(fp: str, lcps, *, status=RunStatus.COMPLETE, hidden=False, late=False, host="www.wikipedia.org") -> None:
    start = NOW - timedelta(minutes=30)
    with session_scope() as s:
        run = Run(label="lab", status=status, settings_fingerprint=fp, started_at=start,
                  finished_at=start + timedelta(minutes=10))
        s.add(run)
        s.flush()
        for i, lcp in enumerate(lcps):
            at = start + timedelta(minutes=20 if late else 1, seconds=i)
            s.add(LabSample(run_id=run.id, seq=i, record=LabRecord(
                v=1, host=host, recorded_at=at.isoformat(), fcp_ms=100.0, lcp_ms=lcp,
                hidden_before_paint=hidden)))


def _row(client, fp, **params):
    body = client.get("/api/lab/loads", params={"fingerprint": fp, **params}).json()
    assert len(body["rows"]) == 1
    return body["rows"][0]


def test_every_load_is_returned_and_a_slow_one_is_marked_but_counted(client):
    _loads("fp-spread", [500, 510, 520, 530, 540, 550, 560, 570, 3500])
    row = _row(client, "fp-spread")
    assert [x["value"] for x in row["loads"]] == [500, 510, 520, 530, 540, 550, 560, 570, 3500]
    assert [x["value"] for x in row["loads"] if x["outlier"]] == [3500] and row["outliers"] == 1
    assert (row["median"], row["fastest"], row["slowest"]) == (540, 500, 3500)
    assert (row["quarter"], row["three_quarters"]) == (520, 560)


def test_two_loads_show_what_their_median_hides(client):
    """The judge's median of two is their average. Both loads must still be visible."""
    _loads("fp-two", [500, 3500])
    row = _row(client, "fp-two")
    assert row["median"] == 2000 and [x["value"] for x in row["loads"]] == [500, 3500]
    assert row["quarter"] is None and row["outliers"] == 0  # too few to call either one odd


def test_left_out_loads_are_reported_with_the_reason(client):
    _loads("fp-out", [400])
    _loads("fp-out", [900], hidden=True)
    _loads("fp-out", [901, 902], late=True)
    _loads("fp-out", [903], status=RunStatus.FAILED)
    _loads("fp-out", [None])
    row = _row(client, "fp-out")
    assert [x["value"] for x in row["loads"]] == [400] and row["unmeasured"] == 1
    assert {x["reason"]: x["loads"] for x in row["left_out"]} == {
        "the page was hidden while it drew": 1, "recorded outside its test": 2, "its test stopped early": 1}


def test_a_forced_tests_loads_count_for_the_profile_but_never_in_a_head_to_head(client):
    _loads("fp-forced", [400])
    _loads("fp-forced", [500, 600], status=RunStatus.FORCED)
    row = _row(client, "fp-forced")
    assert [(x["value"], x["forced"]) for x in row["loads"]] == [(400, False), (500, True), (600, True)]
    assert row["median"] == 500 and not row["left_out"]
    with session_scope() as s:
        assert [w.sites["wikipedia.org"]["largest_paint"] for w in lab.window_readings(s, {"fp-forced"}, days=90, now=NOW)] == [400]


def test_the_loads_shown_are_the_loads_judged(client):
    _loads("fp-same", [400, 600])
    _loads("fp-same", [9000], hidden=True)
    with session_scope() as s:
        readings = [r for r in lab.window_readings(s, {"fp-same"}) if r.sites]
    assert [m["largest_paint"] for r in readings for m in r.sites.values()] == [500]
    assert [x["value"] for x in _row(client, "fp-same")["loads"]] == [400, 600]


def test_an_unknown_metric_is_refused(client):
    assert client.get("/api/lab/loads?metric=vibes").status_code == 422


def test_raw_loads_come_back_as_sent_in_parts_with_bad_ones_too(client):
    _loads("fp-raw", [500, 510], hidden=True)
    _loads("fp-raw", [520], status=RunStatus.FAILED)
    first = client.get("/api/lab/raw-loads", params={"limit": 2}).json()
    rest = client.get("/api/lab/raw-loads", params={"limit": 2, "after": first["more_after"]}).json()
    assert [x["record"]["lcp_ms"] for x in first["loads"] + rest["loads"]] == [500, 510, 520]
    assert first["loads"][0]["record"]["hidden_before_paint"] and rest["more_after"] is None
    one = client.get("/api/lab/raw-loads", params={"run_id": rest["loads"][0]["run_id"]}).json()
    assert [x["seq"] for x in one["loads"]] == [0] and one["more_after"] is None
