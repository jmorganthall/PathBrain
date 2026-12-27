"""All-day testing's shapes (`pathbrain.allday`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class AlldayConfig(BaseModel):
    """The ``allday`` config section. Off until a person turns it on."""

    enabled: bool = False
    #: Fingerprints to test the live settings against. Empty: the ones that
    #: look best on the PC play each other.
    profiles: list[str] = Field(default_factory=list)
    #: Nothing starts before this. None: not paused.
    paused_until: Optional[datetime] = None
    #: Why PathBrain paused it by itself. None: a person did, or it isn't paused.
    paused_because: Optional[str] = None


class AlldayProfile(BaseModel):
    fingerprint: str
    name: str


class AlldayView(BaseModel):
    """What the Devices page shows: is it on, what it is doing, and what it switches between."""

    enabled: bool
    state: Literal["off", "paused", "testing", "restoring", "waiting"]
    says: str
    paused_until: Optional[datetime] = None
    automatic: bool  # PathBrain picked the profiles
    profiles: list[AlldayProfile]  # who is playing: each other, or the live settings when a person picked them
    pairs_today: int  # in the last 24 hours


class AlldaySet(BaseModel):
    """A change from the page. What is left out stays as it is."""

    model_config = ConfigDict(extra="forbid")
    enabled: Optional[bool] = None
    profiles: Optional[list[str]] = Field(default=None, max_length=6)


class AlldayPause(BaseModel):
    """Pause for the rest of the day, in the time zone the person is in."""

    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(default="", max_length=64)


class AlldayResult(BaseModel):
    """The live settings against one rival, over all-day and night pairs of one kind."""

    rival: AlldayProfile
    pairs: int
    says: str  # the rival, measure by measure
    in_use: bool  # measured in hours when someone may have been using the PC
    winner: Optional[Literal["live", "rival"]] = None  # None means neither has clearly won


class AlldayDuel(BaseModel):
    """Two of the profiles that are playing each other now, over all their pairs of one kind."""

    a: AlldayProfile
    b: AlldayProfile
    pairs: int
    says: str  # a, measure by measure
    in_use: bool  # measured in hours when someone may have been using the PC
    winner: Optional[Literal["a", "b"]] = None  # None means neither has clearly won


class AlldayDetail(BaseModel):
    """What opens on a press: the results so far and the profiles that can be chosen."""

    live: Optional[AlldayProfile] = None  # None means the firewall could not be read
    duels: list[AlldayDuel]  # empty when a person picked the profiles
    results: list[AlldayResult]
    choices: list[AlldayProfile]  # best first
