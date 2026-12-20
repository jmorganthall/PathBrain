"""Background load (`background_load`): a fixed household mix that runs while a benchmark
measures, records what it delivered as raw, never fails a run, and gates comparability only
for a methodology that declares a load condition."""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from pathbrain import background_load as BL
from pathbrain import runner, settings_profile
from pathbrain.database import session_scope
from pathbrain.methodology import CONDITION_MARKER, comparability
from pathbrain.models import Run, RunStatus
from pathbrain.runner import create_run, execute_run

from tests.test_integrity import _CountingPlugin


class _Handler(BaseHTTPRequestHandler):
    uploads: list[int] = []

    def log_message(self, *_a):  # quiet
        pass

    def do_GET(self):  # noqa: N802
        q = parse_qs(urlparse(self.path).query)
        if urlparse(self.path).path == "/fail":
            self.send_response(503)
            self.end_headers()
            return
        n = int(q.get("bytes", ["100000"])[0])
        self.send_response(200)
        self.send_header("Content-Length", str(n))
        self.end_headers()
        block = b"x" * 65536
        sent = 0
        try:
            while sent < n:
                part = block[: min(len(block), n - sent)]
                self.wfile.write(part)
                sent += len(part)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        _Handler.uploads.append(n)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture()
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _spec(base: str, **over) -> dict:
    spec = {
        "enabled": True,
        "warmup_s": 0,
        "stream": {"url": f"{base}/down?bytes=500000000", "mbps": 40},
        "down_burst": {"url": f"{base}/down?bytes=2000000", "every_s": 0.5},
        "up_burst": {"url": f"{base}/up", "bytes": 200000, "every_s": 0.5},
        "probe": {"url": f"{base}/down?bytes=0", "every_s": 0.2},
    }
    spec.update(over)
    return spec


def test_disabled_is_a_no_op_and_reports_idle():
    load = BL.BackgroundLoad({"enabled": False}).start()
    assert load.stop().enabled is False
    assert BL.condition_of(load.stop()) is None
    assert BL.condition_of(None) is None


def test_the_mix_runs_paces_the_stream_and_stops_promptly(server):
    load = BL.BackgroundLoad(_spec(server)).start()
    time.sleep(2.2)
    t0 = time.monotonic()
    report = load.stop()
    assert time.monotonic() - t0 < 3, "stop must not hang on a flow"
    kinds = {e.kind for e in report.events}
    assert {"down_burst", "up_burst"} <= kinds
    # Paced to ~40 Mbps, not the loopback's line rate.
    assert 25 < report.stream_mbps < 60, report.stream_mbps
    assert report.delivered is True, report.shortfall
    assert BL.condition_of(report) == f"load:{BL.recipe_id(load.spec)}"
    assert report.stream_samples, "per-second samples are kept as raw"
    assert len(report.probe_ms) >= 5 and report.probe_failures == 0, "latency under load is probed"
    assert load.stop() is report  # idempotent


def test_a_dead_endpoint_is_recorded_never_raised(server):
    spec = _spec(server, down_burst={"url": f"{server}/fail", "every_s": 0.3})
    load = BL.BackgroundLoad(spec).start()
    time.sleep(1.2)
    report = load.stop()
    assert report.delivered is False
    assert "down_burst_failed" in report.shortfall
    assert BL.condition_of(report).endswith(":undelivered")


def test_recipe_id_moves_with_the_recipe_only():
    a = BL.resolve_spec({"enabled": True})
    b = BL.resolve_spec({"enabled": True, "warmup_s": 9})
    c = BL.resolve_spec({"enabled": True, "stream": {"mbps": 50}})
    assert BL.recipe_id(a) == BL.recipe_id(b)
    assert BL.recipe_id(a) != BL.recipe_id(c)
    # A partial override keeps the rest of the component's defaults.
    assert c.stream.url == BL.DEFAULT_SPEC.stream.url


def test_comparability_gates_only_a_version_that_declares_a_condition():
    definition = {"metrics": [{"key": "fcp", "axis": "speed"}]}
    values = {"fcp": 100.0}
    # No declared condition: every run is admitted, loaded or idle, as before.
    assert comparability(definition, values, condition=None)[0] == "exact"
    assert comparability(definition, values, condition="load:abc")[0] == "exact"
    loaded = {**definition, "condition": "load:abc"}
    assert comparability(loaded, values, condition="load:abc")[0] == "exact"
    for other in (None, "load:def", "load:abc:undelivered"):
        tag, tokens = comparability(loaded, values, condition=other)
        assert tag == "incomparable" and CONDITION_MARKER in tokens


def test_a_run_carries_the_load_it_ran_under(monkeypatch, server):
    plugin = _CountingPlugin("light")
    monkeypatch.setattr(runner, "iter_plugins", lambda: [plugin])
    monkeypatch.setattr(settings_profile, "fingerprint", lambda _norm: "stable-fp")
    rid = create_run(label="loaded", iterations=1,
                     config_overrides={"background_load": _spec(server)})
    execute_run(rid)
    with session_scope() as s:
        run = s.get(Run, rid)
        assert run.status == RunStatus.COMPLETE, run.error
        # Read back through the typed column: the report, not a bare dict.
        assert run.background_load.enabled is True
        assert run.background_load.recipe_id == BL.recipe_id(BL.resolve_spec(_spec(server)))


def test_an_idle_run_stores_no_load(monkeypatch):
    plugin = _CountingPlugin("light")
    monkeypatch.setattr(runner, "iter_plugins", lambda: [plugin])
    monkeypatch.setattr(settings_profile, "fingerprint", lambda _norm: "stable-fp")
    rid = create_run(label="idle", iterations=1)
    execute_run(rid)
    with session_scope() as s:
        run = s.get(Run, rid)
        assert run.status == RunStatus.COMPLETE, run.error
        assert run.background_load is None
