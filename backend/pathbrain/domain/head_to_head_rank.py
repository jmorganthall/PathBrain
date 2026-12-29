"""The shapes of a ranking read from stored head-to-head pairs (`pathbrain.head_to_head_rank`)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from statistics import mean, median
from typing import Literal, NamedTuple, Optional

from pydantic import BaseModel, ConfigDict, Field

from .night import Placed

#: What profiles can be ranked by: every measure the lab reads from a page load, and each paint's
#: slowest load (`head_to_head_rank.offered`). Any alone; several `MULTIPLIED` ones together.
RankMeasure = str
#: Times, which are never 0. A product with a measure that can be 0 would be 0 for any page
#: that has none of it, however slow the page was.
MULTIPLIED: tuple[RankMeasure, ...] = ("first_paint", "largest_paint", "first_paint_slowest",
                                       "largest_paint_slowest", "time_to_first_byte")


@dataclass(frozen=True)
class MetPair:
    """One back-to-back pair of a and b. Both numbers are b minus a: above 0, a was better."""

    runs: tuple[int, int]  # a's test and b's
    slower: dict[RankMeasure, float]  # percent, by measure
    apart: dict[RankMeasure, float]  # the same in the measure's own unit

    @property
    def gap(self) -> float:
        return mean(self.slower.values())


#: What one test measured on each site that measured the whole rule.
SiteValues = Mapping[str, Mapping[RankMeasure, float]]


class PairRead(NamedTuple):
    """What a rule needs of one stored pair."""

    match: tuple[str, str]
    condition: str | None  # None: an ordinary link
    met: MetPair | None  # None: no site measured the whole rule on both sides
    tests: Mapping[int, SiteValues]


@dataclass
class RuleMatch:
    """Two profiles' pairs under one rule."""

    met: list[MetPair] = field(default_factory=list)

    @property
    def gaps(self) -> list[float]:
        return [p.gap for p in self.met]

    @property
    def gap(self) -> float:
        return median(self.gaps)


class PairAlone(BaseModel):
    """Where one pair by itself would put a profile."""

    run_id: int  # this profile's own test in it
    against: str
    light: bool  # a light test's pair, not a head-to-head
    behind_pct: float  # on the scale of `Placed.behind_pct`
    at: dict[RankMeasure, float]  # as `Placed.at`


class PlacedPairs(BaseModel):
    """A profile's place and what it rests on (`head_to_head_rank.each_pair`)."""

    place: int
    profile: Placed
    unsure_pct: float  # the standard error of its place, on the scale of `Placed.behind_pct`
    pairs: list[PairAlone]


class RankOption(BaseModel):
    """One measure the ranking can use."""

    measure: RankMeasure
    label: str
    unit: Literal["ms", "score", "count"]
    combines: bool  # can be multiplied with others


class Behind(BaseModel):
    """How far a profile is behind the best one on one measure of the rule. Negative: ahead of
    it on this measure, although not on the whole rule."""

    measure: RankMeasure
    gap: Optional[float] = None  # in the measure's unit. None means its pairs never measured it


class RankRow(BaseModel):
    """One profile. Its place comes from every pair it ran, directly against the best or not."""

    fingerprint: str
    name: str
    sqm_off: bool = False
    place: int
    pairs: int  # every back-to-back pair that measured the whole rule, light tests too
    duels: int = 0  # those of them that were head-to-heads
    behind_pct: float  # percent behind the best
    behind: list[Behind] = Field(default_factory=list)
    #: Its own match against the best. None: they never met, or this is the best one.
    against_best: Optional[Literal["loses", "wins", "even"]] = None
    against_best_pairs: int = 0
    beat: list[str] = Field(default_factory=list)  # names of the profiles it is ahead of, by any margin
    lost_to: list[str] = Field(default_factory=list)


class GradeRule(BaseModel):
    """What a person chose to decide the winner by. No measures: the standard one, FCP x LCP
    (`head_to_head_rank.DEFAULT_RULE`)."""

    measures: list[RankMeasure] = Field(default_factory=list)
    #: The one look-back: how many days of pairs count. 0: every pair, however old. A pair doesn't
    #: go stale, because both its halves were measured minutes apart by the same browser.
    days: int = Field(default=0, ge=0)


class GradeProfile(BaseModel):
    fingerprint: str
    name: str


class GradePreview(BaseModel):
    """What would happen if ``measures`` decided the winner from now on. Nothing has changed yet."""

    measures: list[RankMeasure]  # empty means the standard rule
    label: str
    in_use: bool  # it already decides
    winner: Optional[GradeProfile] = None  # None means there is no winner to follow
    now: Optional[GradeProfile] = None  # the winner today. None means there is none
    detail: str  # what the winner rests on
    days: int  # how far back the evidence goes. 0 means every pair
    auto_apply: bool  # the firewall follows the winner by itself
    refused: Optional[str] = None  # why it can't be used yet. None means it can


class GradeChoice(BaseModel):
    """A person's press: use this rule, whose winner they were shown."""

    model_config = ConfigDict(extra="forbid")
    measures: list[RankMeasure]
    days: int = Field(default=0, ge=0)  # `GradeRule.days`
    winner: Optional[str] = None  # the fingerprint they were shown. None means there was none


class Ranking(BaseModel):
    """Every profile a PC compared, ordered by one rule. Read from raw page loads each
    time, so any rule covers all past testing. It never decides the crown."""

    measures: list[RankMeasure]
    label: str
    decides_by: list[RankMeasure] = Field(default_factory=list)  # `GradeRule.measures`
    decides_days: int = 0  # `GradeRule.days`
    options: list[RankOption]
    days: int  # how far back the pairs go. 0 means all of them
    condition: Optional[str] = None  # None means an ordinary (unloaded) link
    pairs: int
    rows: list[RankRow] = Field(default_factory=list)  # best first
