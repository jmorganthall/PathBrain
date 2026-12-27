"""When a self-update may happen: never on top of a measurement unless a person says so.

An update recreates this container, so whatever is being measured dies with it. The night's
duel resumes, but the round in flight is lost, and the firewall sits on a contender's settings
until the new container restores the baseline. So "Update now" is refused while something runs,
and the person can have it wait instead: PathBrain then updates once, when the session ends.

Nothing here updates by itself. A wait exists only because someone asked for this one update,
it can be called off, and it is forgotten on a restart.

An update holds the pipeline while it is under way, so nothing starts in the seconds before the
container is replaced. It polls and takes the lock only when free rather than queueing for it:
a duel steps aside for a queued session between rounds, and that is exactly not the moment.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as NoAnswerYet
from contextlib import nullcontext
from datetime import datetime, timezone

from . import coordinator, job_queue, jobs, updates
from .domain.update import GateStatus, PressResult, UpdateMode
from .logging_config import get_logger

log = get_logger("update_gate")

POLL_S = 5.0
#: How long an accepted update keeps the pipeline closed. A pull and recreate is quicker; if
#: Watchtower had nothing to do, this is how long measuring pauses for it.
HOLD_S = 120.0
#: How long a press waits for Watchtower's answer. A refusal comes at once; an acceptance comes
#: only after it has replaced us, and a request still open then holds up our own shutdown until
#: Docker kills the process. So silence past this means it is happening.
ANSWER_S = 3.0
#: A wait nobody has seen the end of in this long is dropped rather than sprung on them.
WAIT_LIMIT_S = 24 * 3600.0

_lock = threading.Lock()
_waiting: tuple[str, threading.Event] | None = None  # (since when, set to call it off)
_error: str | None = None  # why the last waiting update did not happen
_release = threading.Event()

_ENGINES = {
    "duel": "a duel session",
    "sweep": "a shotgun sweep",
    "race": "a challenger race",
    "refresh": "a profile re-run",
    "profile_test": "a profile test",
    "current_test": "a test of the current profile",
    "baseline_test": "a baseline (SQM off) test",
}


def blockers() -> list[str]:
    """What an update would interrupt, in words. Queued jobs are not here: they survive."""
    found = []
    # Engines first: a duel that has stepped aside for a moment holds no lock but is not over.
    for kind, name in _ENGINES.items():
        if job_queue.kind_active(kind):
            found.append(name)
    owner = coordinator.owner()
    if owner and not found and owner != "update":
        found.append(coordinator.describe(owner) or owner)
    found += [j["label"] for j in jobs.list_jobs() if j["status"] == "running"]
    return found


def _press() -> PressResult:
    return PressResult(**updates.trigger_update())


def _attempt(*, force: bool = False) -> PressResult:
    """Take the pipeline, ask Watchtower, and keep the pipeline until we are replaced."""
    answer: Future[PressResult] = Future()
    _release.clear()

    def work() -> None:
        try:
            with nullcontext() if force else coordinator.try_hold("update"):
                # Asked again, now that nothing new can begin measuring.
                busy = [] if force else blockers()
                if busy:
                    answer.set_result(PressResult(busy=busy))
                    return
                result = _press()
                answer.set_result(result)
                if result.triggered and not force:
                    _release.wait(HOLD_S)
        except coordinator.CoordinatorBusy:
            answer.set_result(PressResult(busy=blockers() or ["another update"]))
        except Exception as exc:  # noqa: BLE001 — the caller is waiting for an answer
            log.exception("Update attempt failed")
            answer.set_result(PressResult(error=f"{type(exc).__name__}: {exc}"))

    threading.Thread(target=work, name="self-update", daemon=True).start()
    try:
        return answer.result(timeout=ANSWER_S)
    except NoAnswerYet:
        return PressResult(triggered=True, detail="Watchtower is fetching the new build.")


def _wait(cancel: threading.Event) -> None:
    global _waiting, _error
    deadline = time.monotonic() + WAIT_LIMIT_S
    error = "The update waited a day without a free moment, so it was dropped."
    while time.monotonic() < deadline:
        if cancel.is_set():
            return
        if not blockers():
            result = _attempt()
            if not result.busy:
                error = None if result.triggered else result.error
                break
        cancel.wait(POLL_S)
    with _lock:
        if _waiting is not None and _waiting[1] is cancel:
            _waiting, _error = None, error
    if error:
        log.warning("Waiting update did not happen: %s", error)


def request(mode: UpdateMode) -> PressResult:
    """Handle one press: ``now``, ``when_idle`` or ``force``. See the route for the answers."""
    global _waiting, _error
    if mode == "force":
        log.warning("Update forced over: %s", ", ".join(blockers()) or "nothing")
        return _attempt(force=True)
    if not updates.self_update_config()["configured"]:
        return _press()  # records the press and says what is missing
    busy = blockers()
    if not busy:
        result = _attempt()
        if not result.busy:
            if result.triggered:
                cancel()
            return result
        busy = result.busy
    if mode != "when_idle":
        return PressResult(busy=busy, error=f"Not updated: {', '.join(busy)} is running and would be cut off.")
    with _lock:
        _error = None
        if _waiting is None:
            stop = threading.Event()
            _waiting = (datetime.now(timezone.utc).isoformat(), stop)
            threading.Thread(target=_wait, args=(stop,), name="update-wait", daemon=True).start()
            log.info("Update will run after: %s", ", ".join(busy))
    return PressResult(waiting=True, busy=busy, detail=f"PathBrain will update when {', '.join(busy)} finishes.")


def waiting() -> bool:
    """Is an update waiting for the pipeline to come free?"""
    return _waiting is not None


def cancel() -> bool:
    """Call off a waiting update. False when none was waiting."""
    global _waiting
    with _lock:
        if _waiting is None:
            return False
        _waiting[1].set()
        _waiting = None
    log.info("Waiting update called off")
    return True


def status() -> GateStatus:
    """For the top bar: what is running, and whether an update is waiting for it."""
    with _lock:
        waiting, error = _waiting, _error
    return GateStatus(update_busy=blockers(), update_waiting_since=waiting[0] if waiting else None,
                      update_wait_error=error)


def _reset_for_tests() -> None:
    global _error
    cancel()
    _release.set()
    _error = None
