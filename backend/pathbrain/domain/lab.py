"""The desktop lab's shapes (`pathbrain.lab`): the test window PathBrain offers, one page
load the extension measured there, and the per-profile summary."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy.types import JSON, TypeDecorator


class LabConfig(BaseModel):
    """The ``lab`` config section. ``sites`` must also be on the extension's site list on
    the desktop; ``max_window_minutes`` keeps a wedged run from holding a window open."""

    enabled: bool = False
    sites: list[str] = Field(default_factory=lambda: [
        "wikipedia.org", "news.google.com", "reddit.com", "youtube.com", "slickdeals.net"])
    loads_per_site: int = 2
    max_window_minutes: float = 30
    #: When True, the lab's standings (the paint intersection) decide the Verdict, so
    #: Auto-apply follows them. Until a profile has ``min_windows`` and at least two profiles
    #: have data, the sitting crown is held: no switch, no fallback to the ring.
    decides_crown: bool = False
    min_windows: int = 3
    verdict_days: int = 7


class LongTasks(BaseModel):
    """The extension's long-task summary for a page's first ``window_ms``."""

    model_config = ConfigDict(extra="forbid")
    count: int = 0
    total_ms: float = 0
    #: The extension sends ``blocking_ms``; ``tbt_ms`` is what this field was called before
    #: and still parses. (It was the only name accepted, so every real upload was refused.)
    blocking_ms: float = Field(default=0, validation_alias=AliasChoices("blocking_ms", "tbt_ms"))
    window_ms: float = 0


#: What one page load says on each measure, by measure name. One it can't say is absent.
Readings = dict[str, float]


class ResourceEnds(BaseModel):
    """When each resource finished and its size: ``[end_ms, bytes]``, in time order. Bytes are
    0 where the other site doesn't share them. ``dropped`` counts ends past the record's cap."""

    model_config = ConfigDict(extra="forbid")
    items: list[tuple[float, int]] = Field(default_factory=list, max_length=400)
    dropped: int = 0


class VisualFill(BaseModel):
    """How the visible part of the page filled in (``extension/lib/fill.js``): ``[ms, share of
    the final view already in place]``, kept where the share changed, plus the last sample."""

    model_config = ConfigDict(extra="forbid")
    v: int
    cols: int
    rows: int
    points: int
    every_ms: float
    taken: int
    samples: list[tuple[float, float]] = Field(max_length=200)
    end_ms: float
    ended_by: Literal["window", "input", "left"]
    cost_ms: float = 0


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
    # Record version 2. None means the record is older, or was trimmed while it waited.
    started_at: Optional[str] = None
    response_end_ms: Optional[float] = None
    load_event_ms: Optional[float] = None
    resources: Optional[ResourceEnds] = None
    task_times: Optional[list[tuple[float, float]]] = Field(default=None, max_length=60)
    fill: Optional[VisualFill] = None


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


#: Every metric the lab measures, each won separately head to head (lower is better for all).
#: Adding one here makes every past pair re-judge with it, because pairs are read from raw.
LAB_METRICS = ("largest_paint", "first_paint", "latency_under_load", "time_to_first_byte",
               "layout_shift", "blocking_time", "long_task_time", "long_task_count")
#: A rule step that picks whoever sits closest to the fastest largest paint and the fastest
#: first paint together: each side's percent gap behind the best on each, combined as a
#: distance (sqrt(gap_lcp^2 + gap_fcp^2)); the smaller distance wins.
PAINT_INTERSECTION = "paint_intersection"
#: The rule that decides a pair: the paint intersection, then latency under load on a tie.
#: A rule is an input, not stored with the data, so changing it re-judges all history.
DEFAULT_RULE = (PAINT_INTERSECTION, "latency_under_load")
RULE_STEPS = LAB_METRICS + (PAINT_INTERSECTION,)


class WindowReading(BaseModel):
    """One completed run's median for every lab metric it measured (a metric it never
    measured is absent from ``metrics``, never 0)."""

    window_id: int
    fingerprint: str
    started_at: str
    metrics: dict[str, float] = Field(default_factory=dict)


class MetricTally(BaseModel):
    """Who won one metric across the pairs where both sides measured it.
    ``median_gap`` is the median of (b minus a): positive means a was better."""

    metric: str
    a_wins: int = 0
    b_wins: int = 0
    ties: int = 0
    median_gap: Optional[float] = None  # None means no pair measured it


class PairResult(BaseModel):
    """One back-to-back pair: both sides' medians, who won each metric, and the rule's call."""

    a_window: int
    b_window: int
    a_metrics: dict[str, float] = Field(default_factory=dict)
    b_metrics: dict[str, float] = Field(default_factory=dict)
    metric_winners: dict[str, Literal["a", "b", "tie"]] = Field(default_factory=dict)
    winner: Literal["a", "b", "tie"]
    decided_by: Optional[str] = None  # None means every metric in the rule tied or was missing


class HeadToHead(BaseModel):
    """Profile a against profile b, back-to-back windows paired, each metric won separately.
    The pair's winner is whoever won largest paint; a tie there falls to first paint, then
    to latency under load."""

    a: str
    b: str
    days: int
    rule: list[str]
    pairs: int
    a_wins: int
    b_wins: int
    ties: int
    metrics: list[MetricTally]
    results: list[PairResult] = Field(default_factory=list)


class Standing(BaseModel):
    """One profile over the period: its median largest and first paint, how far each is
    behind the best profile's, and its distance to that best-of-both point."""

    fingerprint: str
    windows: int
    largest_paint_ms: float
    first_paint_ms: float
    largest_paint_gap_pct: float
    first_paint_gap_pct: float
    distance_pct: float


class Standings(BaseModel):
    days: int
    best_largest_paint_ms: Optional[float] = None  # None means no profile measured it
    best_first_paint_ms: Optional[float] = None
    profiles: list[Standing] = Field(default_factory=list)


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
