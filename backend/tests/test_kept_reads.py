"""A restart takes up what was read from the stored page loads before it, and never uses a stale copy."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pathbrain import head_to_head_rank, kept_reads, lab, lab_pairs, results_table
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.models import Run, RunStatus

from .test_lab_pairs import _race

#: What a read goes through that has no say in what is kept: where rows and settings come from.
ONLY_CARRIES = {"config.py", "config_store.py", "database.py", "logging_config.py", "grade_rule.py", "kept_reads.py"}


def _forget() -> None:
    """As a restart does."""
    results_table._tests, results_table._loads, results_table._rows = {}, [], None
    results_table._settings.clear()
    lab_pairs._answers.clear()
    lab._read.clear()


def _table():
    with session_scope() as s:
        found = results_table.build(s, source="desktop").model_dump()
    return sorted(found["rows"], key=lambda r: r["fingerprint"])


@pytest.fixture(autouse=True)
def _own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(kept_reads, "path", lambda: tmp_path / "kept-reads.pickle")
    monkeypatch.setattr(kept_reads, "SAVE_EVERY", 1)
    monkeypatch.setattr(kept_reads, "_saved_at", results_table.tests_read())
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True, "sites": ["reddit.com"]}})
        s.commit()
    runs = _race("kept-a", "kept-b", 2, {"fcp": 200, "lcp": 400}, {"fcp": 220, "lcp": 430}, hours_ago=30)
    _forget()
    yield runs
    _forget()


def test_after_a_restart_no_stored_load_is_read_again_and_the_table_is_the_same(monkeypatch):
    before = _table()
    _forget()
    kept_reads.restore()
    monkeypatch.setattr(lab, "_read_tests", lambda *_a: pytest.fail("read the page loads again"))
    monkeypatch.setattr(results_table, "_load", lambda *_a: pytest.fail("read the page loads again"))
    assert _table() == before


def test_a_test_that_changed_while_pathbrain_was_down_is_read_afresh():
    _table()
    with session_scope() as s:
        for run in s.query(Run).filter(Run.settings_fingerprint == "kept-b"):
            run.status = RunStatus.FAILED
        s.commit()
    _forget()
    kept_reads.restore()
    restored = _table()
    _forget()
    assert restored == _table()
    assert "kept-b" not in {r["fingerprint"] for r in restored}


def test_other_code_or_a_broken_file_only_means_reading_again(monkeypatch):
    before = _table()
    for spoil in (lambda: monkeypatch.setattr(kept_reads, "_made_by", lambda: "other code"),
                  lambda: kept_reads.path().write_bytes(b"half a fi")):
        spoil()
        _forget()
        kept_reads.restore()
        assert not results_table._tests and not lab_pairs._answers
        assert _table() == before


def test_every_file_a_read_goes_through_is_one_that_drops_what_was_kept():
    package = Path(lab.__file__).parent
    through: set[str] = set()

    def follow(frame, _event, _arg):
        file = Path(frame.f_code.co_filename)
        if package in file.parents:
            through.add(str(file.relative_to(package)))

    before = sys.gettrace()
    sys.settrace(follow)
    try:
        with session_scope() as s:
            results_table._desktop(s, 7, "longest_freeze")
            head_to_head_rank._read(s, head_to_head_rank.DEFAULT_RULE, None, None, None)
    finally:
        sys.settrace(before)
    assert {"lab.py", "head_to_head_rank.py"} <= through
    assert through - set(kept_reads.READ_BY) - ONLY_CARRIES == set()
