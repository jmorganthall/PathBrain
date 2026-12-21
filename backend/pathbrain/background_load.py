"""Background load: a fixed, ordinary household mix that runs while a benchmark measures.

Why it exists: every PathBrain test so far ran on an empty link (overnight, nothing else
online). fq_codel's settings (quantum, target, interval, limit) only act when a queue forms,
and on an empty link no queue forms, so the profiles measured within noise of each other.
What a person feels in the day is a page loading *while something else is using the line*.
This module makes that "something else", the same for every profile, so a match measures
the shaper instead of the hour.

The mix (``DEFAULT_SPEC``) is three flows through the shaper:

- **stream:** one paced download, like a 4K video playing on the TV (~25 Mbps).
- **down_burst:** a full-speed download every so often, like an app or game update.
- **up_burst:** a full-speed upload every so often, like a phone backing up photos.
- **probe:** a tiny request once a second over a kept-open connection. Its round trip is
  the latency under load, one of the head-to-head metrics (`lab.head_to_head`).

The bursts matter more than the stream: a paced stream far below the pipe rate never builds
a queue, but a full-speed burst does, for a moment, in each direction. That moment is where
quantum and target change what a page load in another flow sees.

Rules this follows (CLAUDE.md):

- It never fails a run. Every error is caught and written into the report.
- It emits raw only: what it asked for and what it got (events, byte samples). Whether a run
  was loaded enough to count is :func:`condition_of`, read from the raw.
- Off by default (``config["background_load"]["enabled"]``). It touches no firewall.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone

from .domain.background_load import BurstSpec, LoadEvent, LoadReport, LoadSpec
from .logging_config import get_logger

log = get_logger("background_load")

#: The recipe's defaults are ``LoadSpec``'s (`domain.background_load`). Changing any part of
#: the recipe changes :func:`recipe_id`, so runs under the old recipe and the new one are
#: never pooled (a methodology that declares a condition quarantines the other).
DEFAULT_SPEC = LoadSpec()

#: A run counts as loaded only if the stream averaged at least this share of its target
#: and no more than ``MAX_BURST_ERROR_SHARE`` of the bursts failed.
MIN_STREAM_SHARE = 0.8
MAX_BURST_ERROR_SHARE = 0.2

_CHUNK = 64 * 1024


def resolve_spec(section: dict | LoadSpec | None) -> LoadSpec:
    """The config section over the defaults. Each component has its own defaults, so a
    partial ``stream`` override keeps the rest of the stream's defaults."""
    if isinstance(section, LoadSpec):
        return section
    return LoadSpec.model_validate(section or {})


def recipe_id(spec: LoadSpec) -> str:
    """A short stable id for the mix itself (URLs, rates, sizes, periods)."""
    blob = json.dumps(spec.recipe().model_dump(mode="json"), sort_keys=True,
                      separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:8]


def condition_of(report: LoadReport | None) -> str | None:
    """The condition a run was measured under, read from its raw report.

    ``None`` means an idle link (no load asked for). ``"load:<id>"`` means the mix ran as
    asked for the whole measurement. ``"load:<id>:undelivered"`` means it was asked for but
    fell short (an endpoint down, the stream starved), which is neither idle nor loaded, so
    a methodology that declares either one quarantines it.
    """
    if report is None or not report.enabled:
        return None
    rid = report.recipe_id or "unknown"
    return f"load:{rid}" if report.delivered else f"load:{rid}:undelivered"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class BackgroundLoad:
    """Run the mix on daemon threads between :meth:`start` and :meth:`stop`.

    ``client_factory`` exists for tests (a local server); production uses ``httpx.Client``.
    """

    def __init__(self, section: dict | LoadSpec | None, client_factory=None):
        self.spec = resolve_spec(section)
        self.enabled = self.spec.enabled
        self._client_factory = client_factory
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._t0 = 0.0
        self._started_at: str | None = None
        self._events: list[LoadEvent] = []
        self._stream_bytes = 0
        self._samples: list[tuple[float, int]] = []
        self._probe_ms: list[tuple[float, float]] = []
        self._probe_failures = 0
        self._report: LoadReport | None = None

    # ── lifecycle ────────────────────────────────────────────────────────────

    def start(self) -> "BackgroundLoad":
        if not self.enabled or self._threads:
            return self
        self._t0 = time.monotonic()
        self._started_at = _now_iso()
        targets = [self._stream_loop, self._sampler_loop, self._probe_loop,
                   lambda: self._burst_loop("down_burst", self.spec.down_burst),
                   lambda: self._burst_loop("up_burst", self.spec.up_burst)]
        for fn in targets:
            t = threading.Thread(target=self._guarded(fn), daemon=True, name="background-load")
            t.start()
            self._threads.append(t)
        log.info("Background load started (recipe %s)", recipe_id(self.spec))
        if self.spec.warmup_s > 0:
            time.sleep(self.spec.warmup_s)
        return self

    def stop(self) -> LoadReport:
        """Stop every flow and return the raw report. Idempotent; never raises."""
        if self._report is not None:
            return self._report
        if not self.enabled:
            self._report = LoadReport(enabled=False)
            return self._report
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)
        duration = round(time.monotonic() - self._t0, 3) if self._t0 else 0.0
        with self._lock:
            events = list(self._events)
            samples = list(self._samples)
            stream_bytes = self._stream_bytes
            probe_ms = list(self._probe_ms)
            probe_failures = self._probe_failures
        report = LoadReport(
            enabled=True,
            recipe_id=recipe_id(self.spec),
            recipe=self.spec.recipe(),
            started_at=self._started_at,
            duration_s=duration,
            stream_bytes=stream_bytes,
            events=events,
            stream_samples=samples,
            probe_ms=probe_ms,
            probe_failures=probe_failures,
        )
        delivered, shortfall, mbps = _delivery(self.spec, report)
        report = report.model_copy(update={"delivered": delivered, "shortfall": shortfall,
                                           "stream_mbps": mbps})
        self._report = report
        log.info("Background load stopped: delivered=%s stream=%.1f Mbps", delivered, mbps)
        return report

    def __enter__(self) -> "BackgroundLoad":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ── flows ────────────────────────────────────────────────────────────────

    def _client(self):
        if self._client_factory is not None:
            return self._client_factory()
        import httpx

        return httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0), follow_redirects=True)

    def _t(self) -> float:
        return round(time.monotonic() - self._t0, 3)

    def _record(self, event: LoadEvent) -> None:
        with self._lock:
            self._events.append(event)

    def _guarded(self, fn):
        def run():
            try:
                fn()
            except Exception:  # noqa: BLE001 — load must never take a run down
                log.warning("Background load flow crashed", exc_info=True)
                self._record(LoadEvent(kind="crash", t=self._t()))
        return run

    def _stream_loop(self) -> None:
        url, mbps = self.spec.stream.url, float(self.spec.stream.mbps)
        if not url or mbps <= 0:
            return
        bytes_per_s = mbps * 1_000_000 / 8
        with self._client() as client:
            while not self._stop.is_set():
                start, got, error = self._t(), 0, None
                paced_from = time.monotonic()
                try:
                    with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        for chunk in resp.iter_bytes(_CHUNK):
                            got += len(chunk)
                            with self._lock:
                                self._stream_bytes += len(chunk)
                            # Pace: sleep until this many bytes "should" have arrived.
                            ahead = got / bytes_per_s - (time.monotonic() - paced_from)
                            if ahead > 0 and self._stop.wait(ahead):
                                break
                            if self._stop.is_set():
                                break
                except Exception as exc:  # noqa: BLE001
                    error = f"{type(exc).__name__}: {exc}"[:200]
                self._record(LoadEvent(kind="stream", t=start, end=self._t(), bytes=got,
                                       error=error))
                if error and self._stop.wait(2):
                    break

    def _burst_loop(self, kind: str, spec: BurstSpec) -> None:
        url, every = spec.url, float(spec.every_s)
        if not url or every <= 0:
            return
        payload = os.urandom(int(spec.bytes)) if kind == "up_burst" else None
        with self._client() as client:
            next_at = 0.0
            while not self._stop.is_set():
                wait = next_at - (time.monotonic() - self._t0)
                if wait > 0 and self._stop.wait(wait):
                    break
                next_at = (time.monotonic() - self._t0) + every
                start, got, error = self._t(), 0, None
                try:
                    if payload is not None:
                        resp = client.post(url, content=payload)
                        resp.raise_for_status()
                        got = len(payload)
                    else:
                        with client.stream("GET", url) as resp:
                            resp.raise_for_status()
                            for chunk in resp.iter_bytes(_CHUNK):
                                got += len(chunk)
                                if self._stop.is_set():
                                    break
                except Exception as exc:  # noqa: BLE001
                    error = f"{type(exc).__name__}: {exc}"[:200]
                self._record(LoadEvent(kind=kind, t=start, end=self._t(), bytes=got,
                                       error=error))

    def _probe_loop(self) -> None:
        url, every = self.spec.probe.url, float(self.spec.probe.every_s)
        if not url or every <= 0:
            return
        with self._client() as client:
            while not self._stop.wait(every):
                t, started = self._t(), time.perf_counter()
                try:
                    client.request("GET", url).raise_for_status()
                    ms = round((time.perf_counter() - started) * 1000, 2)
                    with self._lock:
                        self._probe_ms.append((t, ms))
                except Exception:  # noqa: BLE001 — a lost probe is counted, never raised
                    with self._lock:
                        self._probe_failures += 1

    def _sampler_loop(self) -> None:
        while not self._stop.wait(1.0):
            with self._lock:
                self._samples.append((self._t(), self._stream_bytes))


def _delivery(spec: LoadSpec, report: LoadReport) -> tuple[bool, list[str], float]:
    """Was the mix delivered as asked? ``(delivered, shortfall, stream_mbps)``; pure, reads
    the raw report."""
    duration = report.duration_s
    measured = max(duration - spec.warmup_s, 0.0)
    stream_mbps = (report.stream_bytes * 8 / 1_000_000 / duration) if duration else 0.0
    reasons: list[str] = []
    if spec.stream.url and spec.stream.mbps > 0 and stream_mbps < MIN_STREAM_SHARE * spec.stream.mbps:
        reasons.append("stream_starved")
    for kind in ("down_burst", "up_burst"):
        part: BurstSpec = getattr(spec, kind)
        if not part.url:
            continue
        bursts = [e for e in report.events if e.kind == kind]
        failed = [e for e in bursts if e.error]
        if measured >= part.every_s and not bursts:
            reasons.append(f"{kind}_missing")
        elif bursts and len(failed) / len(bursts) > MAX_BURST_ERROR_SHARE:
            reasons.append(f"{kind}_failed")
    probes = len(report.probe_ms) + report.probe_failures
    if spec.probe.url and probes and report.probe_failures / probes > MAX_BURST_ERROR_SHARE:
        reasons.append("probe_failed")
    if any(e.kind == "crash" for e in report.events):
        reasons.append("crash")
    return not reasons, reasons, round(stream_mbps, 2)
