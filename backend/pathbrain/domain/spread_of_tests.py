"""How much a profile's tests vary (`pathbrain.spread_of_tests`)."""
from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class OneTest:
    """Where one test by itself would put a profile, on the scale its dot is drawn on."""

    fcp_ms: float
    lcp_ms: float
    score: float  # under the rule in force, lower is better; on the scale of `Placed.behind_pct`


class Corner(BaseModel):
    fcp_ms: float
    lcp_ms: float


class Spread(BaseModel):
    """One of the front profiles, with the shape its tests make around its dot."""

    fingerprint: str
    name: str
    place: int
    tests: int
    stripped: int = 0  # the tests furthest from the dot, which the shape leaves out
    #: The shape's corners in order. Empty: too few tests for one.
    shape: list[Corner] = Field(default_factory=list)
    #: The place its slowest test inside the shape would have by itself. None: too few tests.
    slow_test_place: int | None = None
    #: The places its own dot could still move to with more tests.
    best_place: int
    worst_place: int


class Spreads(BaseModel):
    profiles: int  # how many have a place
    kept_share: float  # the share of its tests a shape covers
    rows: list[Spread] = Field(default_factory=list)  # best first
