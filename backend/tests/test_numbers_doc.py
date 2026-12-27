"""`docs/numbers.md` lists the numbers Claude picked, for Josh to review. Each row names where the
number lives, so the list can't quietly fall behind the code."""
from __future__ import annotations

import importlib
import importlib.util
import re
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[2] / "docs" / "numbers.md"
ROW = re.compile(r"^\| [^|]+ \| (?P<value>[\d.]+) \| `(?P<where>[^`]+)` \|", re.M)
STEP = re.compile(r"(?P<name>\w+)(?P<call>\((?P<arg>\d*)\))?")


def _in_code(where: str) -> float:
    """The number at ``where``: a module, then names, config keys and calls such as ``f(3)``."""
    steps = where.split(".")
    path = ["pathbrain"]
    while importlib.util.find_spec(".".join([*path, steps[0]])):
        path.append(steps.pop(0))
        if not hasattr(importlib.import_module(".".join(path)), "__path__"):
            break
    at = importlib.import_module(".".join(path))
    for step in steps:
        m = STEP.fullmatch(step)
        assert m, f"can't read {step!r} in {where}"
        at = at[m["name"]] if isinstance(at, dict) else getattr(at, m["name"])
        if m["call"]:
            at = at(int(m["arg"])) if m["arg"] else at()
    return float(at)


ROWS = [(m["where"], m["value"]) for m in ROW.finditer(DOC.read_text(encoding="utf-8"))]


def test_every_row_is_read():
    numbers = [line for line in DOC.read_text(encoding="utf-8").splitlines()
               if line.startswith("| ") and not line.startswith(("| Number", "| ---"))]
    assert len(numbers) == len(ROWS) > 0, "a row of docs/numbers.md has no plain number or no `where`"


@pytest.mark.parametrize("where,value", ROWS)
def test_the_list_matches_the_code(where, value):
    assert _in_code(where) == float(value), f"docs/numbers.md is out of date for {where}"
