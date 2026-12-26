"""The newest page loads from the test PC (`lab_arrivals`): what each measured, and whether it
counts by the rule every lab result uses."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.models import LabSample, Run, RunStatus

NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        with session_scope() as s:
            s.query(LabSample).delete()
            s.query(Run).filter(Run.label == "arrivals").delete()
    wipe()
    yield
    wipe()


def _load(status=RunStatus.COMPLETE, *, hidden=False, lcp=400.0) -> None:
    with session_scope() as s:
        run = Run(label="arrivals", status=status, settings_fingerprint="fp-arrive",
                  started_at=NOW - timedelta(minutes=5),
                  finished_at=NOW if status == RunStatus.COMPLETE else None)
        s.add(run)
        s.flush()
        s.add(LabSample(run_id=run.id, seq=0, device="desk", record=LabRecord(
            v=1, host="shop.example", recorded_at=(NOW - timedelta(minutes=1)).isoformat(),
            fcp_ms=200.0, lcp_ms=lcp, cls=0.05, hidden_before_paint=hidden)))


def test_newest_first_with_what_counts_and_why_not(client):
    _load(lcp=410.0)
    _load(hidden=True)
    _load(RunStatus.FAILED)
    _load(RunStatus.RUNNING, lcp=None)
    body = client.get("/api/lab/arrivals").json()
    got = body["arrivals"]
    assert [x["state"] for x in got] == ["waiting", "left_out", "left_out", "counted"]
    assert [x["reason"] for x in got] == [
        None, "its test did not complete", "the page was hidden while it drew", None]
    assert got[0]["largest_paint"] is None  # never reported is absent, not 0
    first = got[-1]
    assert (first["site"], first["device"], first["first_paint"], first["largest_paint"], first["smoothness"]) == (
        "shop.example", "desk", 200.0, 410.0, 0.05)
    assert body["testing"] is True and body["loads_today"] == 4
    assert client.get("/api/lab/arrivals", params={"limit": 2}).json()["arrivals"] == got[:2]


def test_no_data_yet_is_an_empty_list_with_the_pcs_state(client):
    body = client.get("/api/lab/arrivals").json()
    assert body["arrivals"] == [] and body["loads_today"] == 0 and body["status"]["state"]
