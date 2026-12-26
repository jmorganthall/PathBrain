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
    clock_skew_s: Optional[float] = None  # set only when it is off by enough to lose page loads


class DevicesView(BaseModel):
    devices: list[TestDevice]
    pc_testing_on: bool
    #: Without an upload token on the server no PC can connect.
    token_set: bool
    #: The only PC that may measure (``lab.device``). None means any ready PC may.
    chosen: Optional[str] = None
    decides_crown: bool = False
    extension_version: Optional[str] = None  # the one this build ships. None: not in this install
