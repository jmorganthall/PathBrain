"""When each test PC may measure (`pathbrain.testing_hours`), as a person set it."""
from __future__ import annotations

from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.types import JSON, TypeDecorator

DAY = 24 * 60
WEEK = 7 * DAY

Clock = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class TestingWindow(BaseModel):
    """Hours in which a PC may measure, on the days they begin. An end at or before the start is
    on the next day, so 22:00 to 06:00 is a night and 00:00 to 00:00 a whole day."""

    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid")
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1, max_length=7)  # 0 is Monday
    start: Clock
    end: Clock
    #: True: only while nobody has used the PC for 5 minutes. False: also while someone uses it.
    needs_idle: bool = True

    def spans(self) -> list[tuple[int, int]]:
        """``(start, length)`` in minutes of the week, one per day."""
        first, last = (int(t[:2]) * 60 + int(t[3:]) for t in (self.start, self.end))
        length = (last - first) % DAY or DAY
        return [(d * DAY + first, length) for d in sorted(set(self.days))]


class TestingHours(BaseModel):
    """One PC's windows. None at all means any time the PC is idle, as it was before hours."""

    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid")
    windows: list[TestingWindow] = Field(default_factory=list, max_length=14)
    timezone: str = Field(default="", max_length=64)  # an IANA name; empty is the server's own


class HoursChoice(BaseModel):
    """What the Devices page sends to set a PC's hours."""

    model_config = ConfigDict(extra="forbid")
    device: Optional[str] = Field(default=None, max_length=64)  # None: the unnamed PC
    hours: TestingHours


class TestingHoursJSON(TypeDecorator):
    """Stores a ``TestingHours`` as JSON and parses it back on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return TestingHours.model_validate(value).model_dump(mode="json")

    def process_result_value(self, value, dialect):
        return TestingHours.model_validate(value)
