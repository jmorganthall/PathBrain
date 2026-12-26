"""The self-test's shapes (`pathbrain.lab_selftest`): how far one profile's rounds sit from
each other, how far apart the profiles are, and what happened to every planned page load."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Instrument = Literal["nas", "desktop"]


class RoundsNeeded(BaseModel):
    """The smallest true gap a match of this many rounds reliably shows."""

    rounds: int
    detectable: float


class MetricNoise(BaseModel):
    """One metric, read by one instrument, in the metric's own unit.

    ``same_profile_gap_p95``: 19 of 20 back-to-back rounds of one profile differ by no more
    than this. ``spread`` is the distance between the best and the worst profile's median.
    ``chance_spread_p95`` is how wide that gets when the profile names are shuffled among the
    runs of each day, so only days and luck can make it: a spread no wider than this says
    nothing about the profiles (``spread_is_real`` False)."""

    instrument: Instrument
    metric: str
    label: str
    unit: str
    pairs: int
    status: Literal["ok", "thin", "no_variation"]
    typical: Optional[float] = None  # None means the metric was never measured
    same_profile_gap_median: Optional[float] = None  # None means there are no pairs
    same_profile_gap_p95: Optional[float] = None  # None means too few pairs to say
    day_to_day_p95: Optional[float] = None  # None means no profile was measured on two days
    detectable: list[RoundsNeeded] = Field(default_factory=list)
    profiles: int = 0
    spread: Optional[float] = None  # None means fewer than two profiles have enough runs
    best_fingerprint: Optional[str] = None
    worst_fingerprint: Optional[str] = None
    chance_spread_p95: Optional[float] = None  # None means the spread is unknown
    spread_is_real: Optional[bool] = None  # None means the spread is unknown


class DroppedLoads(BaseModel):
    """Every page load planned in the turns the desktop measured, and where it went.
    ``planned`` is ``counted`` + ``never_arrived`` + every other reason, except when the
    desktop sent more loads than were planned. ``windows_with_no_loads`` are runs the desktop
    sent nothing for (away, in use, or a round that failed); nothing is planned for those."""

    windows: int = 0
    windows_with_no_loads: int = 0
    windows_short: int = 0
    planned: int = 0
    counted: int = 0
    never_arrived: int = 0
    after_run_ended: int = 0
    before_run_started: int = 0
    run_did_not_complete: int = 0
    profile_unknown: int = 0
    hidden_before_paint: int = 0
    unreadable_time: int = 0
    another_reason: int = 0
    counted_without_a_paint: int = 0
    full_window_minutes: Optional[float] = None  # None means no window kept every load
    short_window_minutes: Optional[float] = None  # None means no measured window lost a load


class MatchMetric(BaseModel):
    """Profile a against profile b on one metric. Gaps are a minus b, so negative favours a
    (every metric here is better lower)."""

    instrument: Instrument
    metric: str
    label: str
    unit: str
    pairs: int
    a_wins: int = 0
    b_wins: int = 0
    paired_gap: Optional[float] = None  # None means no round measured both sides
    unpaired_gap: Optional[float] = None  # None means one side was never measured
    needed_gap: Optional[float] = None  # None means the noise isn't known yet
    call: Literal["a", "b", "within_noise", "unknown"] = "unknown"


class Match(BaseModel):
    a: str
    b: str
    metrics: list[MatchMetric] = Field(default_factory=list)


class SelfTest(BaseModel):
    days: int
    methodology_version: str
    metrics: list[MetricNoise] = Field(default_factory=list)
    dropped: DroppedLoads = Field(default_factory=DroppedLoads)
    match: Optional[Match] = None  # None means two different profiles aren't available
