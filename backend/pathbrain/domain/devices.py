"""The Devices page's shapes (`pathbrain.devices`): every machine that can run tests."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

#: What a connected PC is doing (`desktop.connected`).
PcState = Literal["measuring", "ready", "in_use", "gone"]


class TestDevice(BaseModel):
    """One machine that can run tests: the PathBrain server itself, or a PC with the extension."""

    __test__ = False  # not a pytest class
    kind: Literal["server", "pc"]
    name: Optional[str] = None  # None means the PC's extension was given no name
    #: ``idle`` and ``waiting`` (for a PC's turn to end) are the server's; the rest a PC's.
    state: Literal["measuring", "ready", "in_use", "gone", "idle", "waiting"]
    #: Is it the PC the next test would use, as things stand? Always true for the server.
    joins_next_test: bool = False
    last_seen: Optional[datetime] = None  # None means not heard from since PathBrain started
    last_measured: Optional[datetime] = None  # None means it has no completed measurement
    tests: int = 0  # tests it has measured in, all time
    pages: Optional[int] = None  # page loads recorded, all time. None means not counted (the server)
    measures: list[str] = Field(default_factory=list)
    extension_version: Optional[str] = None  # None means the server, or not heard from since a restart
    #: None: Force test now works on it. Otherwise why not, in words.
    cannot_force: Optional[str] = None
    last_forced: Optional[ForcedResult] = None  # None means it never finished a forced test
    clock_skew_s: Optional[float] = None  # set only when it is off by enough to lose page loads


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

    run_id: int
    at: datetime
    note: str
    sites: list[ForcedSite] = Field(default_factory=list)


class ForcedTest(BaseModel):
    """The latest Force test now since PathBrain started, and how far it is."""

    device: Optional[str] = None  # None means the PC's extension was given no name
    state: Literal["queued", "starting", "measuring", "done", "stopped", "failed"]
    message: str
    asked_at: datetime
    page: int = 0
    pages: int = 0  # 0: the PC has not said yet


class ForceAsk(BaseModel):
    device: Optional[str] = Field(default=None, max_length=64)  # None: the unnamed PC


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
    #: Without an upload token on the server no PC can connect.
    token_set: bool
    #: The only PC that may measure (``lab.device``). None means any ready PC may.
    chosen: Optional[str] = None
    decides_crown: bool = False
    extension_version: Optional[str] = None  # the one this build ships. None: not in this install
    forced: Optional[ForcedTest] = None  # None means none was asked for since PathBrain started
    forced_seconds: int  # about how long one takes, for the warning
