"""The results table's shapes (`pathbrain.results_table`): one row per profile, each opening
to its sites, and the per-site page loads a run on PathBrain's own browser is read into."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy.types import JSON, TypeDecorator

Measure = Literal["first_paint", "largest_paint", "smoothness", "wait_after_first_paint", "longest_freeze"]
Source = Literal["desktop", "nas"]


@dataclass(frozen=True)
class Load:
    """One counted page load (or one measure of it), from either source, ready to judge."""

    fingerprint: str
    site: str
    run_id: int
    day: date
    values: dict[Measure, float]
    forced: bool = False  # from a forced test, when someone may have been using the PC
    #: The PC, how it was connected, and whether it may have been in use. The NAS has just one.
    machine: str = ""


class SiteLoad(BaseModel):
    """One page load on PathBrain's own browser. A reading is None when the page never
    produced it (unmeasurable is absent, never 0)."""

    site: str
    first_paint: Optional[float] = None
    largest_paint: Optional[float] = None
    smoothness: Optional[float] = None


class SiteLoads(BaseModel):
    """Every page load of one run, derived from its raw, and which smoothness reading was
    derived: when that changes, the run is read again."""

    smoothness_key: Optional[str] = None  # None means no smoothness was read
    loads: list[SiteLoad] = Field(default_factory=list)


class SiteLoadsJSON(TypeDecorator):
    """Stores a ``SiteLoads`` as JSON and parses it back on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return SiteLoads.model_validate(value).model_dump(mode="json")

    def process_result_value(self, value, dialect):
        return SiteLoads.model_validate(value)


class Reading(BaseModel):
    """One measure of one profile (or of one of its sites). Lower is better for all of them.

    ``value`` is the plain median as measured. ``vs_off`` and ``call`` compare it with SQM off
    over the days both were tested, so a slow day for a site never reads as a slow profile.
    "unclear" means the gap is within noise, not that there is none."""

    value: Optional[float] = None  # None means not measured on every site
    vs_off: Optional[float] = None  # this minus SQM off. None means too few tests on shared days
    call: Optional[Literal["better", "worse", "unclear"]] = None  # None means the same


class SiteRow(BaseModel):
    site: str
    loads: int
    forced_loads: int = 0  # how many of them came from forced tests
    readings: dict[Measure, Reading]
    spread: Optional[float] = None  # None means too few loads
    fastest: Optional[float] = None  # largest paint. None means never measured
    slowest: Optional[float] = None  # largest paint. None means never measured


class Record(BaseModel):
    """Matches against other profiles, run back to back."""

    won: int = 0
    lost: int = 0
    unsettled: int = 0


class OnScale(BaseModel):
    """Where the winner's own scale puts a profile (`head_to_head_rank.scale`)."""

    place: int  # 1 is in front, by the rule in force
    pairs: int  # back-to-back comparisons it rests on, light tests too
    #: First and largest paint, corrected for the hour they were measured in.
    first_paint: float
    largest_paint: float


class ProfileRow(BaseModel):
    fingerprint: str
    name: str = ""
    label: str = ""  # its settings in one line; empty when no run stored them
    is_sqm_off: bool = False
    loads: int
    forced_loads: int = 0  # how many of them came from forced tests
    tests: int
    readings: dict[Measure, Reading]
    #: Width of the middle half of largest-paint loads on one site, averaged over the sites.
    spread: Optional[float] = None  # None means too few loads
    record: Record = Field(default_factory=Record)
    on_scale: Optional[OnScale] = None  # None means no PC has compared it back to back, or the NAS's table
    sites: list[SiteRow] = Field(default_factory=list)


class RunningNow(BaseModel):
    """The test in progress. Its loads join the table when it completes."""

    run_id: int
    fingerprint: Optional[str] = None  # None means the run has not read the firewall yet
    name: Optional[str] = None  # None means the same
    done: int
    total: int
    desktop_loads: int = 0


class OnFirewall(BaseModel):
    """The profile the firewall is on, for a page to say "your firewall is running it"."""

    testing: bool  # a test holds the firewall, so what is on it now is not the person's choice
    fingerprint: Optional[str] = None  # None means a test holds it, or the firewall didn't answer
    name: Optional[str] = None  # None means the same
    is_sqm_off: bool = False


class ResultsTable(BaseModel):
    source: Source
    sources: list[Source]  # the ones with loads to show
    days: int
    sites: list[str]
    smoothness_label: Optional[str] = None  # None means smoothness is not measured
    smoothness_unit: Literal["ms", "score", "count"] = "score"
    rows: list[ProfileRow]
    unread_tests: int = 0  # completed tests whose per-site loads are not read in yet
    running: Optional[RunningNow] = None  # None means no test is in progress
