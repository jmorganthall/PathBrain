"""Edge in a container of its own (`edge_container`), and what being on trial means: it is never
picked, only a forced test uses it, and its loads reach no profile."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from pathbrain import desktop, edge_container, field_ingest, lab, lab_arrivals, lab_loads
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabConfig, LabRecord
from pathbrain.models import LabSample, PcKey, Run, RunStatus

ORIGIN = {"Origin": sorted(field_ingest.allowed_origins())[0]}
MANIFEST = json.loads((edge_container.EXTENSION / "manifest.json").read_text())


@pytest.fixture(autouse=True)
def _fresh(client):
    def clean():
        desktop.reset()
        with session_scope() as s:
            s.query(PcKey).delete()
            s.query(LabSample).delete()
    clean()
    yield
    clean()


def _connect(client, device, **more):
    got = client.post("/api/lab/connect", json={"device": device, **more}, headers=ORIGIN)
    assert got.status_code == 200, got.text
    return {"Authorization": f"Bearer {got.json()['token']}"}


def _check_in(client, auth, device):
    return client.get("/api/lab/window", headers=auth,
                      params={"device": device, "idle": "idle", "can_force": True, "can_report": True}).json()


def test_a_device_on_trial_is_never_picked_but_can_be_forced(client):
    auth = _connect(client, "NAS Edge", trial=True)
    assert _check_in(client, auth, "NAS Edge")["report_due"] is False
    cfg = LabConfig(enabled=True)
    assert desktop.next_up() is None and desktop.next_up("NAS Edge") is None
    assert desktop.next_in_hours(None, 0) is None
    assert desktop.give_turn(1, cfg) == "not_ready"
    assert desktop.status(cfg, token_set=True).check_in is None
    row = next(d for d in client.get("/api/devices").json()["devices"] if d["name"] == "NAS Edge")
    assert (row["trial"], row["state"], row["joins_next_test"]) == (True, "ready", False)
    from pathbrain import forced_test
    assert forced_test.refusal("NAS Edge", cfg) is None

    _check_in(client, _connect(client, "PC"), "PC")
    assert desktop.next_up().device == "PC"


def test_its_loads_reach_no_profile(client):
    now = datetime.now(timezone.utc)
    rec = LabRecord(v=2, host="reddit.com", recorded_at=now.isoformat(), fcp_ms=500, lcp_ms=900)
    with session_scope() as s:
        # Even in a run the head-to-heads read, so a wrong status can't let one in.
        run = Run(status=RunStatus.COMPLETE, started_at=now - timedelta(minutes=1), finished_at=now + timedelta(minutes=1),
                  settings_fingerprint="trial-fp")
        s.add(run)
        s.flush()
        run_id = run.id
    auth = {d: _connect(client, d, trial=d == "NAS Edge") for d in ("PC", "NAS Edge")}
    for device, headers in auth.items():
        got = client.post("/api/lab/samples", headers=headers,
                          json={"window_id": run_id, "device": device, "records": [rec.model_dump(mode="json")]})
        assert got.status_code == 200, got.text
    with session_scope() as s:
        assert [r.loads for r in lab.summary(s).rows if r.fingerprint == "trial-fp"] == [1]
        assert [len(r.loads) for r in lab_loads.every_load(s, "largest_paint").rows if r.fingerprint == "trial-fp"] == [1]
        s.query(LabSample).filter(LabSample.device == "PC").delete()
        assert lab.window_readings(s, {"trial-fp"}) == []
        [shown] = lab_arrivals.latest(s, token_set=True).arrivals
        assert (shown.device, shown.state, shown.reason) == ("NAS Edge", "left_out", lab_arrivals.ON_TRIAL)
        s.query(LabSample).delete()
        s.query(Run).filter(Run.id == run_id).delete()


def test_it_names_itself_as_pathbrains_own_extension():
    assert f"chrome-extension://{edge_container.extension_id(MANIFEST)}" in field_ingest.allowed_origins()


def test_its_extension_is_connected_before_the_extension_itself_runs(tmp_path):
    edge_container.prepare_extension("http://pathbrain:8000", "the-key", MANIFEST, tmp_path / "x")
    manifest = json.loads((tmp_path / "x/manifest.json").read_text())
    # One pattern for both schemes: the browser answers "no" to `*://site/*` when it was
    # granted http and https apart, and then no page is ever timed.
    assert manifest["host_permissions"] == ["*://*/*"]
    assert manifest["key"] == MANIFEST["key"] and manifest["version"] == MANIFEST["version"]
    worker = (tmp_path / "x" / manifest["background"]["service_worker"]).read_text()
    assert '"token": "the-key"' in worker and worker.rstrip().endswith('importScripts("background.js");')
    assert (tmp_path / "x/background.js").exists() and not (tmp_path / "x/test").exists()


def test_the_newest_edge_is_by_number_not_by_spelling():
    def block(name, version):
        return f"Package: {name}\nVersion: {version}\nFilename: pool/{version}.deb\nSHA256: {version}-sum\n"
    index = "\n".join([block("microsoft-edge-stable", "99.0.1.9-1"), block("microsoft-edge-stable", "159.0.4402.72-1"),
                       block("microsoft-edge-stable", "159.0.4402.8-1"), block("microsoft-edge-dev", "161.0.1.1-1")])
    assert edge_container.newest(index) == ("159.0.4402.72-1", "pool/159.0.4402.72-1.deb", "159.0.4402.72-1-sum")
