"""The Devices page's shapes (`pathbrain.devices`): every machine that can run tests."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.types import JSON, TypeDecorator

from .lab import PcLink, SelfUpdate
from .testing_hours import TestingHours

#: What a connected PC is doing (`desktop.connected`).
PcState = Literal["measuring", "ready", "in_use", "off_hours", "gone"]


class MachineReport(BaseModel):
    """What a PC's extension found out about itself and its connection to PathBrain, as sent.
    Raw facts only: the ranking is worked out from them on read (`pc_rank`)."""

    model_config = ConfigDict(extra="forbid")
    device: Optional[str] = Field(default=None, max_length=64)  # None: the extension has no name set
    extension_version: Optional[str] = Field(default=None, max_length=32)
    #: Which speed check ran. Only results of the same check are compared.
    check: int
    cpu: Optional[str] = Field(default=None, max_length=200)  # None: the browser didn't say
    cores: Optional[int] = Field(default=None, ge=1, le=4096)
    memory_bytes: Optional[float] = Field(default=None, gt=0)
    speed: list[float] = Field(default_factory=list, max_length=50)  # work units a second, per slice
    request_ms: list[float] = Field(default_factory=list, max_length=200)  # small requests to PathBrain
    download_bytes: Optional[int] = Field(default=None, ge=0)  # None: the download didn't finish
    download_ms: Optional[float] = Field(default=None, gt=0)


class MachineReportJSON(TypeDecorator):
    """Stores a ``MachineReport`` as JSON and parses it back on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return MachineReport.model_validate(value).model_dump(mode="json")

    def process_result_value(self, value, dialect):
        return MachineReport.model_validate(value)


class LockTest(BaseModel):
    """What Test while locked found on one PC, in words (`lock_test`)."""

    model_config = ConfigDict(extra="forbid")
    device: Optional[str] = Field(default=None, max_length=64)  # None: the extension has no name set
    at: datetime
    lines: list[str] = Field(max_length=40)
    done: bool = False


class PcRank(BaseModel):
    """Where a PC stands among those that have reported, and what that rests on."""

    device: Optional[str] = None  # None means the PC's extension was given no name
    place: int
    of: int
    score: int  # 100 is a typical 8-core, 16 GB PC. Only the order means anything
    why: list[str]
    looks: Optional[PcLink] = None  # how it seems to be connected, a guess. None means unclear


class RoundEstimate(BaseModel):
    """How long one full round takes on a PC, and what that rests on (`device_times`)."""

    seconds: float
    rounds: int
    basis: Literal["own", "others", "guess"]


class TestDevice(BaseModel):
    """One machine that can run tests: the PathBrain server itself, or a PC with the extension."""

    __test__ = False  # not a pytest class
    kind: Literal["server", "pc"]
    name: Optional[str] = None  # None means the PC's extension was given no name
    #: ``idle`` and ``waiting`` (for a PC's turn to end) are the server's; the rest a PC's.
    state: Literal["measuring", "ready", "in_use", "off_hours", "gone", "idle", "waiting"]
    #: Is it the PC the next test would use, as things stand? Always true for the server.
    joins_next_test: bool = False
    #: While it measures (or, for the server, waits for a PC): until it is done, estimated.
    seconds_left: Optional[float] = None  # None: not measuring, or nothing was timed yet
    round: Optional[RoundEstimate] = None  # what one round takes. None means the server
    forced_seconds: Optional[float] = None  # what Force test now takes. None means the server
    last_seen: Optional[datetime] = None  # None means not heard from since PathBrain started
    last_measured: Optional[datetime] = None  # None means it has no completed measurement
    tests: int = 0  # tests it has measured in, all time
    pages: Optional[int] = None  # page loads recorded, all time. None means not counted (the server)
    measures: list[str] = Field(default_factory=list)
    extension_version: Optional[str] = None  # None means the server, or not heard from since a restart
    updates: Optional[SelfUpdate] = None  # None means the server, not heard from, or too old to say
    #: None: Force test now works on it. Otherwise why not, in words.
    cannot_force: Optional[str] = None
    can_lock_test: bool = False  # connected, with an extension that knows how (0.7.4 and later)
    lock_test: Optional[LockTest] = None  # None means not run since PathBrain started
    last_forced: Optional[ForcedResult] = None  # None means it never finished a forced test
    #: It was connected with Connect this browser, so it has a key of its own to take back.
    has_key: bool = False
    link: Optional[PcLink] = None  # as set by a person. None means the server, or not set
    hours: Optional[TestingHours] = None  # None means the server, or any time it is idle
    opens_at: Optional[datetime] = None  # when its next hours begin. None: they are on, or it has none
    rank: Optional[PcRank] = None  # None means the server, or it hasn't reported its specs yet
    locked_ok: Optional[bool] = None  # `LabCheckIn.locked_ok`. None: not known yet, or the server
    clock_skew_s: Optional[float] = None  # set only when it is off by enough to lose page loads


#: The lengths that measure on a PC at once instead of waiting for it to be idle.
ShortMinutes = Literal[1, 5]


class PcName(BaseModel):
    device: str = Field(min_length=1, max_length=64)


class LinkChoice(BaseModel):
    """How a person says a PC is connected."""

    device: Optional[str] = Field(default=None, max_length=64)  # None: the unnamed PC
    link: Optional[PcLink] = None  # None: not set


class PaintTiming(BaseModel):
    label: str
    ms: float


class ForcedSite(BaseModel):
    """One site in a forced test: the median of each paint over its counted loads."""

    site: str
    loads: int
    timings: list[PaintTiming]


class ForcedResult(BaseModel):
    """A PC's latest finished forced test. Shown, never compared with idle results."""

    run_id: int  # its last round
    title: str  # "Forced test", or the short test it was
    at: datetime
    note: str
    sites: list[ForcedSite] = Field(default_factory=list)


class ForcedTest(BaseModel):
    """The latest Force test now since PathBrain started, and how far it is."""

    device: Optional[str] = None  # None means the PC's extension was given no name
    state: Literal["queued", "starting", "measuring", "done", "stopped", "failed"]
    message: str
    asked_at: datetime
    minutes: Optional[ShortMinutes] = None  # None means one full round
    round: int = 1
    page: int = 0
    pages: int = 0  # 0: the PC has not said yet
    #: An estimate (`device_times`). While queued: how long it takes once it starts. None: it is over.
    seconds_left: Optional[float] = None


class ForceAsk(BaseModel):
    device: Optional[str] = Field(default=None, max_length=64)  # None: the unnamed PC
    minutes: Optional[ShortMinutes] = None  # None: one full round


class TestPlan(BaseModel):
    """What "Start a test" would do for one length, as things stand now."""

    __test__ = False  # not a pytest class
    minutes: int
    #: ``session``: an ordinary test. ``quick``: a quick check on ``device``, which is free.
    #: ``confirm``: ``device`` is in use, so ask first. ``unavailable``: it can't run now.
    start: Literal["session", "quick", "confirm", "unavailable"]
    device: Optional[str] = None  # None means no PC, or one with no name
    loads: Optional[int] = None  # about how many page loads the PC does. None means unknown
    seconds: Optional[float] = None  # about how long it all takes. None means unknown
    what: str


class ForceAnswer(BaseModel):
    """What pressing Force test now did, with the queue's standard placement block."""

    test: ForcedTest
    queued: bool = False
    ticket_id: Optional[int] = None
    queue_position: Optional[int] = None
    queue_ahead: int = 0
    blocked_by: Optional[str] = None


class DevicesView(BaseModel):
    devices: list[TestDevice]
    pc_testing_on: bool
    #: Is any PC let in: connected on this page, or by the token in the server's settings?
    token_set: bool
    #: The only PC that may measure (``lab.device``). None means the best one that is free.
    chosen: Optional[str] = None
    sites: list[str]  # what the PCs load, so a browser can be allowed them all as it connects
    decides_crown: bool = False
    extension_version: Optional[str] = None  # the one this build ships. None: not in this install
    forced: Optional[ForcedTest] = None  # None means none was asked for since PathBrain started
    plans: list[TestPlan]  # every length on offer, shortest first
