"""What was read from the stored page loads, kept in a file so a restart doesn't read them all again.

It is a cache and nothing else: delete the file and the next read makes it again. Every entry carries what
it was read from (`lab.reading_keys`), so one whose test has changed since is read afresh, and the whole
file is dropped when any of the code it came from (`READ_BY`) has changed.
"""
from __future__ import annotations

import hashlib
import os
import pickle
import sys
import threading
from pathlib import Path

from . import lab, lab_pairs, results_table
from .config import get_settings
from .logging_config import get_logger

log = get_logger("kept_reads")

#: The code that turns a stored page load into what is kept. `test_kept_reads.py` follows a real read and
#: fails if it goes through a file that is missing here.
READ_BY = ("lab.py", "lab_pairs.py", "head_to_head_rank.py", "results_table.py", "lab_stats.py", "background_load.py",
           "settings_overrides.py", "settings_profile.py", "interpret/visual_fill.py", "domain/lab.py",
           "domain/background_load.py", "domain/head_to_head_rank.py", "domain/results.py")
#: Tests read from their page loads before the file is written again: what a restart reads at most.
SAVE_EVERY = 50

_saving = threading.Lock()
_saved_at = 0  # results_table.tests_read() when the file was last written


def path() -> Path | None:
    """Beside the database, or None when that isn't a file."""
    kind, _, db = get_settings().database_url.partition("sqlite:///")
    return Path(db).with_name("kept-reads.pickle") if not kind and db and db != ":memory:" else None


def _made_by() -> str:
    here = Path(__file__).parent
    code = hashlib.sha256(sys.version.encode())
    for name in READ_BY:
        code.update(name.encode() + (here / name).read_bytes())
    return code.hexdigest()


def restore() -> None:
    """At the start, before anyone asks."""
    file = path()
    if file is None or not file.exists():
        return
    try:
        with file.open("rb") as f:
            if pickle.load(f) != _made_by():
                log.info("The way page loads are read has changed, so all of them are read again")
                return
            results_table._tests, answers, readings, results_table._settings = pickle.load(f)
        results_table._loads = results_table.in_order(results_table._tests)
        lab_pairs._answers.update(answers)
        lab._read.update(readings)
        log.info("%d test(s) already read before the restart", len(results_table._tests))
    except Exception:  # noqa: BLE001 - a cache: without it the loads are read again
        log.warning("What was read before the restart could not be used", exc_info=True)


def save_if_grown() -> None:
    """Write the file once enough tests were read since the last time."""
    global _saved_at
    file, read = path(), results_table.tests_read()
    if file is None or read - _saved_at < SAVE_EVERY or not _saving.acquire(blocking=False):
        return
    try:
        with lab_pairs._answering:
            answers = {question: dict(kept) for question, kept in lab_pairs._answers.items()}
        half = file.with_suffix(".new")
        with half.open("wb") as f:
            pickle.dump(_made_by(), f)
            pickle.dump((results_table._tests, answers, dict(lab._read), dict(results_table._settings)), f, protocol=5)
        os.replace(half, file)
        _saved_at = read
    except Exception:  # noqa: BLE001 - only the next start is slower
        log.warning("What was read could not be kept for the next start", exc_info=True)
    finally:
        _saving.release()
