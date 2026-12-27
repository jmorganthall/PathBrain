"""Run endpoints: trigger a benchmark suite."""
from __future__ import annotations

import re
import threading

from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import coordinator, current_test
from ..config_store import get_config
from ..database import get_session, session_scope
from .. import job_queue
from ..logging_config import get_logger
from ..models import Run, RunStatus
from ..runner import (
    CHUNK_ITERATIONS,
    MAX_ITERATIONS,
    create_run,
    execute_run,
    request_stop,
    run_chunk,
    teardown_plugins,
)

from ..schemas import CurrentTestStart, RunCreate, RunDetail
from .routes_results import _serialize_run

router = APIRouter()
log = get_logger("api.run")


def _locked_execute(run_id: int) -> None:
    """Execute a run holding the coordination lock, so a manual run queues behind
    (and never overlaps) any other firewall/benchmark session."""
    with coordinator.hold(f"run#{run_id}"):
        execute_run(run_id)


def _run_completed(run_id: int) -> bool:
    """Did ``run_id`` finish COMPLETE? (Cancelling the active chunk marks it FAILED, which
    is how a user stops an in-flight series.)"""
    with session_scope() as session:
        run = session.get(Run, run_id)
        return bool(run and run.status == RunStatus.COMPLETE)


def _locked_execute_series(
    first_run_id: int, total: int, label: str | None, notes: str | None, group: str
) -> None:
    """Execute a large manual run as a series of <=CHUNK_ITERATIONS runs under one held
    lock, so partial completion still persists each chunk. The first chunk row is created
    up front (and returned to the caller); the rest are created as we go. Every chunk is
    tagged with ``group`` so the jobs feed groups them under one parent line. Stops early
    if a chunk fails (the environment isn't stable, or the user cancelled the active
    chunk) — every completed chunk is already persisted."""
    n_chunks = (total + CHUNK_ITERATIONS - 1) // CHUNK_ITERATIONS
    with coordinator.hold(f"run-series#{first_run_id}"):
        # Keep the browser (Chromium) warm across every chunk (teardown=False) and close it
        # once when the series ends — so a long run pays the cold-start once, not per chunk.
        try:
            execute_run(first_run_id, teardown=False)
            prev_ok = _run_completed(first_run_id)
            done = CHUNK_ITERATIONS
            idx = 1
            while prev_ok and done < total:
                idx += 1
                iters = min(CHUNK_ITERATIONS, total - done)
                _run_id, prev_ok, _completed = run_chunk(
                    label=label,
                    notes=f"{notes or 'Manual run'} · part {idx}/{n_chunks}",
                    iterations=iters,
                    teardown=False,
                    job_group=group,
                    job_group_total=total,
                )
                done += iters
                if not prev_ok:
                    log.warning("Run series (from #%s): part %s failed; stopping early", first_run_id, idx)
                    break
        finally:
            teardown_plugins()


_SERIES_PART = re.compile(r" · part \d+/\d+$")


def resume_pending_runs() -> int:
    """Re-dispatch the manual runs a previous process left PENDING.

    Called from the lifespan **after** every engine's reconcile has restored the firewall
    (``reconcile_interrupted_runs`` keeps the young ones; see there). A pending run is one
    whose background task was waiting on the coordinator lock when the process died, so
    resuming it is exactly what it was doing: hold the lock, execute. The first chunk of a
    chunked series carries the series' group and total, so it resumes as the whole series
    (the later chunks are created as it goes, as ever); any other pending chunk runs alone.
    Returns how many were re-dispatched.
    """
    with session_scope() as session:
        rows = session.execute(
            select(Run.id, Run.label, Run.notes, Run.job_group, Run.job_group_total)
            .where(Run.status == RunStatus.PENDING)
            .order_by(Run.id)
        ).all()
    started = 0
    for rid, label, notes, group, total in rows:
        series_first = bool(group and group == f"run-series-{rid}" and total)
        if series_first:
            base_notes = _SERIES_PART.sub("", notes or "") or None
            target, args = _locked_execute_series, (rid, int(total), label, base_notes, group)
        else:
            target, args = _locked_execute, (rid,)
        threading.Thread(target=target, args=args, name=f"pathbrain-resume-run-{rid}", daemon=True).start()
        started += 1
        log.info("Resumed queued run %s after a restart%s", rid, " (series)" if series_first else "")
    return started


@router.get("/runs/{run_id}/verify-derivation")
def verify_run_derivation(run_id: int, session: Session = Depends(get_session)) -> dict:
    """Read-only integrity audit for one run: re-derive every metric from its immutable raw and
    diff against the stored value. ``consistent: true`` means the stored metrics reproduce exactly
    from raw under the current derivation (like-for-like preserved); ``drift`` lists any metric
    whose stored value predates the current derivation and was never re-derived."""
    from ..config import get_settings
    from ..runner import verify_run_derivation as _verify

    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if not run.results:
        raise HTTPException(status_code=400, detail=f"Run {run_id} has no stored raw to verify")
    return _verify(run, get_settings().artifact_dir)


@router.post("/runs/{run_id}/cancel", response_model=RunDetail)
def cancel_run(run_id: int, session: Session = Depends(get_session)) -> RunDetail:
    """Mark an in-progress run as failed (manual stop / unstick a hung run)."""
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if run.status in (RunStatus.RUNNING, RunStatus.PENDING):
        run.status = RunStatus.FAILED
        run.error = "Cancelled by user."
        run.finished_at = datetime.now(timezone.utc)
        session.commit()
        # The row is the record; this is what makes a RUNNING run actually stop — its loop
        # reads the request before its next iteration instead of finishing every one.
        request_stop(run_id, "Cancelled by user.")
    return _serialize_run(run)



# No ``response_model``: the body is a run *plus* the universal queue-placement block, and
# a response model would silently strip the half that says whether anything is happening.
@router.post("/run", status_code=202)
def trigger_run(
    payload: RunCreate,
    background: BackgroundTasks,
    session: Session = Depends(get_session),
) -> dict:
    """Create a run and execute it in the background. Returns the pending (first) run.

    A request over ``CHUNK_ITERATIONS`` is executed as a **series** of runs of at most
    ``CHUNK_ITERATIONS`` iterations each — so if a long series is interrupted, every
    completed chunk is still persisted instead of the whole thing being lost. The first
    chunk's row is returned here; the rest run sequentially under one held lock. The
    Dashboard tracks the *latest* run, so it follows the series as each chunk starts.
    """
    config = get_config(session)
    total = payload.iterations or int(config.get("iterations", 1) or 1)
    total = max(1, min(int(total), MAX_ITERATIONS))
    if total > CHUNK_ITERATIONS:
        first_id = create_run(
            label=payload.label,
            notes=f"{payload.notes or 'Manual run'} · part 1/"
            f"{(total + CHUNK_ITERATIONS - 1) // CHUNK_ITERATIONS}",
            iterations=CHUNK_ITERATIONS,
        )
        # The group id is derived from the first chunk's id; stamp it (and the series total)
        # onto that first chunk now that we know it, so the jobs feed can group the series.
        group = f"run-series-{first_id}"
        with session_scope() as s:
            r = s.get(Run, first_id)
            if r is not None:
                r.job_group = group
                r.job_group_total = total
        background.add_task(
            _locked_execute_series, first_id, total, payload.label, payload.notes, group
        )
        run = session.get(Run, first_id)
    else:
        run_id = create_run(label=payload.label, notes=payload.notes, iterations=total)
        background.add_task(_locked_execute, run_id)
        run = session.get(Run, run_id)
    if run is None:  # pragma: no cover - defensive
        raise HTTPException(status_code=500, detail="Run could not be created")
    # A manual run self-queues: the row exists immediately (the dashboard polls its id) and
    # its background task waits on the coordinator. It still reports the same placement
    # block as every other start path, so "did anything happen?" has one answer everywhere.
    status = job_queue.status()
    return {
        **_serialize_run(run).model_dump(),
        "queued": bool(status["busy"]),
        "ticket_id": None,
        "queue_position": None,
        "queue_ahead": status["queue_depth"] + (1 if status["busy"] else 0),
        "blocked_by": status["blocked_by"],
    }


@router.post("/current/test", status_code=202)
def start_current_test(payload: CurrentTestStart) -> dict:
    """Start a "test the current settings for X minutes" session: a time-boxed loop that
    benchmarks the live profile as-is (no firewall write) in short chunks until the timer
    is up. Returns the session status, or its place in the queue if the pipeline is busy."""
    try:
        submission = job_queue.submit(
            "current_test",
            f"Test current profile · {payload.minutes:g} min",
            spec={"minutes": payload.minutes},
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not submission.started:
        return {"id": None, "status": "queued", **submission.placement()}
    log.info("Test-current %s requested (%s min)", submission.result, payload.minutes)
    return {
        **(current_test.current() or {"id": submission.result, "status": "pending"}),
        **submission.placement(),
    }


@router.get("/current/test")
def get_current_test() -> dict:
    """The most recent test-current session (for status polling), or an empty payload."""
    return current_test.current() or {"status": None}


@router.post("/current/test/cancel")
def cancel_current_test() -> dict:
    """Ask the running test-current session to stop after its current chunk (data kept)."""
    cancelled = current_test.cancel()
    return {"cancelled": cancelled, "status": (current_test.current() or {}).get("status")}


@router.get("/runs/estimate")
def estimate_run(session: Session = Depends(get_session)) -> dict:
    """Estimate per-iteration duration (ms) — recent runs first, older history as fallback.

    The UI multiplies this by the chosen iteration count to show an ETA.
    Returns ``per_iteration_ms = null`` until at least one timed run exists.
    """
    from .. import device_times
    from ..iteration_cost import iteration_cost
    from ..lab import lab_config
    from ..runner import CHUNK_ITERATIONS

    cost = iteration_cost(session)
    config = get_config(session)
    pc_s = device_times.next_turn(session, lab_config(config))
    return {
        "per_iteration_ms": cost.ms,
        # What a PC adds to each run (a run of more than ``chunk_iterations`` is done as several),
        # from that PC's own past rounds. null: no PC would join.
        "pc_turn_ms": None if pc_s is None else pc_s * 1000.0,
        "chunk_iterations": CHUNK_ITERATIONS,
        "based_on_runs": cost.runs,
        # Recent-first with a fallback ladder (``iteration_cost``): which tier answered, how
        # many iterations it rests on, and how old the newest evidence is — so the UI can say
        # "from the last 30 minutes" or "from older history" instead of implying one number.
        "basis": cost.basis,
        "based_on_iterations": cost.iterations,
        "window_minutes": cost.window_minutes,
        "newest_age_s": cost.newest_age_s,
        "default_iterations": int(config.get("iterations", 1) or 1),
        "max_iterations": MAX_ITERATIONS,
    }
