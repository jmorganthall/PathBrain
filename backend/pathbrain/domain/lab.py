"""The desktop lab's shapes (`pathbrain.lab`): the test window PathBrain offers, one page
load the extension measured there, and the per-profile summary."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.types import JSON, TypeDecorator


class LabConfig(BaseModel):
    """The ``lab`` config section. ``sites`` must also be on the extension's site list on
    the desktop; ``max_window_minutes`` keeps a wedged run from holding a window open."""

    enabled: bool = False
    sites: list[str] = Field(default_factory=lambda: [
        "wikipedia.org", "news.google.com", "reddit.com", "youtube.com", "slickdeals.net"])
    loads_per_site: int = 2
    max_window_minutes: float = 30


class LongTasks(BaseModel):
    """The extension's long-task summary for a page's first ``window_ms``."""

    model_config = ConfigDict(extra="forbid")
    count: int = 0
    total_ms: float = 0
    tbt_ms: float = 0
    window_ms: float = 0


class LabRecord(BaseModel):
    """One page load, exactly the extension's record shape (``extension/lib/record.js``):
    hostname only, timings in ms. A timing is None when the page never produced it
    (unmeasurable is absent, never 0)."""

    model_config = ConfigDict(extra="forbid")
    v: int
    host: str = Field(max_length=253, pattern=r"^[a-z0-9.-]+$")
    recorded_at: str
    nav_type: Optional[str] = None
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    long_tasks: Optional[LongTasks] = None
    hidden_before_paint: bool = False


class LabWindow(BaseModel):
    """What the extension asks every minute: is a profile live for testing right now?

    ``open`` False means nothing to measure (lab off, or no PathBrain run in progress).
    When open, ``window_id`` is the PathBrain run whose profile is live; samples posted for
    it count only if that run completes with the same profile (the runner fails a run whose
    firewall moved)."""

    open: bool
    window_id: Optional[int] = None  # None means no window is open
    fingerprint: Optional[str] = None  # None means the run has not read the firewall yet
    sites: list[str] = Field(default_factory=list)
    loads_per_site: int = 0
    reason: str = ""


class LabBatch(BaseModel):
    """One round from the desktop: the window it measured and its page loads, in order."""

    model_config = ConfigDict(extra="forbid")
    window_id: int
    device: Optional[str] = Field(default=None, max_length=64)  # None means unnamed
    records: list[LabRecord] = Field(max_length=500)


class LabStored(BaseModel):
    stored: int
    window_id: int


class LabSummaryRow(BaseModel):
    """Median paint timings per profile and load condition, from completed runs only."""

    fingerprint: str
    condition: Optional[str] = None  # None means idle (no background load)
    windows: int
    loads: int
    fcp_ms_median: Optional[float] = None  # None means no load produced the metric
    lcp_ms_median: Optional[float] = None


class LabSummary(BaseModel):
    days: int
    status: Literal["ok"] = "ok"
    rows: list[LabSummaryRow] = Field(default_factory=list)


#: The head-to-head metrics, in the order that decides a pair: largest paint decides, first
#: paint breaks a tie, then latency under load. No blended score.
HEAD_TO_HEAD_ORDER = ("largest_paint", "first_paint", "latency_under_load")
Metric = Literal["largest_paint", "first_paint", "latency_under_load"]


class WindowReading(BaseModel):
    """One completed run's medians: the desktop's paint timings and the load's probe."""

    window_id: int
    fingerprint: str
    started_at: str
    largest_paint_ms: Optional[float] = None  # None means no load produced it
    first_paint_ms: Optional[float] = None
    latency_under_load_ms: Optional[float] = None  # None means no probe ran


class MetricTally(BaseModel):
    """Who won one metric across the pairs where both sides measured it.
    ``median_gap_ms`` is the median of (b minus a): positive means a was faster."""

    metric: Metric
    a_wins: int = 0
    b_wins: int = 0
    ties: int = 0
    median_gap_ms: Optional[float] = None  # None means no pair measured it


class PairResult(BaseModel):
    a_window: int
    b_window: int
    winner: Literal["a", "b", "tie"]
    decided_by: Optional[Metric] = None  # None means every metric tied or was missing


class HeadToHead(BaseModel):
    """Profile a against profile b, back-to-back windows paired, each metric won separately.
    The pair's winner is whoever won largest paint; a tie there falls to first paint, then
    to latency under load."""

    a: str
    b: str
    days: int
    pairs: int
    a_wins: int
    b_wins: int
    ties: int
    metrics: list[MetricTally]
    results: list[PairResult] = Field(default_factory=list)


class LabRecordJSON(TypeDecorator):
    """Stores a ``LabRecord`` as JSON and parses it back on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, LabRecord):
            value = LabRecord.model_validate(value)
        return value.model_dump(mode="json")

    def process_result_value(self, value, dialect):
        return None if value is None else LabRecord.model_validate(value)
