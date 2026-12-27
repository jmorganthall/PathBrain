"""The night's shapes (`pathbrain.night`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .allday import AlldayProfile


class NightConfig(BaseModel):
    """The ``night`` config section. Its hours are the nightly race's (``duel``)."""

    #: Head-to-heads between the profiles that look best on the PC. False: the old race has the night.
    light_first: bool = True
    #: A person ended a night early: nothing before this. None: nobody did.
    stopped_until: Optional[datetime] = None


class NightSet(BaseModel):
    light_first: bool


class Placed(BaseModel):
    """A tested profile's place on the one scale (`head_to_head_rank.scale`)."""

    fingerprint: str
    behind_pct: float  # slower than the middle by this much, on the whole rule; below 0: faster
    pct: dict[str, float] = Field(default_factory=dict)  # the same by measure; their mean is `behind_pct`
    pairs: int  # every pair it was in, light tests too
    duels: int = 0  # those of them that were head-to-heads
    #: The same distance in each measure's own unit (ms for the paints).
    behind: dict[str, float] = Field(default_factory=dict)
    #: What a page load takes on it, corrected for the hour it was tested in: the usual value plus `behind`.
    at: dict[str, float] = Field(default_factory=dict)


class NightView(BaseModel):
    state: Literal["off", "race", "booked", "waiting", "testing", "restoring", "stopped"]
    says: str
    light_first: bool = True
    starts_at: Optional[datetime] = None  # None means no night is scheduled
    ends_at: Optional[datetime] = None  # None means no night is scheduled
    tested: int = 0  # of the light tests that open the night, when it needs any: how many are done
    untried: int = 0
    playing: list[AlldayProfile] = Field(default_factory=list)  # the fastest so far: a hint, not a winner
