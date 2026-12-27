"""The firewall gate finds every file that can write to the firewall (`scripts/firewall_files.py`)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("firewall_files", REPO / "scripts" / "firewall_files.py")
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def test_the_files_known_to_write_are_found_and_readers_are_not():
    found = {f.removeprefix("backend/pathbrain/") for f in gate.firewall_files(REPO)}
    assert {"firewall_write.py", "firewall_guard.py", "session_runtime.py", "providers/opnsense.py",
            "duel.py", "test_queue.py", "crown_follower.py", "main.py",
            "api/routes_settings.py", "api/routes_config.py"} <= found
    assert not found & {"lab.py", "desktop.py", "verdict.py", "pc_order.py", "models.py",
                        "allday.py", "first_look.py", "forced_test.py"}  # these only ask `test_queue.py`


@pytest.mark.parametrize("engine,writes", [
    ("from .firewall_write import apply_changes\ndef go(p):\n    apply_changes(p, [])\n", True),
    ("from . import firewall_write as fw\ndef go(p):\n    fw.apply_changes(p, [])\n", True),
    ("def go(p):\n    from pathbrain.firewall_write import apply_changes\n    apply_changes(p, [])\n", True),
    ("import pathbrain.firewall_write as fw\ndef go(p):\n    fw.apply_changes(p, [])\n", True),
    ("from .helper import switch\nasync def go(p):\n    switch(p)\n", True),
    ("from . import helper\nclass Engine:\n    def go(self, p):\n        helper.switch(p)\n", True),
    ("from .helper import read\ndef go(p):\n    return read(p)\n", False),
    ("from .firewall_write import normalize_changes\ndef go():\n    return normalize_changes([])\n", False),
])
def test_a_new_file_is_found_by_what_it_calls(tmp_path, engine, writes):
    package = tmp_path / gate.PACKAGE
    package.mkdir(parents=True)
    (package / "firewall_write.py").write_text(
        "def normalize_changes(c):\n    return c\ndef apply_changes(p, c):\n    p.apply_many(c)\n")
    (package / "helper.py").write_text(
        "from .firewall_write import apply_changes\ndef switch(p):\n    apply_changes(p, [])\n"
        "def read(p):\n    return p.discover()\n")
    (package / "new_engine.py").write_text(engine)
    assert (f"{gate.PACKAGE}/new_engine.py" in gate.firewall_files(tmp_path)) is writes
