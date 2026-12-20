"""The background load's shapes (`pathbrain.background_load`): the recipe, what each flow
did, and the raw report a run stores. ``LoadReportJSON`` is the column type, so every read
of ``Run.background_load`` parses through ``LoadReport``."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.types import JSON, TypeDecorator


class StreamSpec(BaseModel):
    """A paced download, like a TV playing video."""

    model_config = ConfigDict(extra="forbid")
    url: Optional[str] = "https://speed.cloudflare.com/__down?bytes=2000000000"
    mbps: float = 25


class BurstSpec(BaseModel):
    """A full-speed transfer every ``every_s`` seconds. ``bytes`` sizes an upload; a
    download's size is in its URL. ``url`` None means this burst is off."""

    model_config = ConfigDict(extra="forbid")
    url: Optional[str] = None
    every_s: float = 30
    bytes: int = 0


class DownBurstSpec(BurstSpec):
    """A full-speed download, like an app or game update."""

    url: Optional[str] = "https://speed.cloudflare.com/__down?bytes=50000000"
    every_s: float = 30


class UpBurstSpec(BurstSpec):
    """A full-speed upload, like a phone backing up photos."""

    url: Optional[str] = "https://speed.cloudflare.com/__up"
    every_s: float = 20
    bytes: int = 10_000_000


class ProbeSpec(BaseModel):
    """A tiny request every ``every_s`` seconds over a kept-open connection: its round trip
    is the latency under load. ``url`` None means no probe."""

    model_config = ConfigDict(extra="forbid")
    url: Optional[str] = "https://speed.cloudflare.com/__down?bytes=0"
    every_s: float = 1.0


class LoadRecipe(BaseModel):
    """The part of the mix that defines the condition (`recipe_id`)."""

    stream: StreamSpec
    down_burst: BurstSpec
    up_burst: BurstSpec
    probe: ProbeSpec


class LoadSpec(BaseModel):
    """The mix. ``stream``, ``down_burst`` and ``up_burst`` are the recipe (`recipe_id`);
    ``enabled`` and ``warmup_s`` are how it is run."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    stream: StreamSpec = Field(default_factory=StreamSpec)
    down_burst: DownBurstSpec = Field(default_factory=DownBurstSpec)
    up_burst: UpBurstSpec = Field(default_factory=UpBurstSpec)
    probe: ProbeSpec = Field(default_factory=ProbeSpec)
    warmup_s: float = 3

    def recipe(self) -> LoadRecipe:
        return LoadRecipe(stream=self.stream, down_burst=self.down_burst, up_burst=self.up_burst,
                          probe=self.probe)


class LoadEvent(BaseModel):
    """One flow's transfer (a stream connection or one burst), seconds from the start."""

    kind: Literal["stream", "down_burst", "up_burst", "crash"]
    t: float
    end: Optional[float] = None
    bytes: int = 0
    error: Optional[str] = None


class LoadReport(BaseModel):
    """What the mix asked for and what it delivered (raw), plus the delivery reading."""

    enabled: bool = False
    recipe_id: Optional[str] = None
    recipe: Optional[LoadRecipe] = None  # None means no load was asked for
    started_at: Optional[str] = None
    duration_s: float = 0.0
    stream_bytes: int = 0
    events: list[LoadEvent] = Field(default_factory=list)
    #: ``[seconds from start, cumulative stream bytes]`` once a second.
    stream_samples: list[tuple[float, int]] = Field(default_factory=list)
    #: ``[seconds from start, round trip ms]`` for each probe that answered.
    probe_ms: list[tuple[float, float]] = Field(default_factory=list)
    probe_failures: int = 0
    delivered: bool = False
    shortfall: list[str] = Field(default_factory=list)
    stream_mbps: float = 0.0


class LoadReportJSON(TypeDecorator):
    """Stores a ``LoadReport`` as JSON and parses it back on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, LoadReport):
            value = LoadReport.model_validate(value)
        return value.model_dump(mode="json")

    def process_result_value(self, value, dialect):
        return None if value is None else LoadReport.model_validate(value)
