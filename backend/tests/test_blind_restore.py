"""The Blind test is gone, but one cut off by that update still gets its settings put back."""
from __future__ import annotations

import pytest
from tests.faults import FaultyProvider

from pathbrain import blind_restore
from pathbrain.database import session_scope
from pathbrain.models import BlindSession, BlindSessionStatus
from pathbrain.providers import mock as mock_mod
from pathbrain.settings_profile import normalize


@pytest.fixture()
def fw(monkeypatch):
    mock_mod._OVERRIDES.clear()
    provider = FaultyProvider()
    monkeypatch.setattr(blind_restore, "get_provider", lambda: provider)
    yield provider
    mock_mod._OVERRIDES.clear()


def _interrupted(baseline) -> int:
    with session_scope() as s:
        row = BlindSession(fingerprint_a="a", fingerprint_b="b", pairs=3,
                           status=BlindSessionStatus.RUNNING, baseline=baseline)
        s.add(row)
        s.flush()
        return row.id


def test_a_restart_restores_an_interrupted_session_once(fw):
    before = normalize(fw.discover())
    sid = _interrupted(before)
    mock_mod._OVERRIDES["quantum"] = 6000
    assert normalize(fw.discover()) != before
    assert blind_restore.reconcile_interrupted_blind_sessions() == 1
    assert normalize(fw.discover()) == before
    with session_scope() as s:
        assert s.get(BlindSession, sid).status == BlindSessionStatus.FAILED
    mock_mod._OVERRIDES["quantum"] = 6000
    assert blind_restore.reconcile_interrupted_blind_sessions() == 0
    assert normalize(fw.discover()) != before


def test_a_session_that_never_read_the_firewall_changes_nothing(fw):
    _interrupted(None)
    mock_mod._OVERRIDES["quantum"] = 6000
    live = normalize(fw.discover())
    assert blind_restore.reconcile_interrupted_blind_sessions() == 1
    assert normalize(fw.discover()) == live


def test_a_failed_restore_says_so_and_startup_goes_on(monkeypatch):
    sid = _interrupted([{"label": "wan", "quantum": 1514}])
    monkeypatch.setattr(blind_restore, "get_provider", lambda: 1 / 0)
    assert blind_restore.reconcile_interrupted_blind_sessions() == 1
    with session_scope() as s:
        assert "NOT put back" in s.get(BlindSession, sid).error
