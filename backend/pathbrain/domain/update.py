"""The self-update's shapes (`pathbrain.updates`, `pathbrain.update_gate`, `pathbrain.deploy_check`)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Optional

from pydantic import BaseModel, Field

#: One press of "Update now": only if nothing runs, after what runs, or over it.
UpdateMode = Literal["now", "when_idle", "force"]


@dataclass(frozen=True)
class PublishedImage:
    """What the registry's ``:latest`` holds, as far as it could be told."""

    #: The commit it was built from. None: neither the branch head nor the running build.
    sha: str | None = None
    #: Is it the running build? None when the registry has no tag for the running build.
    current: bool | None = None
    error: str | None = None


class BuildChange(BaseModel):
    sha: str
    title: str
    pr: Optional[int] = None  # None means it reached the branch without a pull request
    url: str


class BuildChanges(BaseModel):
    from_sha: Optional[str] = None
    to_sha: Optional[str] = None
    changes: list[BuildChange] = Field(default_factory=list)  # newest first
    error: Optional[str] = None


class PressResult(BaseModel):
    """What became of one press."""

    triggered: bool = False
    waiting: bool = False
    busy: list[str] = Field(default_factory=list)
    detail: Optional[str] = None
    error: Optional[str] = None
    attempt_id: Optional[int] = None


class CancelResult(BaseModel):
    cancelled: bool


class GateStatus(BaseModel):
    """Part of ``GET /api/version``: what an update would cut off, and whether one is waiting."""

    update_busy: list[str]
    update_waiting_since: Optional[str] = None
    update_wait_error: Optional[str] = None


@dataclass(frozen=True)
class ComposeItem:
    """One line of the shipped compose file that an existing install may not have."""

    key: str
    where: str  # the compose section the line goes under
    line: str
    why: str
    present: Callable[[], bool]


class MissingLine(BaseModel):
    key: str
    where: str
    line: str
    why: str


class DeploymentReport(BaseModel):
    checked: bool  # False off Docker, where there is nothing to compare
    missing: list[MissingLine] = Field(default_factory=list)
