"""The frozen tools' shapes (`pathbrain.frozen`): which engines may not start a session, and
how the API lists them."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

FrozenKind = Literal["sweep", "experiment", "race", "profile_test", "refresh", "baseline_test", "explore"]


class FrozenTools(BaseModel):
    """The ``frozen_tools`` config section: one switch per tool, True = frozen. The defaults
    here are the shipped ones; a stored False turns that tool back on."""

    sweep: bool = True
    experiment: bool = True
    race: bool = True
    profile_test: bool = True
    refresh: bool = True
    baseline_test: bool = True
    explore: bool = True


class FrozenTool(BaseModel):
    """One tool as the UI lists it. ``needs`` names another tool this one cannot run without:
    it stays frozen until both are on."""

    kind: FrozenKind
    label: str
    why: str
    frozen: bool
    needs: FrozenKind | None = None


class FrozenList(BaseModel):
    tools: list[FrozenTool]
