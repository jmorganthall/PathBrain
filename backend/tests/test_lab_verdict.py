"""The lab deciding the crown (`verdict._lab`): off by default; when on, the paint
intersection picks, and with too little desktop data the sitting crown is held, never the
ring's pick."""
from __future__ import annotations

from datetime import timedelta

import pytest

from pathbrain import crowning, verdict
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.verdict import Verdict
from pathbrain.models import Run, RunStatus, VerdictRecord

from tests.test_lab import NOW, _window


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


def _sitting(fp: str):
    with session_scope() as s:
        verdict.record(s, Verdict(fingerprint=fp, source="ring", policy="ring", detail="x"))
        s.commit()


def test_off_by_default_the_ring_decides():
    with session_scope() as s:
        assert verdict.current(s, None).fingerprint == "ring-pick"


def test_with_too_little_lab_data_the_sitting_crown_is_held():
    _sitting("sitting-crown")
    _window("lone", NOW - timedelta(hours=1), lcp=400, fcp=200)  # one profile, one window
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True, "min_windows": 3}})
        v = verdict.current(s, None)
    assert (v.fingerprint, v.source, v.policy) == ("sitting-crown", "lab_hold", "lab")


def test_with_enough_data_the_paint_intersection_picks():
    _sitting("sitting-crown")
    t0 = NOW - timedelta(hours=5)
    for i in range(3):
        # near: 2% slower largest paint, best first paint; far: best largest, 30% slower first.
        _window("near", t0 + timedelta(minutes=10 * i), lcp=510, fcp=300)
        _window("far", t0 + timedelta(minutes=10 * i + 5), lcp=500, fcp=390)
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True, "min_windows": 3}})
        v = verdict.current(s, None)
    assert (v.fingerprint, v.source, v.policy) == ("near", "lab", "lab")
