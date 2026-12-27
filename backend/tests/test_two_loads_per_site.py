"""Back-to-backs load each site twice, not three times (Josh, 2026-12-27): the change reaches an
install that saved the old number, and pairs measured with three loads keep counting."""
from __future__ import annotations

from pathbrain import lab
from pathbrain.config_store import (
    CONFIG_KEY, CONFIG_UPGRADES, DEFAULT_CONFIG, UPGRADES_KEY, get_config, save_config, upgrade_config)
from pathbrain.database import session_scope
from pathbrain.models import AppConfig

import pytest

from tests.test_lab import _by, _h2h
from tests.test_lab_slow_rule import SITES, _race


@pytest.fixture
def fresh():
    def clear() -> None:
        with session_scope() as s:
            for key in (CONFIG_KEY, UPGRADES_KEY):
                if (row := s.get(AppConfig, key)) is not None:
                    s.delete(row)
            s.commit()
    clear()
    yield
    clear()


def _loads(s) -> int:
    return lab.lab_config(get_config(s)).loads_per_site


def test_a_saved_three_becomes_two_once(fresh):
    with session_scope() as s:
        # An install that already went through every earlier upgrade.
        s.add(AppConfig(key=UPGRADES_KEY, value={"applied": {n: "before" for n, _ in CONFIG_UPGRADES[:-1]}}))
        save_config(s, {"lab": {"enabled": True, "sites": ["reddit.com"], "loads_per_site": 3}})
        assert upgrade_config(s) == ["lab-two-loads-per-site"] and _loads(s) == 2
        assert get_config(s)["lab"]["enabled"] and get_config(s)["lab"]["sites"] == ["reddit.com"]
        save_config(s, {"lab": {"loads_per_site": 3}})  # chosen by hand afterwards
        assert upgrade_config(s) == [] and _loads(s) == 3


@pytest.mark.parametrize("saved,loads", [({}, 2), ({"loads_per_site": 5}, 5), ({"loads_per_site": 1}, 1)])
def test_only_the_old_default_is_moved(fresh, saved, loads):
    with session_scope() as s:
        save_config(s, {"lab": saved})
        upgrade_config(s)
        assert _loads(s) == loads
        assert DEFAULT_CONFIG["lab"]["loads_per_site"] == 2


def test_pairs_with_three_loads_and_with_two_count_in_one_match():
    a, b = "loads-a", "loads-b"
    _race(a, b, lambda i: {s: [500, 501 + i, 502] for s in SITES}, lambda i: {s: [600, 601 + i, 602] for s in SITES}, n=5)
    three = _h2h(a, b)
    assert three.pairs == 5
    _race(a, b, lambda i: {s: [500, 502 + i] for s in SITES}, lambda i: {s: [600, 602 + i] for s in SITES}, n=5)
    both = _h2h(a, b)
    assert both.pairs == 10 and _by(both)["first_paint"].a_wins == 10
