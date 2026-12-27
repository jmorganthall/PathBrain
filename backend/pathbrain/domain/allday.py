"""All-day testing's shapes (`pathbrain.allday`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class AlldayConfig(BaseModel):
    """The ``allday`` config section. Off until a person turns it on."""

    enabled: bool = False
    #: Fingerprints to test the live settings against. Empty: PathBrain picks the best few.
    profiles: list[str] = Field(default_factory=list)
    #: A pair starts at most this often. Each takes about 5 minutes and switches twice.
    every_minutes: int = Field(default=15, ge=10, le=240)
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
    every_minutes: int
    automatic: bool  # PathBrain picked the profiles
    profiles: list[AlldayProfile]  # what it would test against the live settings
    pairs_today: int  # both halves measured, in the last 24 hours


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


class AlldayDetail(BaseModel):
    """What opens on a press: the results so far and the profiles that can be chosen."""

    live: Optional[AlldayProfile] = None  # None means the firewall could not be read
    results: list[AlldayResult]
    choices: list[AlldayProfile]  # best first
