"""The shapes the test queue and its sources pass each other (`pathbrain.test_queue`)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional, Protocol
from collections.abc import Generator

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from ..models import RunStatus


class Ask(BaseModel):
    """A source has tests to run now."""

    device: Optional[str] = None  # None means any PC will do
    loads_per_site: Optional[int] = None  # None means the lab's own number
    #: Time what each switch does to the connection meanwhile (`link_watch`).
    times_switches: bool = False


class Home(BaseModel):
    """The person's own settings, as they were when the queue started: what goes back at the end."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    live: Any  # as the firewall gave them
    baseline: list[dict]  # the same, normalized
    fingerprint: str
    sqm_off: bool  # at least one pipe isn't shaping


class Want(BaseModel):
    """One test: a profile, measured once on one PC."""

    fingerprint: str
    settings: list[dict]  # for SQM off, the person's own
    label: str
    notes: str
    kept_as: RunStatus
    device: Optional[str] = None  # None means the PC the queue picked for the source
    #: The first test of a pair: the profile the next one has. None means it starts no pair.
    partner: Optional[str] = None
    #: It finishes what the test before it began, such as a pair, so the queue doesn't give way first.
    completes: bool = False
    #: A person asked for it now, so it is measured even while someone uses the PC.
    forced: bool = False
    #: Load the sites beside one another, started this far apart (`stagger_trial`). None: one at a time.
    stagger_ms: Optional[int] = None


class Outcome(BaseModel):
    """What became of a wanted test."""

    run_id: Optional[int] = None  # None means it was not measured
    why: str = ""
    #: The firewall won't take this profile, so asking again is no use.
    refused: bool = False


Tests = Generator[Want, Outcome, None]


class Source(Protocol):
    """Something that wants tests. A module with these names is one."""

    NAME: str

    def due(self, session: Session, now: datetime) -> Ask | None:
        """Does it want the queue now? Asked at every tick, and before each test that starts anew."""

    def tests(self, home: Home, device: str | None) -> Tests:
        """Its tests, one at a time: yields a `Want`, gets the `Outcome`. The queue may stop asking
        at any point, and asks for the rest another time."""

    def failed(self, why: str) -> None:
        """An error on the firewall ended its tests. The person's settings are back, or are being
        tried again."""
