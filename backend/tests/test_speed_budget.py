"""The speed budget on the pooled record (`crowning.budget_check`): whether a profile is
clearly much slower than the field's fastest LCP or FCP. The fallback chain that used to
follow the first crown within it is gone (S20): the ring decides the crown, and its budget
is judged on ring milliseconds (`test_ring_crown.py`)."""
from __future__ import annotations

import pytest

from pathbrain import crowning
from pathbrain.config_store import get_config, save_config
from pathbrain.database import session_scope

FASTEST = {"profiles": 3,
           "fcp": {"fingerprint": "f", "name": None, "label": None, "ms": 200.0, "iterations": 40},
           "lcp": {"fingerprint": "l", "name": None, "label": None, "ms": 500.0, "iterations": 40}}


def _gap(pct: float, clear: bool = True) -> dict:
    return {"ms": 0.0, "fastest_ms": 0.0, "delta_ms": pct * 5, "pct": pct, "bar_ms": 10.0,
            "clear": clear, "is_fastest": pct == 0}


@pytest.fixture
def gaps(monkeypatch):
    """Gaps per fingerprint, as the pooled field would read them."""
    table: dict[str, dict] = {}

    from pathbrain import pooled_field

    monkeypatch.setattr(pooled_field, "fastest_legs", lambda *a, **k: FASTEST)
    monkeypatch.setattr(pooled_field, "leg_gaps",
                        lambda s, v, f, fps, **k: {fp: table[fp] for fp in fps if fp in table})
    yield table


def test_the_default_budget_is_twenty_on_lcp_and_twenty_five_on_fcp():
    with session_scope() as s:
        assert crowning.speed_budget(get_config(s)) == {"enabled": True, "lcp_pct": 20.0, "fcp_pct": 25.0}


def test_a_profile_twice_as_slow_is_over_the_budget(gaps):
    gaps["slow"] = {"lcp": _gap(100.0), "fcp": _gap(10.0)}
    gaps["quick"] = {"lcp": _gap(5.0), "fcp": _gap(20.0)}
    with session_scope() as s:
        slow = crowning.budget_check(s, "slow")
        quick = crowning.budget_check(s, "quick")
    assert slow["within"] is False and [o["leg"] for o in slow["over"]] == ["lcp"]
    assert slow["over"][0]["limit_pct"] == 20.0
    assert quick["within"] is True


def test_a_gap_inside_the_noise_never_trips_the_budget(gaps):
    gaps["noisy"] = {"lcp": _gap(60.0, clear=False), "fcp": _gap(0.0)}
    with session_scope() as s:
        assert crowning.budget_check(s, "noisy")["within"] is True


def test_fcp_has_its_own_limit(gaps):
    gaps["a"] = {"lcp": _gap(0.0), "fcp": _gap(24.0)}       # under 25: within
    with session_scope() as s:
        assert crowning.budget_check(s, "a")["within"] is True
    gaps["a"]["fcp"] = _gap(30.0)                              # over 25: over
    with session_scope() as s:
        assert [o["leg"] for o in crowning.budget_check(s, "a")["over"]] == ["fcp"]


def test_a_profile_the_field_cannot_read_is_never_refused(gaps):
    with session_scope() as s:
        assert crowning.budget_check(s, "unknown") is None
        assert crowning.budget_check(s, None) is None


def test_the_budget_is_settable_through_the_api(client):
    body = client.post("/api/settings/crown-follow",
                       json={"speed_budget": {"lcp_pct": 15, "fcp_pct": 30}}).json()
    assert body["config"]["speed_budget"] == {"enabled": True, "lcp_pct": 15.0, "fcp_pct": 30.0}
    assert client.post("/api/settings/crown-follow",
                       json={"speed_budget": {"lcp_pct": -1}}).status_code == 400
    client.post("/api/settings/crown-follow", json={"speed_budget": dict(crowning.DEFAULT_SPEED_BUDGET)})
