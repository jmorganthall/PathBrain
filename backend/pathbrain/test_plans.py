"""What "Start a test" does for each length on the Devices page, as things stand now.

A PC joins an ordinary test only once nobody has used it for 5 minutes, so a short test on a PC in
use would end before it measured anything. The 1 and 5 minute tests therefore start on the PC
directly: at once when it is free, or after the person confirms when it is in use
(`forced_test`). The one exception is 5 minutes on a free PC, which is an ordinary test whose
time counts from when the PC starts (`current_test.SHORT_S`), so its loads count like any other.

The page shows these words and does what ``start`` says; it works nothing out itself.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import current_test, device_times, forced_test
from .device_times import RoundTimes
from .domain.devices import ShortMinutes, TestDevice, TestPlan
from .domain.lab import LabConfig
from .iteration_cost import estimate_ms
from .runner import CHUNK_ITERATIONS

LENGTHS = (1, 5, 15, 30, 60, 120)
#: How long a PC must be left alone before it joins an ordinary test (the extension's rule).
IDLE_MINUTES = 5
APART = "Its page loads count for the profile, but not in head-to-heads."


def _name(pc: TestDevice) -> str:
    return pc.name or "the unnamed PC"


def _short(minutes: ShortMinutes, cfg: LabConfig, took: RoundTimes) -> tuple[int, float]:
    """Page loads and seconds of a test that runs on the PC at once."""
    pages = device_times.pages(forced_test.round_of(minutes, cfg))
    rounds = forced_test.rounds_in(minutes, took.loading_s(pages))
    return rounds * pages, rounds * took.round_s(pages)


def _session(minutes: int, cfg: LabConfig, pass_s: float | None, took: RoundTimes | None) -> tuple[int | None, float | None]:
    """The PC's page loads and the seconds of an ordinary test with the PC in it from the start
    (``took`` None: the NAS alone). ``(None, None)``: no run was timed yet."""
    if pass_s is None:
        return (0 if took is None else None), None
    pages = device_times.pages(cfg) if took is not None else 0
    short = minutes * 60 <= current_test.SHORT_S
    test_s = pass_s * (1 if short else CHUNK_ITERATIONS) + (took.round_s(pages) if took is not None else 0.0)
    # A short test's time starts with the PC's first round, after the NAS's first pass.
    ends = minutes * 60 + (pass_s if short and took is not None else 0)
    rounds = current_test.rounds_until(ends, test_s)
    return rounds * pages, rounds * test_s


def plans(session: Session, pcs: list[TestDevice], cfg: LabConfig, *, token_set: bool) -> list[TestPlan]:
    """Every length, shortest first. ``pcs`` is best first."""
    on = cfg.enabled and token_set
    free = next((d for d in pcs if on and d.joins_next_test), None)
    used = next((d for d in pcs if on and d.state == "in_use" and cfg.device in (None, d.name)), None)
    busy = next((d for d in pcs if on and d.state == "measuring"), None)
    ms = estimate_ms(session)
    if busy is not None:
        return [TestPlan(minutes=m, start="unavailable" if m <= IDLE_MINUTES else "session", device=busy.name,
                         what=f"{_name(busy)} is measuring now. " + (
                             "You can start this when it is done." if m <= IDLE_MINUTES else "This starts after that test."))
                for m in LENGTHS]
    pc = free or used
    idle = device_times.times(session, pc.name, forced=False) if pc is not None else RoundTimes()
    forced = device_times.times(session, pc.name, forced=True) if pc is not None else RoundTimes()
    return [_plan(m, cfg, free, used, ms / 1000 if ms else None, idle, forced) for m in LENGTHS]


def _plan(minutes: int, cfg: LabConfig, free: TestDevice | None, used: TestDevice | None,
          pass_s: float | None, idle: RoundTimes, forced: RoundTimes) -> TestPlan:
    """``idle`` and ``forced``: what a round on that PC takes in each kind of test."""
    if free is not None and minutes == 1:
        loads, seconds = _short(1, cfg, forced)
        return TestPlan(minutes=1, start="quick", device=free.name, loads=loads, seconds=seconds,
                        what=f"A quick check on {_name(free)}, starting now. {APART}")
    if free is not None:
        loads, seconds = _session(minutes, cfg, pass_s, idle)
        first = "one pass on the NAS" if minutes * 60 <= current_test.SHORT_S else "the NAS"
        counted = f" The {minutes} minutes count from when it starts." if minutes * 60 <= current_test.SHORT_S else ""
        return TestPlan(minutes=minutes, start="session", device=free.name, loads=loads, seconds=seconds,
                        what=f"Runs on {first}, then on {_name(free)}, in turns.{counted}")
    _, alone_s = _session(minutes, cfg, pass_s, None)
    if used is not None and (minutes == 1 or minutes == 5):
        if used.cannot_force:
            if minutes == 1:
                return TestPlan(minutes=1, start="unavailable", device=used.name, loads=0,
                                what=f"{_name(used)} is in use and can't be interrupted. {used.cannot_force}")
            return TestPlan(minutes=minutes, start="session", loads=0, seconds=alone_s,
                            what=f"Runs on the NAS only: {_name(used)} is in use and can't be interrupted. {used.cannot_force}")
        loads, seconds = _short(minutes, cfg, forced)
        return TestPlan(minutes=minutes, start="confirm", device=used.name, loads=loads, seconds=seconds,
                        what=f"{_name(used)} is in use. Starting asks you first, then opens a tab group there right away, behind their own tab. {APART}")
    if used is not None:
        loads, seconds = _session(minutes - IDLE_MINUTES, cfg, pass_s, idle)
        return TestPlan(minutes=minutes, start="session", device=used.name, loads=loads,
                        seconds=seconds + IDLE_MINUTES * 60 if seconds is not None else None,
                        what=f"Runs on the NAS. {_name(used)} joins once nobody has used it for {IDLE_MINUTES} minutes.")
    if minutes == 1:
        return TestPlan(minutes=1, start="unavailable", loads=0, what="A quick check needs a PC that is connected.")
    return TestPlan(minutes=minutes, start="session", loads=0, seconds=alone_s, what="Runs on the NAS only.")
