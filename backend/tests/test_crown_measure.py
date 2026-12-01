"""The crown card's crown-measure pick: what the overnight ring scores head to head.

The ring stays the judge under either measure and a win is still a win. Picking "fastest on
paper" publishes the current methodology with its Overall set to FCP and LCP alone, as a
version of its own (a new scale, so runs re-grade); picking "speed plus smoothness" returns to
the version without it. The SQM-off switch composes with it in one order."""
from __future__ import annotations

import pytest

from pathbrain import methodology
from pathbrain.config_store import get_config, save_config
from pathbrain.database import session_scope
from pathbrain.models import Methodology

V21 = "speed-smoothness-v21"
FAST = f"{V21}+{methodology.CROWN_MEASURE_SEGMENT}"
UNSHAPED = methodology.UNSHAPED_CROWN_SEGMENT


@pytest.fixture()
def v21_current():
    with session_scope() as s:
        original = get_config(s).get("methodology_version")
        save_config(s, {"methodology_version": V21})
        methodology.ensure_current_methodology(s, get_config(s))
    yield
    with session_scope() as s:
        save_config(s, {"methodology_version": original})
        for v in (FAST, f"{V21}+{UNSHAPED}", f"{FAST}+{UNSHAPED}"):
            row = s.get(Methodology, v)
            if row is not None:
                s.delete(row)
        methodology.ensure_current_methodology(s, get_config(s))


@pytest.fixture()
def no_jobs(monkeypatch):
    from pathbrain.api import routes_methodology

    started = []
    monkeypatch.setattr(routes_methodology.jobs, "start", lambda *a, **k: started.append(a) or "job-1")
    return started


def _current(s):
    row = methodology.ensure_current_methodology(s, get_config(s))
    return row.version, methodology.overall_metrics(row.definition or {})[0], row.definition["judgement"]


def test_fastest_on_paper_makes_the_ring_score_fcp_and_lcp(client, v21_current, no_jobs):
    with session_scope() as s:
        _, base_metrics, base_judgement = _current(s)
    assert base_metrics == ["fcp", "lcp", "cadence_cov"]

    r = client.post("/api/methodologies/crown-measure", json={"measure": "fastest_on_paper"}).json()
    assert (r["changed"], r["version"], r["crown_measure"], r["job_id"]) == (True, FAST, "fastest_on_paper", "job-1")
    with session_scope() as s:
        version, metrics, judgement = _current(s)
    assert version == FAST and metrics == ["fcp", "lcp"]
    # The ring still decides, a win is a win: the judgement block is carried over unchanged.
    assert judgement == base_judgement and judgement["crowned_by"] == "ring"
    # A different Overall is a different scale: rounds are re-read, never added across.
    assert not methodology.same_scale(FAST, V21)
    j = client.get("/api/settings/crown-follow").json()["config"]["judgement"]
    assert (j["version"], j["crown_measure"]) == (FAST, "fastest_on_paper")
    # Picking it again changes nothing and starts no re-grade.
    assert client.post("/api/methodologies/crown-measure", json={"measure": "fastest_on_paper"}).json()["changed"] is False
    assert len(no_jobs) == 1


def test_speed_plus_smoothness_returns_to_the_base_overall(client, v21_current, no_jobs):
    client.post("/api/methodologies/crown-measure", json={"measure": "fastest_on_paper"})
    r = client.post("/api/methodologies/crown-measure", json={"measure": "speed_smoothness"}).json()
    assert (r["changed"], r["version"]) == (True, V21)
    with session_scope() as s:
        version, metrics, _ = _current(s)
    assert (version, metrics) == (V21, ["fcp", "lcp", "cadence_cov"])
    j = client.get("/api/settings/crown-follow").json()["config"]["judgement"]
    assert j["crown_measure"] == "speed_smoothness"
    assert len(no_jobs) == 2


def test_the_sqm_off_switch_composes_with_the_measure(client, v21_current, no_jobs):
    client.post("/api/methodologies/unshaped-crown", json={"allow": True})
    r = client.post("/api/methodologies/crown-measure", json={"measure": "fastest_on_paper"}).json()
    assert r["version"] == f"{FAST}+{UNSHAPED}"
    with session_scope() as s:
        judged = methodology.current_judgement(s)
    assert judged.allow_unshaped_crown is True
    assert methodology.same_scale(f"{FAST}+{UNSHAPED}", FAST)
    # Flipping SQM off back keeps the measure; flipping the measure back keeps SQM off.
    assert client.post("/api/methodologies/unshaped-crown", json={"allow": False}).json()["version"] == FAST
    client.post("/api/methodologies/unshaped-crown", json={"allow": True})
    r = client.post("/api/methodologies/crown-measure", json={"measure": "speed_smoothness"}).json()
    assert r["version"] == f"{V21}+{UNSHAPED}"
    with session_scope() as s:
        _, metrics, judgement = _current(s)
    assert metrics == ["fcp", "lcp", "cadence_cov"] and judgement["allow_unshaped_crown"] is True


def test_the_pick_is_refused_without_a_judgement_block_or_for_an_unknown_measure(client):
    r = client.post("/api/methodologies/crown-measure", json={"measure": "fastest_on_paper"})
    assert r.status_code == 400 and "no judgement block" in r.json()["detail"]
    assert client.post("/api/methodologies/crown-measure", json={"measure": "math"}).status_code == 400
    assert client.post("/api/methodologies/crown-measure", json={}).status_code == 400


def test_crown_measure_reads_the_version():
    assert methodology.crown_measure(V21) == "speed_smoothness"
    assert methodology.crown_measure(FAST) == "fastest_on_paper"
    assert methodology.crown_measure(f"{FAST}+{UNSHAPED}") == "fastest_on_paper"
    assert methodology.crown_measure(None) == "speed_smoothness"
