"""The shapes of the staggered-loading experiment (`pathbrain.stagger_trial`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class StaggerPair(BaseModel):
    """One profile measured both ways, one right after the other, with no firewall change between."""

    fingerprint: str
    staggered_first: bool
    one_at_a_time: int  # the run
    staggered: int  # the run


class StaggerTrial(BaseModel):
    """One experiment, kept as a whole. The page loads are with their runs (``RunStatus.STAGGER_TRIAL``)."""

    device: str  # the PC it runs on, from start to end
    started_at: datetime
    finished_at: Optional[datetime] = None  # None means it goes on
    note: str = ""
    rounds: int = Field(ge=1, le=100)
    #: Picked when its first test starts. Empty until then.
    profiles: list[str] = Field(default_factory=list)
    pairs: list[StaggerPair] = Field(default_factory=list)


Measure = Literal["first_paint", "largest_paint", "wait_after_first_paint", "longest_freeze"]


class StaggerSite(BaseModel):
    """One measure on one site, over every profile and round, in ms."""

    site: str
    measure: Measure
    pairs: int
    one_at_a_time: float  # the middle test
    slower_staggered: float  # the middle of the pairs' own differences. Below 0: faster staggered
    scatter_one_at_a_time: float  # how far a test usually is from the middle one of its profile
    scatter_staggered: float


class StaggerProfile(BaseModel):
    """One measure on one profile against SQM off, at the typical site, in ms. Above 0: slower than it."""

    fingerprint: str
    measure: Measure
    one_at_a_time: float
    staggered: float


class StaggerLoads(BaseModel):
    """How many page loads there were, and how many the extension found nothing wrong with."""

    staggered: bool
    loads: int
    usable: int


class StaggerTrialView(BaseModel):
    state: Literal["none", "waiting", "testing", "done"]
    says: str = ""
    cannot: Optional[str] = None  # why one can't be started now. None means it can
    devices: list[str] = Field(default_factory=list)  # the PCs that can do it
    trial: Optional[StaggerTrial] = None
    names: dict[str, str] = Field(default_factory=dict)
    pairs_planned: int = 0
    sites: list[StaggerSite] = Field(default_factory=list)
    profiles: list[StaggerProfile] = Field(default_factory=list)
    loads: list[StaggerLoads] = Field(default_factory=list)
