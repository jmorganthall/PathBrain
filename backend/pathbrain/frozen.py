"""Frozen tools: engines that overlap the head-to-head duels and may not start a session.

PathBrain answers one question, which profile is best head to head, and these seven tools
each spent pipeline time (and firewall writes) answering it some other way. Frozen means no
new session starts, by hand, on a schedule, from the queue or from another engine. It does
not mean gone: stored runs and results stay readable, an interrupted session is still
restored at startup, and the modules stay because the ring imports from several of them.

The switch is the ``frozen_tools`` config section (`domain.frozen.FrozenTools`), one flag per
tool. `refuse` is called at the top of every frozen engine's ``start`` and by the job queue;
`guard` is the same check as a route dependency, answering 423 with the reason.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import get_args

from fastapi import HTTPException

from .domain.frozen import FrozenKind, FrozenList, FrozenTool, FrozenTools

LABELS: dict[FrozenKind, tuple[str, str]] = {
    "sweep": ("Shotgun sweep", "It ranks a grid of settings by separate runs, not head to head."),
    "experiment": ("Experiments", "It compares values of one setting by separate runs, not head to head."),
    "race": ("Challenger race", "It tests profiles one at a time against the leader's average."),
    "profile_test": ("Profile test", "It adds runs to one profile, with no opponent."),
    "refresh": ("Profile refresh", "It re-runs stored profiles in bulk, with no opponent."),
    "baseline_test": ("No-shaper baseline", "The duels race SQM off against the crown on their own."),
    "explore": ("Explore", "It spends duel time measuring new settings with no opponent."),
}

#: Explore measures its proposals as profile tests.
NEEDS: dict[FrozenKind, FrozenKind] = {"explore": "profile_test"}


class ToolFrozen(RuntimeError):
    """A frozen tool was asked to start a session."""


def flags(config: Mapping[str, object]) -> FrozenTools:
    """The switches in an effective config. A config without the section reads as shipped."""
    return FrozenTools.model_validate(config["frozen_tools"] if "frozen_tools" in config else {})


def frozen_in(config: Mapping[str, object], kind: str) -> bool:
    """Is ``kind`` frozen under this config? A kind that cannot be frozen never is."""
    if kind not in LABELS:
        return False
    state = flags(config)
    if getattr(state, kind):
        return True
    return kind in NEEDS and bool(getattr(state, NEEDS[kind]))


def is_frozen(kind: str) -> bool:
    if kind not in LABELS:
        return False
    from .config_store import get_config
    from .database import session_scope

    with session_scope() as session:
        return frozen_in(get_config(session), kind)


def reason(kind: str) -> str:
    label, why = LABELS[kind]
    return f"{label} is frozen: {why} Turn it back on under Frozen tools on the Configuration page."


def refuse(kind: str) -> None:
    """Raise `ToolFrozen` when ``kind`` may not start a session."""
    if is_frozen(kind):
        raise ToolFrozen(reason(kind))


def guard(kind: FrozenKind) -> Callable[[], None]:
    """`refuse` as a route dependency: 423 Locked, distinct from the 409 a busy pipeline
    must never answer with."""

    def _check() -> None:
        try:
            refuse(kind)
        except ToolFrozen as exc:
            raise HTTPException(status_code=423, detail=str(exc)) from exc

    return _check


def listing(config: Mapping[str, object]) -> FrozenList:
    kinds: tuple[FrozenKind, ...] = get_args(FrozenKind)
    return FrozenList(tools=[
        FrozenTool(kind=k, label=LABELS[k][0], why=LABELS[k][1], frozen=frozen_in(config, k),
                   needs=NEEDS[k] if k in NEEDS else None)
        for k in kinds
    ])


__all__ = ["ToolFrozen", "flags", "frozen_in", "guard", "is_frozen", "listing", "reason", "refuse"]
