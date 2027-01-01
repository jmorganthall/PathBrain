"""The NAS trial's shapes (`pathbrain.nas_trial`)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

from .allday import AlldayProfile
from .lab import LeftOut


class TrialSide(BaseModel):
    """What one device did on the trial nights."""

    device: Literal["nas", "pc"]
    loads: int  # page loads it sent
    usable: int  # of those, the ones fit to judge a profile
    left_out: list[LeftOut]  # why the others were not, most common first
    #: Pairs of one profile against itself, and the typical gap between their halves, in ms.
    same_pairs: int
    first_paint_ms: Optional[float] = None  # None means no such pair measured it
    largest_paint_ms: Optional[float] = None  # as above. None means no such pair measured it


class TrialGap(BaseModel):
    """How the PC's winner did on one measure, over one device's pairs."""

    ms: Optional[float] = None  # above 0: it was faster. None means no pair measured it
    wins: int  # pairs it won


class TrialMatch(BaseModel):
    """Two profiles that were far apart on the PC, run again on both."""

    winner: AlldayProfile  # the one that was faster on the PC's scale
    loser: AlldayProfile
    pairs: int
    enough: bool  # could this many pairs settle it at all?
    nas_says: Literal["same", "opposite", "unclear"]
    pc_says: Literal["same", "opposite", "unclear"]  # the PC's own pairs from the trial nights
    nas_first_paint: TrialGap
    nas_largest_paint: TrialGap
    pc_first_paint: TrialGap
    pc_largest_paint: TrialGap


class NasTrialView(BaseModel):
    state: Literal["none", "booked", "testing", "waiting", "done"]
    says: str
    #: The hours a press would book. None means it can't be booked, and ``cannot`` says why.
    night_from: Optional[datetime] = None
    night_to: Optional[datetime] = None  # as ``night_from``. None means it can't be booked
    cannot: Optional[str] = None  # None means it can be booked
    unfinished: int  # pairs that broke off
    sides: list[TrialSide]  # empty until a trial night has measured something
    matches: list[TrialMatch]
    same_target: int  # pairs of one profile against itself before the matchups begin
