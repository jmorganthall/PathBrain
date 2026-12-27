"""How long a test PC takes, from its own past rounds: the one source for "time left" on a PC.

Nothing extra is stored. The page loads carry the PC's own times, and the run they belong to says
how long it was held open, so rounds measured before this existed count too:

* **page_s**: seconds from one page load to the next, by the PC's own clock.
* **handover_s**: the rest of the PC's turn. It asks for work every 30 seconds, so most of this is
  the wait for its next ask, then opening the tab and sending the results.

Kept apart because a quick check loads fewer pages than a full round, and a changed site list
changes the count again: `RoundTimes.round_s` prices any number of pages.

A median over the last few rounds. A PC with fewer than ``ENOUGH`` rounds is filled in with what
the other PCs took, and with nothing measured at all a fixed guess stands in; ``basis`` says which.
The NAS's own share of a test is `iteration_cost`.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from statistics import median
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from . import desktop
from .domain.lab import LabConfig, LabRecord, RoundTimes
from .iteration_cost import _as_utc as _utc, estimate_ms
from .lab import FINISHED, _parse
from .models import LabSample, Run, RunStatus

#: How many of the latest rounds count, so a new extension or a new PC part shows up soon.
LATEST = 10
#: Fewer rounds than this and one odd round would decide.
ENOUGH = 3


def pages(cfg: LabConfig) -> int:
    """Page loads in one round."""
    return len(cfg.sites) * cfg.loads_per_site


def _measure(turn_s: float, records: list[LabRecord]) -> tuple[float, float] | None:
    """``(page_s, handover_s)`` of one past turn, or None when its times can't be read."""
    at = sorted(t for t in (_parse(r.recorded_at) for r in records) if t is not None)
    if len(at) < 2:
        return None
    page_s = (at[-1] - at[0]).total_seconds() / (len(at) - 1)
    if page_s <= 0 or page_s * len(at) > turn_s:
        return None  # its clock was changed part-way
    return page_s, turn_s - page_s * len(at)


def _rounds(session: Session, device: str | None, *, own: bool, forced: bool | None) -> list[tuple[float, float]]:
    """The latest rounds of this PC (``own``) or of any PC, newest first. A run has one PC's."""
    # The runs with loads are few and the runs are many, so start from the loads: asking every run
    # whether it has any read the whole history once per PC, on every look at the Devices page.
    loads = select(LabSample.run_id)
    if own:
        loads = loads.where(LabSample.device.is_not_distinct_from(device))
    else:
        loads = loads.where(LabSample.trial.is_(False))
    kind = Run.status.in_(FINISHED)
    if forced:
        kind = or_(Run.status == RunStatus.FORCED, and_(kind, Run.id.in_(loads.where(LabSample.any_time))))
    elif forced is not None:
        kind = and_(kind, Run.status != RunStatus.FORCED, Run.id.in_(loads.where(LabSample.any_time.is_(False))))
    runs = session.execute(
        select(Run.id, Run.started_at, Run.finished_at, Run.per_iteration_ms, Run.iterations_completed)
        .where(kind, Run.started_at.is_not(None), Run.finished_at.is_not(None), Run.id.in_(loads))
        .order_by(Run.id.desc()).limit(LATEST)).all()
    records: dict[int, list[LabRecord]] = {run.id: [] for run in runs}
    for run_id, record in session.execute(
            select(LabSample.run_id, LabSample.record).where(LabSample.run_id.in_(records))):
        records[run_id].append(record)
    out = []
    for run in runs:
        # A forced or all-day run has no iterations of the NAS's own, so all of it was the PC's turn.
        nas_s = (run.per_iteration_ms or 0.0) * (run.iterations_completed or 0) / 1000.0
        got = _measure((run.finished_at - run.started_at).total_seconds() - nas_s, records[run.id])
        if got is not None:
            out.append(got)
    return out


def _typical(rounds: list[tuple[float, float]], basis: Literal["own", "others"]) -> RoundTimes:
    return RoundTimes(page_s=median(p for p, _ in rounds), handover_s=median(h for _, h in rounds),
                      rounds=len(rounds), basis=basis)


def times(session: Session, device: str | None, *, forced: bool | None = None) -> RoundTimes:
    """What a round on this PC takes. ``forced`` asks for one kind only: true for rounds
    made while someone may have been using the PC, which slows it (forced tests, and hours that
    allow a PC in use), false for the rest. Too few of that kind, and every round counts."""
    if forced is not None:
        kind = _rounds(session, device, own=True, forced=forced)
        if len(kind) >= ENOUGH:
            return _typical(kind, "own")
    own = _rounds(session, device, own=True, forced=None)
    if len(own) >= ENOUGH:
        return _typical(own, "own")
    anyone = _rounds(session, device, own=False, forced=None)
    return _typical(anyone, "others") if len(anyone) >= ENOUGH else RoundTimes()


def left_in_turn(session: Session) -> float | None:
    """Seconds until the PC that has the turn now is done with it. None: no PC has it."""
    turn = desktop.turn()
    if turn is None or turn.done:
        return None
    took = times(session, turn.device, forced=turn.forced or turn.any_time)
    live = desktop.live()
    expected = live.expected if live is not None else turn.pages
    if not turn.started:
        return took.round_s(expected)
    began = desktop.round_began()
    loaded = max(len(live.records) if live is not None else 0, turn.page - 1)
    if loaded > 0:
        return took.loading_s(max(0, expected - loaded))
    return max(0.0, took.loading_s(expected) - (time.monotonic() - began if began is not None else 0.0))


def next_turn(session: Session, cfg: LabConfig) -> float | None:
    """How long the PC's turn in an ordinary run takes, as things stand. None: no PC is free, so
    a run has no such turn."""
    turn = desktop.turn()
    if not cfg.enabled:
        return None
    if turn is not None and not turn.forced:
        return times(session, turn.device, forced=turn.any_time).round_s(pages(cfg))
    up = desktop.next_up(cfg.device)
    return times(session, up.device, forced=up.idle not in desktop.FREE).round_s(pages(cfg)) if up is not None else None


def run_seconds_left(session: Session, run: Run, cfg: LabConfig) -> float | None:
    """Until this running run is done: the NAS's passes, then the PC's turn. None: nothing was
    timed yet."""
    if run.started_at is None:
        return None
    turn = left_in_turn(session) if desktop.turn_run_id() == run.id else None
    if turn is not None:
        return turn
    pass_ms = estimate_ms(session)
    if pass_ms is None:
        return None
    spent = (datetime.now(timezone.utc) - _utc(run.started_at)).total_seconds()
    ahead = pass_ms / 1000.0 * ((run.iterations or 1) - (run.iterations_completed or 0))
    whole = pass_ms / 1000.0 * (run.iterations or 1)
    # By the clock, but never less than the passes after the one in progress still need.
    nas = max(whole - spent, ahead - pass_ms / 1000.0, 0.0)
    return nas + (next_turn(session, cfg) or 0.0)


__all__ = ["RoundTimes", "times", "pages", "left_in_turn", "next_turn", "run_seconds_left"]
