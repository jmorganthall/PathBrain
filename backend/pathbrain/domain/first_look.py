"""The first look's shapes (`pathbrain.first_look`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .allday import AlldayProfile


#: The most profiles one first look takes.
MOST = 1000


class FirstLookAsk(BaseModel):
    """What a person pressed."""

    model_config = ConfigDict(extra="forbid")
    top: int = Field(default=20, ge=2, le=MOST)
    #: Page loads per site in each test. One, because this is for breadth.
    loads: int = Field(default=1, ge=1, le=2)
    #: Also the profiles that switch settings never timed on this line.
    untimed: bool = False
    #: In the nightly race's hours, instead of the race, over and over, with SQM off in the list.
    tonight: bool = False


class FirstLookChoice(BaseModel):
    """One of the top profiles, and whether it can be tested while people use the network."""

    profile: AlldayProfile
    why: str  # its place in an old ranking
    can: Literal["any_time", "untimed"]
    settings: list[str]  # the settings it changes that were never timed on this line, in words


class FirstLookPlan(BaseModel):
    """What a press would do."""

    choices: list[FirstLookChoice]  # the top profiles, best of the old rankings first
    already: int  # profiles left out because the PC has raced them
    never: int  # profiles left out because this firewall can't be put on them
    turn_seconds: list[float]  # one test with 1 load per site, and with 2, from past tests on that PC
    night_from: Optional[datetime] = None  # the race's hours. None means no race is scheduled
    night_to: Optional[datetime] = None  # None means no race is scheduled


class FirstLookNeighbor(BaseModel):
    """How a profile did against one it was tested right before or after."""

    profile: AlldayProfile
    first_paint_ms: Optional[float] = None  # above 0: the row's profile was faster. None means not measured
    largest_paint_ms: Optional[float] = None  # as above. None means not measured


class FirstLookRow(BaseModel):
    profile: AlldayProfile
    tests: int
    loads: int  # the page loads behind them
    first_paint_ms: Optional[float] = None  # the typical site's. None means no page gave one
    largest_paint_ms: Optional[float] = None  # as above. None means no page gave one
    #: Percent faster than its neighbors, both paints together. None means no neighbor yet.
    ahead_pct: Optional[float] = None
    neighbors: list[FirstLookNeighbor]


class FirstLookView(BaseModel):
    """The first look under way or last finished, and what all of them found."""

    state: Literal["none", "booked", "waiting", "testing", "restoring", "done", "stopped"]
    says: str
    done: int
    total: int
    rows: list[FirstLookRow]  # furthest ahead of its neighbors first
    skipped: list[str]  # profiles passed over, and why
    seconds_left: Optional[float] = None  # None means nothing is under way, or it goes on until a set time
