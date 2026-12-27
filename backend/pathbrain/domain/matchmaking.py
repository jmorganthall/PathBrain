"""How testing time on a PC is shared out (`pathbrain.matchmaking`)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: ``top``: number one against the other best profiles. ``challengers``: number one against the next best.
#: ``untested``: one light test for a profile no PC has tried.
Group = Literal["top", "challengers", "untested"]
#: ``untested`` is night work: a light test may write settings not yet known to be safe by day.
When = Literal["day", "night"]


class Shares(BaseModel):
    """Parts of the testing time, not of the turns: a light test is shorter than a head-to-head."""

    model_config = ConfigDict(extra="forbid")
    top: int = Field(ge=0, le=100)
    challengers: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _something(self):
        if not any(self.model_dump().values()):
            raise ValueError("At least one group needs a share of the time.")
        return self


class NightShares(Shares):
    untested: int = Field(ge=0, le=100)


class TestingTime(BaseModel):
    """The ``testing_time`` config section."""

    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid")
    #: The same two profiles meet at most once in this many hours, by day or night.
    rest_hours: int = Field(default=8, ge=1, le=72)
    top: int = Field(default=12, ge=2, le=50)  # how many are in the top group; the others are challengers
    day: Shares = Shares(top=40, challengers=60)
    night: NightShares = NightShares(top=30, challengers=30, untested=40)

    @model_validator(mode="before")
    @classmethod
    def _before_everyone_after_the_top_was_a_challenger(cls, given):
        return {k: v for k, v in given.items() if k != "challengers"} if isinstance(given, dict) else given


class Turn(BaseModel):
    """What to test next."""

    group: Group
    match: Optional[tuple[str, str]] = None  # None: light tests
