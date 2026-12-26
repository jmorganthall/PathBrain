"""The record the extension builds is the record the lab accepts, field for field."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import SecretStr

from pathbrain.config import get_settings
from pathbrain.database import session_scope
from pathbrain.models import LabSample, Run, RunStatus

TOKEN = "lab-contract-token-91ab"


def test_what_the_extension_really_sends_is_accepted_and_kept(client, monkeypatch):
    """Built by the extension's own code. The server's model once named the blocking time
    differently and forbade extra fields, so every real round was refused with a 422."""
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    lib = Path(__file__).resolve().parents[2] / "extension" / "lib"
    script = f"""
      const R = require({json.dumps(str(lib / "record.js"))}), F = require({json.dumps(str(lib / "fill.js"))}),
        L = require({json.dumps(str(lib / "lab.js"))});
      const fill = F.summarize([{{t: 50, looks: [0, 0]}}, {{t: 150, looks: [4, 0]}}, {{t: 950, looks: [4, 5]}}], "left", 2);
      const record = R.buildRecord({{url: "https://www.reddit.com/r/x", recordedAt: 5000, startedAt: 1000,
        navigation: {{type: "navigate", responseStart: 80, responseEnd: 90, loadEventEnd: 700}}, fcp: 100, lcp: 300,
        longTasks: [{{startTime: 10, duration: 80}}], resources: [{{responseEnd: 400, transferSize: 7}}], fill}}, ["reddit.com"]);
      const asked = {{site: "reddit.com", at: 1000, loaded: true, offline: false, cpu: 5}};
      const good = L.outcome({{...asked, page: {{status: 200, frame_ms: 17}}, sent: [{{record, hidden: false}}]}});
      const missing = L.outcome({{...asked, page: null, sent: []}});
      if (missing.record.v !== R.RECORD_VERSION) throw new Error("two record versions in one round");
      process.stdout.write(JSON.stringify([good.record, missing.record]));
    """
    rec, missing = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))
    with session_scope() as s:
        run = Run(label="lab", status=RunStatus.RUNNING, settings_fingerprint="fp-a",
                  started_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        s.add(run)
        s.commit()
        rid = run.id
    r = client.post("/api/lab/samples", headers={"Authorization": f"Bearer {TOKEN}"}, json={"window_id": rid, "records": [rec, missing]})
    assert r.status_code == 200, r.text
    with session_scope() as s:
        kept, no_page = [r.record for r in s.query(LabSample).filter_by(run_id=rid).order_by(LabSample.id)]
        assert no_page.flags == ["no_page"]
        assert kept.long_tasks.blocking_ms == 30
        assert kept.model_dump(mode="json") == rec
