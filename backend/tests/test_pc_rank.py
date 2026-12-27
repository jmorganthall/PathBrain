"""PathBrain picks the test PC itself (`pc_rank`, `desktop._pick`): the best free one, any other
when it isn't free, and never two machines inside one back-to-back pair."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import coordinator, desktop, pc_links, pc_rank
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabConfig, LabTurn
from pathbrain.models import LabSample, PcLinkSetting, PcReport, Run, RunStatus

AUTH = {"Authorization": "Bearer pc-rank-token"}
GB = 1024 ** 3


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr("pc-rank-token"))

    def clean(on):
        desktop.reset()
        pc_rank.reset()
        with session_scope() as s:
            s.query(PcReport).delete()
            s.query(PcLinkSetting).delete()
            s.query(LabSample).delete()
            save_config(s, {"lab": {"enabled": on, "device": None}})
    clean(True)
    yield
    clean(False)


def _report(client, device, *, cores=8, gb=16, speed=1.0, jumpy=0.0, mbps=1000, check=pc_rank.CHECK):
    ms = 16 * 1024 * 1024 * 8 / 1000 / mbps
    body = {"device": device, "check": check, "cpu": f"{device} CPU", "cores": cores, "memory_bytes": gb * GB,
            "speed": [speed * pc_rank.TYPICAL_SPEED], "request_ms": [1.0] * 20 + [1.0 + jumpy] * 10,
            "download_bytes": 16 * 1024 * 1024, "download_ms": ms}
    assert client.post("/api/lab/machine", headers=AUTH, json=body).status_code == 204


def _ask(client, device, idle="idle", **more):
    return client.get("/api/lab/window", headers=AUTH, params={"device": device, "idle": idle, **more}).json()


def _measured(device, run_id, forced=False):
    desktop._turn = LabTurn(run_id=run_id, device=device, forced=forced)
    desktop.round_stored(run_id, 5, 5, device)
    desktop._turn = None


def _next():
    return desktop.next_up().device


def test_the_best_pc_wins_over_the_one_that_measured_last(client):
    for d in ("BIG", "LAPTOP"):
        _ask(client, d)
    for run in (1, 2):
        _measured("LAPTOP", run)
    assert _next() == "LAPTOP", "with no reports, results keep coming from one machine, as before"
    _report(client, "LAPTOP", speed=1.2)
    _report(client, "BIG", cores=24, gb=80)
    assert _next() == "BIG"
    _ask(client, "BIG", "active")
    assert _next() == "LAPTOP", "whatever is free, when the best isn't"
    pcs = {d["name"]: d["rank"] for d in client.get("/api/devices").json()["devices"]}
    assert (pcs["BIG"]["place"], pcs["LAPTOP"]["place"], pcs["BIG"]["of"]) == (1, 2, 2)
    assert "24 cores" in pcs["BIG"]["why"] and "80 GB memory" in pcs["BIG"]["why"]


def test_a_pair_is_finished_on_the_pc_that_started_it(client):
    for d in ("BIG", "LAPTOP"):
        _ask(client, d)
    _report(client, "BIG", cores=24, gb=80)
    _report(client, "LAPTOP")
    _measured("LAPTOP", 1)  # BIG was in use then; it is free now
    assert _next() == "LAPTOP"
    _measured("LAPTOP", 2)
    assert _next() == "BIG", "the pair is whole, so the better PC takes over"
    _measured("BIG", 3)
    _ask(client, "BIG", "active")
    assert _next() == "LAPTOP", "it can't finish the pair, so the session goes on without it"
    _measured("LAPTOP", 4, forced=True)
    _ask(client, "BIG")
    assert _next() == "BIG", "a forced round is no part of any pair"
    desktop._half.at -= timedelta(hours=1)
    assert desktop._owed(datetime.now(timezone.utc)) is None, "too old to be completed"


def test_alike_pcs_do_not_trade_places(client):
    for d in ("A", "B"):
        _ask(client, d)
    _report(client, "A", speed=1.05)
    _report(client, "B")
    for run in (1, 2):
        _measured("B", run)
    assert _next() == "B"


def test_a_jumpy_or_slow_connection_costs_places(client):
    _report(client, "WIRED")
    _report(client, "JUMPY", jumpy=12.0)
    _report(client, "SLOW", mbps=200)
    with session_scope() as s:
        ranks = {r.device: r for r in pc_rank.ranks(s)}
    assert ranks["WIRED"].place == 1 and ranks["JUMPY"].score < 60 and ranks["SLOW"].score < 60


def test_an_older_speed_check_is_not_compared(client):
    _report(client, "OLD", check=pc_rank.CHECK + 1)
    with session_scope() as s:
        assert pc_rank.ranks(s) == []


def test_a_ranking_survives_a_restart(client):
    _report(client, "BIG", cores=24, gb=80)
    _report(client, "A")
    desktop.reset()
    pc_rank.reset()
    _ask(client, "A")
    _ask(client, "BIG")
    assert _next() == "BIG"


def test_a_report_is_asked_for_only_when_it_disturbs_nothing(client):
    assert _ask(client, "A")["report_due"] is False, "an older extension can't"
    assert _ask(client, "A", "active", can_report=True)["report_due"] is False
    with coordinator.hold("a test"):
        assert _ask(client, "A", can_report=True)["report_due"] is False
    assert _ask(client, "A", can_report=True)["report_due"] is True
    assert _ask(client, "B", can_report=True)["report_due"] is False, "one PC at a time"
    _report(client, "A")
    cfg = LabConfig(enabled=True)
    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    assert pc_rank.due("A", "idle", True, cfg, later) is False
    assert pc_rank.due("A", "idle", True, cfg, later + pc_rank.REPORT_EVERY) is True


def test_the_connection_check_needs_the_token(client):
    for path in ("ping", "download"):
        assert client.get(f"/api/lab/{path}").status_code in (401, 403)
    assert client.get("/api/lab/ping", headers=AUTH).status_code == 204
    assert len(client.get("/api/lab/download", headers=AUTH).content) == pc_rank.DOWNLOAD_BYTES


def test_loads_show_as_they_finish_and_a_stopped_round_stores_nothing(client):
    rec = {"v": 1, "host": "wikipedia.org", "recorded_at": "2026-12-26T00:00:00Z", "fcp_ms": 100}
    with session_scope() as s:
        run = Run(label="live", status=RunStatus.RUNNING, settings_fingerprint="fp", started_at=datetime.now(timezone.utc))
        s.add(run)
        s.commit()
        rid = run.id

    def send(run_id, device="A", path="load"):
        assert client.post(f"/api/lab/{path}", headers=AUTH, json={
            "window_id": run_id, "device": device, "records": [rec]}).status_code in (200, 204)

    def shown():
        return [(a["id"], a["live"], a["state"]) for a in client.get("/api/lab/arrivals").json()["arrivals"]]

    _ask(client, "A")
    seen = []

    def stopped():
        if not seen:
            send(rid)
            send(rid + 1)  # another run's
            send(rid, "B")  # another PC's
        seen.append(shown())
        return len(seen) > 1

    assert desktop.give_turn(rid, LabConfig(enabled=True), stopped=stopped, poll_s=0.01) == "stopped"
    assert [x[1:] for x in seen[0]] == [(True, "waiting")]
    assert shown() == [], "a round that stopped part-way leaves nothing behind"

    def finished():
        send(rid)
        seen.append(shown())
        send(rid, path="samples")
        assert len(shown()) == 1, "not once as going and once as stored"
        return False

    assert desktop.give_turn(rid, LabConfig(enabled=True), stopped=finished, poll_s=0.01) == "measured"
    assert [(i, live) for i, live, _state in shown()] == [(seen[-1][0][0], False)], "the same load, once"
    with session_scope() as s:
        s.get_one(Run, rid).status = RunStatus.FAILED


def _set(client, device, link):
    assert client.put("/api/devices/link", json={"device": device, "link": link}).status_code == 204


def test_a_pc_on_wifi_measures_only_when_no_other_is_free(client):
    for d in ("BIG", "LAPTOP"):
        _ask(client, d)
    _report(client, "BIG", cores=24, gb=80)
    _report(client, "LAPTOP")
    _set(client, "BIG", "wifi")
    assert _next() == "LAPTOP", "a slower PC that isn't on Wi-Fi comes first"
    pcs = {d["name"]: d for d in client.get("/api/devices").json()["devices"]}
    assert (pcs["BIG"]["rank"]["place"], pcs["BIG"]["link"], pcs["LAPTOP"]["link"]) == (2, "wifi", None)
    desktop.reset()
    pc_rank.reset()
    _ask(client, "BIG")
    assert _next() == "BIG", "better than no PC at all"
    _ask(client, "LAPTOP")
    assert _next() == "LAPTOP", "what was set survives a restart"
    _set(client, "BIG", None)
    assert _next() == "BIG", "set back to not set"


def test_a_pair_is_not_finished_on_another_connection(client):
    for d in ("BIG", "LAPTOP"):
        _ask(client, d)
    _report(client, "BIG", cores=24, gb=80)
    _report(client, "LAPTOP")
    _set(client, "LAPTOP", "wired")
    _measured("LAPTOP", 1)
    assert _next() == "LAPTOP"
    _set(client, "LAPTOP", "wifi")
    assert _next() == "BIG", "the laptop was unplugged, so its half pair is dropped"


def test_the_connection_is_saved_with_each_load(client):
    with session_scope() as s:
        run = Run(label="link", status=RunStatus.FAILED, settings_fingerprint="fp")
        s.add(run)
        s.commit()
        rid = run.id
    for i, link in enumerate((None, "wired", "wifi")):
        rec = {"v": 1, "host": "wikipedia.org", "recorded_at": f"2026-12-26T00:00:0{i}Z", "fcp_ms": 100}
        _set(client, "A", link)
        client.post("/api/lab/samples", headers=AUTH, json={"window_id": rid, "device": "A", "records": [rec]})
    with session_scope() as s:
        assert [x.link for x in s.query(LabSample).order_by(LabSample.id)] == [None, "wired", "wifi"]


def test_the_connection_is_suggested_never_set(client):
    _report(client, "STEADY", jumpy=0.5)
    _report(client, "JUMPY", jumpy=12.0)
    _report(client, "BETWEEN", jumpy=2.5)
    pcs = {d.device: d.looks for d in pc_rank._ranks}
    assert pcs == {"STEADY": "wired", "JUMPY": "wifi", "BETWEEN": None}
    with session_scope() as s:
        assert pc_links.current(s) == {}
