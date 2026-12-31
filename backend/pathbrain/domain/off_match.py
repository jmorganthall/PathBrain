"""The shapes of the SQM off match (`pathbrain.off_match`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class OffMatch(BaseModel):
    """One match, as a person started it. What was measured is in `lab_pairs`, not here."""

    started_at: datetime
    finished_at: Optional[datetime] = None  # None means it goes on
    note: str = ""
    #: Picked when its first test starts, the one in front first. Empty until then.
    opponents: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)  # the firewall couldn't be put on these


class OffGap(BaseModel):
    """How SQM off did on one measure over every comparison of its matches."""

    measure: Literal["first_paint", "largest_paint"]
    slower_ms: float  # the middle comparison. Below 0: SQM off was faster
    faster_in: int  # comparisons SQM off won


class OffMatchView(BaseModel):
    state: Literal["none", "waiting", "testing", "done"]
    says: str = ""
    pairs: int = 0  # raced in this match
    pairs_planned: int
    compared: int = 0  # comparisons the gaps rest on, earlier matches included
    gaps: list[OffGap] = Field(default_factory=list)
