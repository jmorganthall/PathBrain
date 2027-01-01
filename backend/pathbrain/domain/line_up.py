"""The shapes of the line-up (`pathbrain.line_up`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, NamedTuple, Optional

from pydantic import BaseModel, Field


class Made(NamedTuple):
    """A profile written for the line-up: what every pipe is set to."""

    name: str
    mbit: int
    quantum: int
    target: int
    interval: int
    limit: int


class Entrant(BaseModel):
    """One profile in the line-up, fixed when its first test starts."""

    name: str  # its part in the line-up, such as "Half speed, small turns"
    fingerprint: str
    settings: list[dict] = Field(default_factory=list)  # empty for SQM off, which has none of its own
    made: bool = False  # written for the line-up, so ordinary testing leaves it alone
    skipped: str = ""  # why it no longer races


class LineUp(BaseModel):
    """One line-up, as a person started it. What was measured is in `lab_pairs`, not here."""

    started_at: datetime
    entrants: list[Entrant] = Field(default_factory=list)  # empty until its first test
    round: int = 1
    round_at: Optional[datetime] = None  # when this round's first test was due; None: not begun
    stopped: Optional[str] = None  # why it stands still; None means it goes on
    finished_at: Optional[datetime] = None


class EntrantGap(BaseModel):
    """How one profile did on one measure over all its comparisons with the others."""

    measure: Literal["first_paint", "largest_paint"]
    faster_ms: float  # the middle comparison. Below 0: it was slower
    faster_in: int  # comparisons it won


class EntrantView(BaseModel):
    name: str
    fingerprint: str
    what: str  # its settings in words
    compared: int
    gaps: list[EntrantGap] = Field(default_factory=list)
    skipped: str = ""


class LineUpView(BaseModel):
    state: Literal["none", "waiting", "testing", "stopped", "done"]
    says: str = ""
    round: int = 0
    rounds: int
    matchups: int = 0  # done in this round
    matchups_planned: int = 0  # in a round
    entrants: list[EntrantView] = Field(default_factory=list)
