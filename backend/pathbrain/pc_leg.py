"""One turn of the nightly race measured on the PC alone.

When the PC's page loads decide the crown, the NAS's own pass before each turn decides nothing,
and it was about a third of the turn: 36 s before a 75 s round (read from the live install,
2026-12-27). With ``duel.nas_iterations_with_pc`` at 0 a turn is just the PC's round.

The run ends as ``RunStatus.PC_ONLY``, like an all-day one: the lab judges it, back to back as
ever, and the NAS rankings never see it. This module writes nothing to the firewall. It reads the
fingerprint before and after, and a run whose settings moved is failed, not judged.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal

from . import coordinator, crown_follower, desktop
from .database import session_scope
from .domain.lab import LabConfig
from .logging_config import get_logger
from .models import Run, RunStatus
from .providers import get_provider
from .runner import CANCELLED_PREFIX, clear_stop, stop_reason
from .session_runtime import FirewallUnavailable
from .settings_profile import fingerprint, normalize

log = get_logger("pc_leg")

_ENDED = {
    "off": "Testing on PCs was switched off.",
    "not_ready": "The PC was no longer free.",
    "not_started": "The PC didn't start.",
    "timed_out": "The PC took too long.",
    "abandoned": "The PC gave up on the test.",
}


def measure(label: str, notes: str, cfg: LabConfig, *, job_group: str,
            on_created: Callable[[int], None]) -> tuple[int, Literal["measured", "no_pc", "failed"]]:
    """Measure the profile on the firewall now. Returns the run and how it went: ``no_pc`` when the
    PC gave no round, so the NAS may measure instead; ``failed`` when it was cancelled or the
    settings moved, so nothing should. The reason is on the run."""
    settings: list[dict] | None = None
    before: str | None = None
    unread: str | None = None
    try:
        settings = normalize(get_provider().discover())
        before = fingerprint(settings)
    except FirewallUnavailable as exc:  # one lost turn, not a lost night
        unread = f"The settings could not be read, so nothing was measured. {exc}"
    with session_scope() as session:
        run = Run(label=label, notes=notes, status=RunStatus.RUNNING, iterations=1, job_group=job_group,
                  started_at=datetime.now(timezone.utc), settings=settings, settings_fingerprint=before)
        session.add(run)
        session.flush()
        run_id = run.id
    ended: Literal["measured", "no_pc", "failed"] = "failed"
    problem: str | None = "PathBrain hit an error during it."
    try:
        on_created(run_id)
        outcome = "unread" if unread else desktop.give_turn(
            run_id, cfg, stopped=lambda: stop_reason(run_id) is not None, beat=coordinator.beat)
        if outcome == "unread":
            problem = unread
        elif outcome == "stopped":
            problem = stop_reason(run_id) or f"{CANCELLED_PREFIX}."
        elif outcome != "measured":
            ended, problem = "no_pc", _ENDED[outcome]
        elif fingerprint(normalize(get_provider().discover())) != before:
            problem = "Firewall settings changed mid-run; measurement discarded."
        else:
            ended, problem = "measured", None
    except FirewallUnavailable as exc:
        problem = f"The settings could not be read again after it, so it was dropped. {exc}"
    finally:
        with session_scope() as session:
            run = session.get_one(Run, run_id)
            if run.status != RunStatus.RUNNING:
                ended, problem = "failed", run.error or "It was cancelled."  # the jobs menu closed it
            else:
                run.status = RunStatus.PC_ONLY if problem is None else RunStatus.FAILED
                run.error, run.finished_at = problem, datetime.now(timezone.utc)
        clear_stop(run_id)
    if problem is None and before is not None:
        crown_follower.notify_run_complete(before)
    else:
        log.warning("Run %s: the PC measured nothing: %s", run_id, problem)
    return run_id, ended


__all__ = ["measure"]
