"""The night's shapes (`pathbrain.night`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .allday import AlldayProfile


class NightConfig(BaseModel):
    """The ``night`` config section. Its hours are the nightly race's (``duel``)."""

    #: Light tests first, then the fastest against each other. False: the old race has the night.
    light_first: bool = True
    #: A person ended a night early: nothing before this. None: nobody did.
    stopped_until: Optional[datetime] = None


class NightSet(BaseModel):
    light_first: bool


class Placed(BaseModel):
    """A tested profile's place on one scale."""

    fingerprint: str
    behind_pct: float  # slower than the middle one by this much; below 0: faster
    pairs: int


class NightView(BaseModel):
    state: Literal["off", "race", "booked", "waiting", "testing", "restoring", "stopped"]
    says: str
    light_first: bool = True
    starts_at: Optional[datetime] = None  # None means no night is scheduled
    ends_at: Optional[datetime] = None  # None means no night is scheduled
    tested: int = 0  # profiles with at least one test. 0 with ``untried`` 0: not looked up yet tonight
    untried: int = 0
    playing: list[AlldayProfile] = Field(default_factory=list)  # the fastest so far: a hint, not a winner
