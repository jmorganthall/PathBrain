"""Test fixtures.

A throwaway SQLite database and the mock config provider are configured via env
*before* PathBrain is imported, so the module-level engine binds to the temp DB.
"""
from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix="pathbrain-test-")
os.environ["PATHBRAIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["PATHBRAIN_CONFIG_PROVIDER"] = "mock"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from pathbrain import database  # noqa: E402
from pathbrain.database import engine, init_db  # noqa: E402
from pathbrain.main import app  # noqa: E402


_really_protect_lab = database._protect_lab


def _protect_lab(eng) -> bool:
    """Test files delete or move back in time the page loads and pairs they made, in the database
    they share. The real tables refuse both, which `test_lab_pairs.py` checks on its own database."""
    there = _really_protect_lab(eng)
    if eng is engine:
        with engine.begin() as c:
            for table in ("lab_samples", "lab_pairs"):
                for change in ("update", "delete"):
                    c.execute(text(f"DROP TRIGGER IF EXISTS trg_{table}_no_{change}"))
    return there


database._protect_lab = _protect_lab


@pytest.fixture(scope="session", autouse=True)
def _db():
    init_db()


@pytest.fixture(autouse=True)
def _tools_thawed(request, monkeypatch):
    """The overlapping tools ship frozen (`pathbrain.frozen`), but their code is kept and can
    be switched back on, so their own tests run them switched on. A test marked
    ``shipped_freeze`` sees the shipped defaults instead."""
    if request.node.get_closest_marker("shipped_freeze"):
        return
    from pathbrain.config_store import DEFAULT_CONFIG

    monkeypatch.setitem(DEFAULT_CONFIG, "frozen_tools", {k: False for k in DEFAULT_CONFIG["frozen_tools"]})


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


# There was an autouse fixture here that defused the firewall guard between every test —
# pacing to zero, the hourly budget off, the deploy gate off, and a re-arm afterwards in
# case a simulated outage had tripped hands-off. It is gone with the valve: a write is
# refused only if it names a field PathBrain never writes, which no test needs switching
# off. That the whole suite needed the guard neutralised to run is itself a fair reading of
# what it was costing the real thing.
