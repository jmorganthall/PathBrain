"""Shapes for the blind A/B ratings (`pathbrain.blind_ab`) and for checking each smoothness
measure against them (`pathbrain.calibration.blind_compare`)."""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.types import JSON, TypeDecorator

#: How the second stretch of browsing felt next to the first one.
Rating = Literal["better", "same", "worse"]
#: Where a session is. ``ready`` waits for the person before anything is written.
Phase = Literal["ready", "switching", "browsing", "rating", "restoring", "done"]

#: A normalized profile: one flat dict of settings per pipe.
Pipes = list[dict[str, Union[bool, int, float, str, None]]]
_Pipes = TypeAdapter(Pipes)


class PipesJSON(TypeDecorator):
    """Stores a normalized profile (one flat dict per pipe) and parses it on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else _Pipes.validate_python(value)

    def process_result_value(self, value, dialect):
        return None if value is None else _Pipes.validate_python(value)


class BlindStart(BaseModel):
    """Which two profiles to compare, and how many pairs to rate."""

    model_config = ConfigDict(extra="forbid")
    fingerprint_a: str = Field(min_length=1, max_length=40)
    fingerprint_b: str = Field(min_length=1, max_length=40)
    pairs: int = Field(default=6, ge=1, le=20)


class BlindStarted(BaseModel):
    """The start's answer: the session, or its place in the queue (the standard block)."""

    id: Optional[int] = None  # None means queued: the session gets its id when its turn comes
    queued: bool
    ticket_id: Optional[int] = None
    queue_position: Optional[int] = None
    queue_ahead: int = 0
    blocked_by: Optional[str] = None


class BlindStep(BaseModel):
    """A press on the rating page. ``step`` is the step the page was showing, so a double tap
    or a stale tab can't act on the next one."""

    model_config = ConfigDict(extra="forbid")
    step: int


class BlindRate(BlindStep):
    rating: Rating
    note: Optional[str] = Field(default=None, max_length=500)


class BlindPair(BaseModel):
    """One rated pair, naming the profiles. Shown only once the session has ended."""

    pair_no: int
    first_fingerprint: str
    second_fingerprint: str
    rating: Rating
    note: Optional[str] = None


class BlindSessionView(BaseModel):
    """What the rating page may know. While the session runs it never says which profile is
    live: ``pairs_rated`` holds the names and stays empty until the end."""

    id: Optional[int] = None  # None means there has never been a session
    status: Optional[str] = None
    phase: Phase = "done"
    step: int = 0
    pair_no: int = 0
    pairs: int = 0
    slot: Optional[Literal[1, 2]] = None  # None means no stretch of browsing is under way
    rated: int = 0
    sites: list[str] = Field(default_factory=list)
    idle_minutes: float = 0
    error: Optional[str] = None
    pairs_rated: list[BlindPair] = Field(default_factory=list)


class BlindJob(BaseModel):
    """A running session as the jobs feed lists it. It moves at the rater's pace, so it has no
    ETA, and nothing in it says which profile is live."""

    id: str
    kind: Literal["blind_ab"] = "blind_ab"
    label: str = "Blind test"
    status: Literal["running"] = "running"
    current: int
    total: int
    message: str
    error: Optional[str] = None  # None always: a session that failed is no longer running
    href: str = "/blind"
    parent_id: Optional[str] = None  # None means it isn't a part of a bigger job
    cancel_url: str = "/blind/session/stop"
    started_at: Optional[str] = None  # None means the feed shows no elapsed time
    finished_at: Optional[str] = None


class BlindAck(BaseModel):
    ok: bool


class MeasureAgreement(BaseModel):
    """How often one measure picked the side the person said felt better."""

    measure: str
    label: str
    family: Literal["visual", "delivery", "speed", "stability"]
    #: Rated pairs where the measure could be read on both sides and wasn't level.
    pairs: int
    agreed: int
    level: int = 0
    agreement: Optional[float] = None  # None means no pair could be compared
    low: Optional[float] = None
    high: Optional[float] = None
    #: Chance of agreeing this lopsidedly by coin flips, corrected for how many were tried.
    p_adjusted: Optional[float] = None


class BlindComparison(BaseModel):
    """Every measure against the ratings, best agreement first."""

    ratings: int
    felt_the_same: int
    #: Pairs rated better or worse where the extension recorded a shared site on both sides.
    usable: int
    without_recordings: int
    min_pairs: int
    status: Literal["not_enough_ratings", "no_measure_matches", "leader"]
    leader: Optional[str] = None  # None means no measure has earned it
    #: Measures the ratings can't yet tell apart from the leader.
    tied_with_leader: list[str] = Field(default_factory=list)
    summary: str
    measures: list[MeasureAgreement] = Field(default_factory=list)
