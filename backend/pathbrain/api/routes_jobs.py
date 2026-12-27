"""Unified "running jobs" feed for the top-right status dropdown.

Merges two sources into one list the UI can poll:

* in-process background jobs (``jobs.py``) — the re-grade / re-score / re-derive
  passes, with live progress + recent history;
* read-only **adapters** that synthesize a job entry from each existing tracker that
  already runs work on its own thread + DB row — benchmark runs, the Shotgun Sweep,
  profile tests, and experiments — so the dropdown shows *everything* happening, not
  just the score jobs.

The adapters don't change those subsystems; they just read state they already expose.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import (
    baseline_test,
    blind_ab,
    challenger,
    current_test,
    desktop,
    device_times,
    duel,
    forced_test,
    jobs,
    profile_names,
    job_queue,
    profile_test,
    refresh,
    sweep,
)
from ..config_store import get_config
from ..database import get_session
from ..domain.lab import LabConfig
from ..lab import lab_config
from ..logging_config import get_logger
from ..models import Experiment, ExperimentStatus, Run, RunStatus, Sweep, SweepStatus
from ..runner import CHUNK_ITERATIONS

log = get_logger("api.jobs")
router = APIRouter()


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _call_sign(session: Session, fingerprint: str | None) -> str | None:
    """The profile's **call sign** ("Speedy Sloth"), or None.

    A job about a profile is read in a 380px dropdown, and the technical label is a full
    settings summary — *"Download: 880Mbit q3550 t3 i60 ecn | Upload: 880Mbit q500 t3 i60
    ecn"* — which wraps over three lines and, worse, doesn't say **which profile** without
    the reader decoding it. That's exactly the problem call signs exist to solve, and every
    other view already leads with one; the jobs feed was the last place still printing raw
    settings at people.

    Resolved by **fingerprint**, like the duel tape and the standings, so a profile renamed
    since the job started reads under today's name rather than a label frozen at launch.
    Best-effort: naming must never be the reason the jobs feed fails.
    """
    if not fingerprint:
        return None
    try:
        return profile_names.names_for(session, [fingerprint]).get(fingerprint)
    except Exception:  # noqa: BLE001 — a cosmetic lookup can't break the feed
        log.debug("Jobs feed: could not resolve a call sign", exc_info=True)
        return None


def _per_iteration_estimate(session: Session) -> float | None:
    """The cost of one iteration (ms) for the ``measured`` basis — recent runs first, older
    history as a fallback, iteration-weighted median (``iteration_cost``). The one number
    every countdown here multiplies out, so all of them move together the moment the work
    changes shape."""
    from ..iteration_cost import estimate_ms

    return estimate_ms(session)


def _fmt_eta(ms: float) -> str:
    secs = max(0, round(ms / 1000))
    if secs < 60:
        return f"~{secs}s left"
    return f"~{secs // 60}m {secs % 60:02d}s left"


def _as_dt(value) -> datetime | None:
    """A datetime from either a datetime or an ISO string — adapters carry both."""
    if value is None or isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    if dt is not None and dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _elapsed_ms(started_at) -> float | None:
    """How long ago a job started, in milliseconds — or None if it hasn't, or can't say."""
    start = _as_dt(started_at)
    if start is None:
        return None
    return max(0.0, (datetime.now(timezone.utc) - start).total_seconds() * 1000.0)


class Eta(NamedTuple):
    """What is known about how long a job has left, and how long one step of it takes.

    ``unit_ms`` rides along with the countdown rather than being computed separately
    because it is *already* the number the countdown is built from — the measured
    per-iteration cost, or the job's own observed rate. Deriving it twice is how the bar
    and the countdown would come to disagree about the same job, each insisting on its own
    idea of how fast the work is going.
    """

    ms: float | None
    basis: str | None
    #: Expected duration of ONE unit of this job's work (an iteration, a variant, a
    #: profile), or None when the job has no units to speak of (a time-boxed window) or
    #: none has finished yet. This is what lets the progress bar advance *within* a unit
    #: instead of standing still until the counter ticks.
    unit_ms: float | None = None
    #: The full length of a **time-boxed** job's window, or None for a job made of units.
    #:
    #: A duel session, a challenger race and "test current for 20 minutes" have no unit
    #: count to burn down — they run until their window closes — so they reported
    #: ``total: None`` and the client had nothing to draw but an indeterminate bar, the one
    #: that sweeps side to side forever saying only "something is happening". That is the
    #: least informative thing on screen for the job that runs the longest: a duel window
    #: is a *night*, and the reader's question is how much of it is left.
    #:
    #: The window answers it exactly, and it is the same fact the ``scheduled`` countdown
    #: is built from — the deadline — so the bar and the countdown are again two views of
    #: one number rather than two opinions. ``ms`` is what remains; this is what it remains
    #: *of*, and the fraction between them is real measured progress: not an estimate of
    #: work done, but the share of the agreed window already spent.
    window_ms: float | None = None


def _eta_ms(
    *,
    started_at=None,
    budget_s: float | None = None,
    remaining_units: float | None = None,
    per_unit_ms: float | None = None,
    current: float | None = None,
    total: float | None = None,
    queued: bool = False,
) -> Eta:
    """``(milliseconds remaining, how we know, what one unit costs, how long the window is)``.

    One rule for every kind, and one rule for both readings: the countdown and the progress
    bar are two views of the same estimate, so they are decided here together rather than
    each working out privately how fast the job is going.

    "How long until this finishes?" is the question a progress bar is standing in for and
    usually can't answer: 3/40 tells you nothing about whether to wait or walk away. Three
    ways to answer it, best first, because they are not equally trustworthy and the display
    says which one it used:

    * ``scheduled`` — the job is **time-boxed** (a duel window, a challenger race, "test
      current for 20 minutes"). Its finish time isn't estimated at all, it's a deadline.
      This kind reports its ``window_ms`` too, because a job with no units still has
      progress — the share of its window already spent — and without the window's length
      the client can only draw the indeterminate bar, which says the same thing at minute
      one of a duel as at minute three hundred.
    * ``measured`` — units of known cost remain: iterations left × the per-iteration time
      measured over recent completed runs. The unit is the same one the work is made of.
    * ``observed`` — nothing is known up front, so extrapolate this job's own rate:
      elapsed ÷ done × remaining. Needs one completed unit before it says anything, and
      it self-corrects as the job goes.

    A **queued** job — one that exists but is still waiting on the coordination lock — gets
    none of those, because all three answer "when does this finish?" and that is precisely
    what nobody knows: the job's clock has not started, and how long the current lock holder
    keeps running is its own open question. What *is* known is how much work the job will be
    **once it starts**, so that is what ``queued`` reports: a duration of work, not a
    countdown, flagged so the display shows it standing still. Counting it down from now is
    the one answer guaranteed to be wrong — every second spent waiting would silently eat an
    estimate of time that hasn't begun to elapse, and a long enough queue would show
    "finishing…" for a job that never ran a single iteration.

    ``None`` when a job genuinely can't be estimated (no deadline, no unit cost, no progress
    yet) — the display then says so, because a fabricated countdown is worse than no
    countdown: it is the one number a user would actually plan around.
    """
    now = datetime.now(timezone.utc)
    start = _as_dt(started_at)

    if queued:
        # Not started: report the size of the work, never a countdown (see the docstring).
        # No unit cost is reported while queued: nothing is running, so there is no unit
        # in progress for the bar to advance through. It creeps once the job starts.
        if budget_s:
            return Eta(max(0.0, float(budget_s) * 1000.0), "queued")
        if remaining_units is not None and per_unit_ms:
            return Eta(max(0.0, float(remaining_units) * float(per_unit_ms)), "queued")
        return Eta(None, None)

    if budget_s and start is not None:
        window_ms = float(budget_s) * 1000.0
        left = (start + timedelta(seconds=float(budget_s)) - now).total_seconds() * 1000.0
        # A time-boxed job burns a window, not units — there is nothing to step through,
        # so no `unit_ms`. But the window itself is progress, and precisely measured: the
        # share of it already spent is a fact, not an extrapolation. Reporting the window
        # alongside the remainder is what lets the bar say so instead of falling back to
        # the indeterminate sweep it used to show for every job of this kind.
        return Eta(max(0.0, left), "scheduled", None, window_ms)

    if remaining_units is not None and per_unit_ms:
        return Eta(
            max(0.0, float(remaining_units) * float(per_unit_ms)), "measured", float(per_unit_ms)
        )

    if start is not None and current and total and total > current:
        elapsed_ms = (now - start).total_seconds() * 1000.0
        if elapsed_ms > 0:
            unit_ms = elapsed_ms / float(current)
            return Eta(unit_ms * (float(total) - float(current)), "observed", unit_ms)

    return Eta(None, None)


#: A holder quiet for longer than this is *reported* as stalled. Well past any normal gap
#: between beats (a browser probe over several URLs is seconds, not minutes) and well short
#: of ``coordinator.STALE_HOLDER_S``, so the feed says "stalled" while there is still time
#: to look, rather than only after the eviction has already happened.
STALL_REPORT_S = 300.0


def _stalled_ms(owner_label: str) -> float | None:
    """How long this job has been the *silent* holder of the pipeline, if it is.

    The jobs feed's one job is to answer "what is happening?", and its worst failure is
    answering confidently when nothing is: a time-boxed job past its deadline reads
    "finishing…" forever, which is exactly what a wedged duel looked like all night. A
    holder that has shown no progress is the one thing the feed can say for certain.
    """
    from .. import coordinator

    if coordinator.owner() != owner_label:
        return None
    quiet = coordinator.stalled_for()
    if quiet is None or quiet < STALL_REPORT_S:
        return None
    return round(quiet * 1000.0)


def _with_eta(
    entry: dict,
    eta: Eta,
    *,
    queued: bool = False,
    stalled_ms: float | None = None,
) -> dict:
    """Attach the ETA to a job entry.

    Deliberately a **number of milliseconds remaining**, not a formatted string and not an
    absolute timestamp. A string can't be counted down; an absolute server timestamp would
    be read against the *browser's* clock, so any skew between the two lands straight in the
    number. A duration is skew-free: the client anchors it to its own clock the moment it
    arrives and ticks from there, and the next poll re-anchors it.
    """
    ms, basis, unit_ms, window_ms = eta
    entry["eta_ms"] = None if ms is None else round(ms)
    entry["eta_basis"] = basis
    # How long one unit of this job takes. The client needs it because `current`/`total`
    # alone can only move the bar at unit boundaries: on a job whose unit is a benchmark
    # iteration that is a bar sitting dead still for half a minute and then jumping, which
    # reads as a hang. With the unit cost it can advance *through* the unit in progress and
    # hold at its edge until the counter confirms it — progress that is always moving and
    # still never claims a step the job hasn't taken.
    entry["unit_ms"] = None if unit_ms is None else round(unit_ms)
    # How long this job's window is, for the time-boxed kinds that have no units at all.
    # Without it those jobs — the duel ladder above all, which runs longest and so is
    # looked at most — could only ever draw the indeterminate bar, which reports the same
    # thing whether the session is five minutes or five hours from its deadline. With it
    # the bar is the window: elapsed over agreed, ticking on the client's own clock beside
    # the countdown it shares a deadline with.
    entry["window_ms"] = None if window_ms is None else round(window_ms)
    # Whether the job has started is stated by the caller, never inferred from the basis: a
    # queued job whose work can't be priced at all has no basis to read it off, and that is
    # exactly the job whose (absent) countdown would otherwise look like a running one's.
    # It decides whether the client ticks the number or shows it standing still.
    entry["queued"] = queued
    # Silence, measured. A number rather than a flag, because "stuck for four minutes" and
    # "stuck since last night" call for different reactions.
    entry["stalled_ms"] = stalled_ms
    return entry


def _lab_config(session: Session) -> LabConfig:
    return lab_config(get_config(session))


def _run_eta(session: Session, r: Run, est: float | None) -> Eta | None:
    """A run's time left when a PC is part of it, or None when the NAS measures alone.

    The passes of the NAS are only the first half of such a run: without the PC's turn, priced
    from that PC's own past rounds (`device_times`), the countdown reached "finishing…" with
    minutes to go."""
    cfg = _lab_config(session)
    if r.status == RunStatus.RUNNING and forced_test.active():
        test = forced_test.current()
        left = test.seconds_left if test is not None else None
        return Eta(None, None) if left is None else Eta(left * 1000.0, "measured")
    pc_s = device_times.next_turn(session, cfg)
    if desktop.turn_run_id() != r.id and (pc_s is None or not est):
        return None
    if r.status != RunStatus.RUNNING:
        return Eta((r.iterations or 1) * (est or 0.0) + (pc_s or 0.0) * 1000.0, "queued")
    left_s, spent = device_times.run_seconds_left(session, r, cfg), _elapsed_ms(r.started_at)
    if left_s is None or spent is None:
        return None
    # A window, not iterations: the bar would sit at 100% for the PC's whole turn.
    return Eta(left_s * 1000.0, "measured", None, spent + left_s * 1000.0)


def _run_entry(session: Session, r: Run, est: float | None, holder: str | None, parent_id: str | None) -> dict:
    """One active benchmark run as a job entry — either a standalone run (parent_id None) or a
    chunk nested under its broader job (parent_id = the group id)."""
    done, total = r.iterations_completed or 0, r.iterations or 1
    if r.status == RunStatus.RUNNING:
        message = f"iteration {min(done + 1, total)}/{total}"
        turn = desktop.turn()
        if turn is not None and turn.run_id == r.id:
            message = f"measuring on {turn.device or 'the unnamed PC'}"
    else:  # PENDING — queued behind the coordination lock; say what it's waiting on.
        message = f"queued — waiting for {holder}" if holder else "queued"
    queued = r.status != RunStatus.RUNNING
    eta = _run_eta(session, r, est) or _eta_ms(
        # Only a run that has actually started has a clock to count down: `started_at` is
        # written at the PENDING → RUNNING transition, so falling back to `created_at` here
        # would time a queued run from the moment it joined the queue.
        started_at=r.started_at,
        remaining_units=max(0, total - done),
        per_unit_ms=est,
        current=done,
        total=total,
        queued=queued,
    )
    return _with_eta({
        "id": f"run-{r.id}",
        "kind": "run",
        "label": r.label or f"Benchmark run #{r.id}",
        "status": "running",
        "current": done,
        "total": total,
        "message": message,
        "error": None,
        "href": f"/runs/{r.id}",
        "parent_id": parent_id,
        # Cancelling a chunk marks it FAILED, which also stops its series (the driver breaks
        # on a failed chunk) — so this is both "cancel this chunk" and, for a chunk, the
        # mechanism behind a parent's "cancel the whole job".
        "cancel_url": f"/runs/{r.id}/cancel",
        "started_at": _iso(r.started_at or r.created_at),
        "finished_at": None,
    }, eta, queued=queued)


def _series_parent(session: Session, group: str, children: list[Run]) -> dict:
    """Synthesize a parent line for a manual run *series* (which has no DB row of its own):
    aggregate progress across all its chunks, and a cancel that stops the whole series."""
    total = next((c.job_group_total for c in children if c.job_group_total), None)
    # Sum completed iterations across ALL chunks of the group (incl. already-finished ones,
    # which aren't in `children` — those are only the active chunks), for true progress.
    done = session.execute(
        select(func.coalesce(func.sum(Run.iterations_completed), 0)).where(Run.job_group == group)
    ).scalar_one()
    n_chunks = session.execute(
        select(func.count(Run.id)).where(Run.job_group == group)
    ).scalar_one()
    label = next((c.label for c in children if c.label), None) or "Manual run"
    active_child = children[0].id if children else None
    msg = f"{done}/{total} iteration(s)" if total else f"{done} iteration(s)"
    started = children[0].started_at or children[0].created_at if children else None
    est = _per_iteration_estimate(session)
    # The series is queued until one of its chunks is actually running — the whole series
    # waits on a single lock hold, so no chunk starts before the series does.
    queued = not any(c.status == RunStatus.RUNNING for c in children)
    eta = _eta_ms(
        started_at=next((c.started_at for c in children if c.status == RunStatus.RUNNING), None),
        remaining_units=max(0, (total or 0) - int(done)) if total else None,
        per_unit_ms=est,
        current=int(done),
        total=total,
        queued=queued,
    )
    pc_s = device_times.next_turn(session, _lab_config(session))
    if pc_s is not None and total and est:
        # Every chunk still to run has a turn of the PC's, and so has the one running now.
        now_on = next((c for c in children if c.status == RunStatus.RUNNING), None)
        this = _run_eta(session, now_on, est) if now_on is not None else None
        passes = max(0, total - int(done)) - (max(0, (now_on.iterations or 1) - (now_on.iterations_completed or 0)) if now_on is not None else 0)
        later = passes * est + math.ceil(passes / CHUNK_ITERATIONS) * pc_s * 1000.0
        eta = eta._replace(ms=later + ((this.ms or 0.0) if this is not None else 0.0))
    return _with_eta({
        "id": group,
        "kind": "run_series",
        "label": label,
        "status": "running",
        "current": int(done),
        "total": total,
        "message": f"{msg} · {n_chunks} chunk(s)",
        "error": None,
        "href": None,
        "parent_id": None,
        # Cancelling the active chunk fails it, which stops the series (see _run_entry).
        "cancel_url": f"/runs/{active_child}/cancel" if active_child else None,
        "started_at": _iso(started),
        "finished_at": None,
    }, eta, queued=queued)


def _active_run_jobs(session: Session) -> list[dict]:
    from .. import coordinator

    runs = session.scalars(
        select(Run).where(Run.status.in_([RunStatus.RUNNING, RunStatus.PENDING])).order_by(Run.id)
    ).all()
    est = _per_iteration_estimate(session)
    holder = coordinator.owner()
    out: list[dict] = []
    # Group the active runs: standalone runs are top-level; chunked runs nest under the broader
    # job (an engine adapter parent for profile_test/current_test/baseline_test whose id matches
    # the group, or a synthesized parent for a manual "run-series").
    grouped: dict[str, list[Run]] = {}
    for r in runs:
        if r.job_group:
            grouped.setdefault(r.job_group, []).append(r)
        else:
            out.append(_run_entry(session, r, est, holder, parent_id=None))
    for group, children in grouped.items():
        for c in children:
            out.append(_run_entry(session, c, est, holder, parent_id=group))
        # Engine groups already emit their own parent (matching id); only the manual series
        # needs one synthesized here.
        if group.startswith("run-series-"):
            out.append(_series_parent(session, group, children))
    return out


def _active_sweep_job(session: Session) -> list[dict]:
    sweep_id = sweep.active_sweep_id()
    if sweep_id is None:
        return []
    sw = session.get(Sweep, sweep_id)
    if sw is None:
        return []
    done, total = sw.completed_variants or 0, sw.total_variants or 0
    queued = sw.status == SweepStatus.PENDING
    eta = _eta_ms(started_at=sw.started_at, current=done, total=total, queued=queued)
    return [
        _with_eta({
            "id": f"sweep-{sw.id}",
            "kind": "sweep",
            "label": "Shotgun sweep",
            "status": "running",
            "current": done,
            "total": total,
            "message": (
                "queued — waiting for the pipeline"
                if queued
                else f"variant {min(done + 1, total)}/{total}" if total else "starting…"
            ),
            "error": None,
            "href": "/sweep",
            "parent_id": None,
            "cancel_url": f"/sweep/{sw.id}/cancel",
            "started_at": _iso(sw.started_at or sw.created_at),
            "finished_at": None,
        }, eta, queued=queued)
    ]


@router.get("/queue")
def queue_status() -> dict:
    """What holds the pipeline and everything waiting behind it — the one "can I start?" read.

    Every "Run this" button asks this before submitting, so a busy pipeline can be a
    "queue this?" question instead of a surprise, and so the answer is worded the same
    whichever button is asking.
    """
    return job_queue.status()


@router.post("/queue/{ticket_id}/cancel")
def cancel_queued_job(ticket_id: int) -> dict:
    """Drop a queued job before it starts.

    Free by construction: a queued job has applied nothing and written nothing, so it
    simply leaves the line. A job that has already started is cancelled through its own
    engine, which owns the baseline it has to restore.
    """
    cancelled = job_queue.cancel(ticket_id)
    return {"cancelled": cancelled, "ticket_id": ticket_id, **job_queue.status()}


def _queued_ticket_entries() -> list[dict]:
    """Queued jobs as feed entries, so waiting work is as visible as running work.

    A job nobody can see is indistinguishable from a button that did nothing — which is
    the whole reported problem. These carry no progress and no ETA on purpose: nothing has
    started, so there is nothing to count down, and the size of the wait depends on a
    holder whose own finish time is its own open question.
    """
    entries: list[dict] = []
    for t in job_queue.pending():
        position = t["queue_position"]
        place = "next up" if position == 1 else f"#{position} in the queue"
        entries.append({
            "id": f"queued-{t['ticket_id']}",
            "kind": t["kind"],
            "label": t["label"],
            "detail": None,
            "status": "running",   # the feed's word for "not finished"
            "current": None,
            "total": None,
            "message": f"Queued — {place}" + (" · resumed after a restart" if t.get("resumed") else ""),
            "error": None,
            "href": None,
            "parent_id": None,
            "cancel_url": f"/queue/{t['ticket_id']}/cancel",
            "started_at": t["submitted_at"],
            "finished_at": None,
            "queued": True,
            "eta_ms": None,
            "eta_basis": "queued",
            "unit_ms": None,
            "window_ms": None,
            "stalled_ms": None,
        })
    # A queued job whose validation only failed when its turn came — the error nobody was
    # there to receive.
    for f in job_queue.recent_failures():
        entries.append({
            "id": f"queued-failed-{f['ticket_id']}",
            "kind": f["kind"],
            "label": f["label"],
            "detail": None,
            "status": "failed",
            "current": None,
            "total": None,
            "message": "Could not start when its turn came",
            "error": f["error"],
            "href": None,
            "parent_id": None,
            "cancel_url": None,
            "started_at": f["started_at"],
            "finished_at": f["started_at"],
            "queued": False,
            "eta_ms": None,
            "eta_basis": None,
            "unit_ms": None,
            "window_ms": None,
            "stalled_ms": None,
        })
    return entries


def _profile_test_entry(session: Session, t: dict) -> dict:
    """One profile test as a jobs-feed entry (running, queued, or just finished)."""
    status = t.get("status")
    # The call sign names the profile under test; the technical settings summary rides along
    # as `detail` (a tooltip) rather than in the line, since it is what made this unreadable.
    name = _call_sign(session, t.get("fingerprint"))
    detail = t.get("label")
    # Say what actually runs. A profile test is either a top-up to the confidence minimum
    # or an explicit count (5 for a quick "did this go anywhere?", any number from the
    # dialog), and the row can't tell which — so it names the count, which is true of both,
    # rather than "to minimum", which was true of neither for a 5-iteration test.
    iters = t.get("iterations")
    what = f"{iters} iteration{'' if iters == 1 else 's'}" if iters else "profile test"
    label = f"Test profile · {what}: {name or detail or t.get('fingerprint')}"
    # Every profile test cancels by id: with a queue there is more than one on screen, and
    # the feed's cancel posts a URL with no body to say which.
    cancel_url = f"/settings/test-profile/{t['id']}/cancel"
    if status in ("running", "pending"):
        queued = status == "pending"
        # Progress lived only in the stage sentence ("part 1/1 (0/5 done)"), so the bar was
        # indeterminate and there was no ETA at all. The test's chunks carry
        # job_group="profile_test-<id>" and their own completed-iteration counts, which is
        # the same aggregation the manual-run series does — real progress, and a unit whose
        # cost we already measure.
        done = session.execute(
            select(func.coalesce(func.sum(Run.iterations_completed), 0))
            .where(Run.job_group == f"profile_test-{t['id']}")
        ).scalar_one()
        total = t.get("iterations")
        eta = _eta_ms(
            started_at=t.get("started_at"),
            remaining_units=max(0, (total or 0) - int(done)) if total else None,
            per_unit_ms=_per_iteration_estimate(session),
            current=int(done),
            total=total,
            queued=queued,
        )
        # A queued test says where it is in the line and what is in front of it — the
        # question someone actually has when they pressed a button and nothing happened.
        position = t.get("queue_position")
        if queued:
            blocker = t.get("lock_owner_label") or t.get("lock_owner")
            message = t.get("stage") or "queued"
            if position:
                place = "next up" if position == 1 else f"#{position} in the queue"
                message = f"Queued — {place}" + (f", behind {blocker}" if blocker else "")
        else:
            message = t.get("stage") or f"running {t.get('iterations')} iteration(s)"
        return _with_eta({
            "id": f"profile_test-{t['id']}",
            "kind": "profile_test",
            "label": label,
            "detail": detail,
            "status": "running",
            "current": int(done),
            "total": total,
            # The live step readout (snapshot → apply → verify → benchmark → restore).
            "message": message,
            "error": None,
            "href": "/settings",
            "parent_id": None,
            "cancel_url": cancel_url,
            "started_at": t.get("started_at") or t.get("created_at"),
            "finished_at": None,
        }, eta, queued=queued)
    failed = status == "failed"
    cancelled = status == "cancelled"
    return {
        "id": f"profile_test-{t['id']}",
        "kind": "profile_test",
        "label": label,
        "detail": detail,
        "status": "failed" if failed else "succeeded",
        "current": None,
        "total": t.get("iterations"),
        "message": t.get("stage")
        or ("failed" if failed else "cancelled" if cancelled else "done — baseline restored"),
        "error": t.get("error") if failed else None,
        "href": "/settings",
        "parent_id": None,
        "cancel_url": None,
        "started_at": t.get("started_at") or t.get("created_at"),
        "finished_at": t.get("finished_at"),
    }


def _active_profile_test_job(session: Session) -> list[dict]:
    """Every unfinished profile test as job entries — the running one plus the whole queue.

    Profile tests queue, so there can be several at once, and showing only the newest was
    the reason a queued test read as "nothing happened": the row existed, the worker was
    waiting on the pipeline, and the feed said nothing about it. A test that has *finished*
    is kept for a short window after the queue empties, so a fast failure (the firewall
    rejecting a field) stays visible with its error instead of blinking out.
    """
    live = profile_test.active_tests()
    if live:
        return [_profile_test_entry(session, t) for t in live]
    t = profile_test.current()
    if not t:
        return []
    if t.get("status") in ("running", "pending"):
        # Claimed by the worker but not yet listed (a race with the row write); show it.
        return [_profile_test_entry(session, t)]
    if not _finished_recently(t.get("finished_at"), minutes=5):
        return []
    return [_profile_test_entry(session, t)]


def _finished_recently(finished_at_iso: str | None, minutes: int) -> bool:
    """True if an ISO timestamp is within the last ``minutes`` (best-effort; False on parse
    failure so a bad value simply drops the entry rather than pinning it forever)."""
    if not finished_at_iso:
        return False
    try:
        ts = datetime.fromisoformat(finished_at_iso)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ts) <= timedelta(minutes=minutes)
    except (ValueError, TypeError):
        return False


def _baseline_per_iteration() -> float | None:
    """The baseline test's per-iteration cost is the same benchmark as any other run — but it
    is measured on the *unshaped* link, so it is not necessarily the same duration. Without a
    separate history to draw on, reuse the general estimate; the observed-rate fallback takes
    over the moment one iteration has actually completed, which is the more honest number."""
    return None


def _active_current_test_job(session: Session) -> list[dict]:
    if not current_test.active():
        return []
    t = current_test.current()
    if not t or t.get("status") not in ("running", "pending"):
        return []
    mins = int((t.get("duration_s") or 0) // 60)
    collected = t.get("iterations_run") or 0
    queued = t.get("status") == "pending"
    eta = _eta_ms(started_at=t.get("started_at"), budget_s=t.get("duration_s"), queued=queued)
    left_s, began = t["seconds_left"], _elapsed_ms(t["started_at"])
    if not queued and left_s is not None and began is not None:
        # The round in progress at the deadline is still finished, so the test outlasts it.
        eta = Eta(left_s * 1000.0, "measured", None, began + left_s * 1000.0)
    return [
        _with_eta({
            "id": f"current_test-{t['id']}",
            "kind": "current_test",
            "label": f"Test current: {_call_sign(session, t.get('fingerprint')) or t.get('label') or 'live profile'}",
            "detail": t.get("label"),
            "status": "running",
            "current": collected,
            "total": None,
            "message": f"{mins} min on the live profile · {collected} iteration(s) collected",
            "error": None,
            "href": "/",
            "parent_id": None,
            "cancel_url": "/current/test/cancel",
            "started_at": t.get("started_at") or t.get("created_at"),
            "finished_at": None,
        }, eta, queued=queued)
    ]


def _active_baseline_test_job() -> list[dict]:
    """The most recent baseline (SQM off) test — shown while running/pending AND for a short
    window after it finishes, so a failure stays visible with its error and stage readout."""
    t = baseline_test.current()
    if not t:
        return []
    status = t.get("status")
    label = f"Baseline · SQM off ({t.get('trigger') or 'manual'})"
    if status in ("running", "pending"):
        done_iters = t.get("iterations_run") or 0
        total_iters = t.get("iterations")
        eta = _eta_ms(
            started_at=t.get("started_at"),
            remaining_units=max(0, (total_iters or 0) - done_iters) if total_iters else None,
            per_unit_ms=_baseline_per_iteration(),
            current=done_iters,
            total=total_iters,
            queued=status == "pending",
        )
        return [
            _with_eta({
                "id": f"baseline_test-{t['id']}",
                "kind": "baseline_test",
                "label": label,
                "status": "running",
                "current": t.get("iterations_run") or 0,
                "total": t.get("iterations"),
                "message": t.get("stage") or "running",
                "error": None,
                "href": "/baseline",
                "parent_id": None,
                "cancel_url": "/baseline/test/cancel",
                "started_at": t.get("started_at") or t.get("created_at"),
                "finished_at": None,
            }, eta, queued=status == "pending")
        ]
    if not _finished_recently(t.get("finished_at"), minutes=5):
        return []
    failed = status == "failed"
    return [
        {
            "id": f"baseline_test-{t['id']}",
            "kind": "baseline_test",
            "label": label,
            "status": "failed" if failed else "succeeded",
            "current": t.get("iterations_run") or 0,
            "total": t.get("iterations"),
            "message": t.get("stage") or ("failed" if failed else "done — SQM restored"),
            "error": t.get("error") if failed else None,
            "href": "/baseline",
            "parent_id": None,
            "cancel_url": None,
            "started_at": t.get("started_at") or t.get("created_at"),
            "finished_at": t.get("finished_at"),
        }
    ]


def _experiment_window_close_ms(session: Session) -> float | None:
    """Milliseconds until the experimentation window closes, in the container's local time.

    An experiment has no unit count to burn down — it interleaves candidates for as long as
    it is allowed to — so the only truthful answer to "when is this done?" is the window's
    own closing hour, which is exactly when the engine restores the baseline. Window hours
    are local (the same clock ``scheduler`` gates on), and ``start > end`` means overnight.
    """
    from ..config_store import get_config

    window = ((get_config(session).get("experiment", {}) or {}).get("window", {}) or {})
    end_hour = window.get("end_hour")
    if end_hour is None:
        return None
    now = datetime.now().astimezone()
    close = now.replace(hour=int(end_hour) % 24, minute=0, second=0, microsecond=0)
    if close <= now:  # the window closes on the other side of midnight
        close += timedelta(days=1)
    return max(0.0, (close - now).total_seconds() * 1000.0)


def _active_experiment_job(session: Session) -> list[dict]:
    exp = session.scalars(
        select(Experiment)
        .where(Experiment.status == ExperimentStatus.RUNNING)
        .order_by(Experiment.id.desc())
    ).first()
    if exp is None:
        return []
    try:
        close_ms = _experiment_window_close_ms(session)
    except Exception:  # noqa: BLE001 — a config read must not break the jobs feed
        close_ms = None
    # The experiment's window is stated as a closing *hour*, not a duration, so its length
    # is reconstructed: what is left, plus what has already been spent since it started.
    # Same reading as every other time-boxed job — the share of the window burned — from
    # the only two facts this engine records.
    eta = Eta(None, None)
    if close_ms is not None:
        elapsed_ms = _elapsed_ms(exp.created_at)
        eta = Eta(
            close_ms,
            "scheduled",
            None,
            None if elapsed_ms is None else close_ms + elapsed_ms,
        )
    return [
        _with_eta({
            "id": f"experiment-{exp.id}",
            "kind": "experiment",
            "label": f"Experiment: sweeping {exp.param}",
            "status": "running",
            "current": None,
            "total": None,
            "message": "interleaving candidates" + (" (dry-run)" if exp.dry_run else ""),
            "error": None,
            "href": "/experiments",
            "parent_id": None,
            "cancel_url": None,  # the experiment engine has no cancel endpoint
            "started_at": _iso(exp.created_at),
            "finished_at": None,
        }, eta)
    ]


def _active_challenger_job(session: Session) -> list[dict]:
    if not challenger.active():
        return []
    r = challenger.current()
    if not r or r.get("status") not in ("running", "pending"):
        return []
    n_elim = len(r.get("eliminated") or [])
    # This is the line the whole feed was judged on: "leader Download: 880Mbit q3550 t3 i60
    # ecn | Upload: 880Mbit q500 t3 i60 ecn" is three wrapped lines that never say *which*
    # profile is leading. "leader Speedy Sloth" does, in two words.
    leader = _call_sign(session, r.get("leader_fingerprint")) or r.get("leader_label") or "…"
    n_refresh = r.get("incumbent_refreshes") or 0
    refresh_note = f" · {n_refresh} incumbent refresh{'es' if n_refresh != 1 else ''}" if n_refresh else ""
    queued = r.get("status") == "pending"
    eta = _eta_ms(started_at=r.get("started_at"), budget_s=r.get("time_budget_s"), queued=queued)
    return [
        _with_eta({
            "id": f"challenger-{r['id']}",
            "kind": "challenger",
            "label": "Challenger race",
            "detail": r.get("leader_label"),
            "status": "running",
            "current": r.get("iterations_run") or 0,
            "total": None,
            "message": f"iter {r.get('iterations_run') or 0} · leader {leader} · {n_elim} eliminated{refresh_note}",
            "error": None,
            "href": "/settings",
            "parent_id": None,
            "cancel_url": "/settings/race/cancel",
            "started_at": r.get("started_at") or r.get("created_at"),
            "finished_at": None,
        }, eta, queued=queued)
    ]


def _active_refresh_job(session: Session) -> list[dict]:
    if not refresh.active():
        return []
    r = refresh.current()
    if not r or r.get("status") not in ("running", "pending"):
        return []
    done, total = r.get("profiles_done") or 0, r.get("profiles_total") or 0
    cur = _call_sign(session, r.get("current_fingerprint")) or r.get("current_label")
    message = f"profile {min(done + 1, total)}/{total}" if total else "starting…"
    if cur:
        message += f" · {cur}"
    queued = r.get("status") == "pending"
    eta = _eta_ms(started_at=r.get("started_at"), current=done, total=total, queued=queued)
    return [
        _with_eta({
            "id": f"refresh-{r['id']}",
            "kind": "refresh",
            "label": "Re-run all profiles",
            "detail": r.get("current_label"),
            "status": "running",
            "current": done,
            "total": total,
            "message": message,
            "error": None,
            "href": "/settings",
            "parent_id": None,
            "cancel_url": "/settings/refresh/cancel",
            "started_at": r.get("started_at") or r.get("created_at"),
            "finished_at": None,
        }, eta, queued=queued)
    ]


def _duel_message(d: dict) -> str:
    """What a duel session has actually got through, not just which bout it is in.

    The stage sentence names the two profiles in the ring and the round they are on, which
    is the right headline and says nothing about the *session*: a ladder five hours into a
    six-hour window looked exactly like one five minutes in. The two facts that separate
    them are how many matches have been decided and how many iterations have been measured,
    both of which the engine already records after every round — they were simply never
    put where the feed could read them.
    """
    stage = (d.get("stage") or "").strip()
    decided = len(d.get("matchups") or [])
    iters = d.get("iterations_run") or 0
    progress = (
        f"{decided} match{'es' if decided != 1 else ''} decided · {iters} iteration(s)"
    )
    return f"{stage} · {progress}" if stage else progress


def _evicted(owner_label: str, started_at: str | None) -> dict | None:
    """The coordinator's last eviction, if it was THIS session's lease — so the feed can say
    "stood down" instead of "running" for a duel the watchdog has already disowned.

    After an eviction the lease is gone, so ``_stalled_ms`` (which reads the live holder)
    goes quiet exactly when the feed most needs to speak: the evicted thread is still
    finishing whatever call it was in, the row still reads *running · 5h left*, and a
    monitoring run has started beside it. The eviction record names the owner, so an
    eviction of this session at or after its start is the fact to show.
    """
    from datetime import datetime, timezone

    from .. import coordinator

    last = coordinator.status().get("last_eviction") or {}
    if last.get("owner") != owner_label:
        return None
    if started_at:
        try:
            began = datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
            if began.tzinfo is None:
                began = began.replace(tzinfo=timezone.utc)
            if float(last.get("at") or 0) < began.timestamp() - 1.0:
                return None  # an older session's eviction, not this one's
        except (TypeError, ValueError):
            pass
    return dict(last)


def _active_duel_job() -> list[dict]:
    if not duel.active():
        return []
    d = duel.current()
    if not d or d.get("status") not in ("running", "pending"):
        return []
    queued = d.get("status") == "pending"
    eta = _eta_ms(started_at=d.get("started_at"), budget_s=d.get("duration_s"), queued=queued)
    owner = f"duel#{d['id']}"
    message = _duel_message(d)
    cancel_requested = bool(duel.cancel_requested())
    if cancel_requested and not (d.get("stage") or "").startswith("Cancelling"):
        # A setup step or a landing leg may have overwritten the "Cancelling" stage; the
        # request stands regardless, and the row must say so or the X reads as ignored.
        message = "Cancelling — stops after the iteration in flight · " + message
    stalled_ms = _stalled_ms(owner)
    evicted = None if queued else _evicted(owner, d.get("started_at"))
    if evicted:
        quiet_min = float(evicted.get("quiet_s") or 0) / 60.0
        message = (
            f"Stood down by the pipeline watchdog — no progress for {quiet_min:.0f} min while "
            f"\"{(d.get('stage') or '').strip() or 'starting'}\". The pipeline is free; this "
            f"session stops at its next seam. · {message}"
        )
        stalled_ms = round(float(evicted.get("quiet_s") or 0) * 1000.0)
    return [
        _with_eta({
            # id matches the chunks' job_group so they nest under this parent line.
            "id": f"duel-{d['id']}",
            "kind": "duel",
            # A lever session measures settings, not the best profile: say so, since the
            # two run the same engine and read alike otherwise.
            "label": "Lever session" if d.get("mode") == "levers" else "Duel ladder",
            "status": "running",
            "current": d.get("iterations_run") or 0,
            # No unit total: a duel does not run a known number of anything — it runs until
            # its window closes, and how many rounds that buys depends on how quickly each
            # match settles. The bar is the window (`window_ms` on the ETA), which is the
            # honest denominator; `current` stays as the count of what has been measured.
            "total": None,
            "message": message,
            "error": None,
            "href": "/levers" if d.get("mode") == "levers" else "/duels",
            "parent_id": None,
            "cancel_url": "/duel/cancel",
            # The X is replaced by "stopping…" once a cancel is in: a second press was the
            # only feedback a person had that the first one was heard.
            "cancel_requested": cancel_requested,
            "started_at": d.get("started_at") or d.get("created_at"),
            "finished_at": None,
        }, eta, queued=queued, stalled_ms=stalled_ms)
    ]


@router.get("/jobs")
def list_jobs(session: Session = Depends(get_session)) -> dict:
    """Every active + recently-finished background operation, for the jobs dropdown.

    Live adapter entries (runs/sweep/profile test/experiment/challenger race) come
    first, then the in-process score jobs (which include recent finished history).
    ``running`` is the count the UI badges.
    """
    adapters: list[dict] = []
    adapters += _active_run_jobs(session)
    adapters += _active_sweep_job(session)
    adapters += _active_profile_test_job(session)
    adapters += _queued_ticket_entries()
    adapters += _active_current_test_job(session)
    adapters += _active_baseline_test_job()
    adapters += [job.model_dump() for job in blind_ab.running_job()]
    adapters += _active_experiment_job(session)
    adapters += _active_challenger_job(session)
    adapters += _active_refresh_job(session)
    adapters += _active_duel_job()

    # In-process score jobs (re-grade/rescore/rederive) are always top-level with no cancel.
    # They count rows, so their own observed rate is the only estimate available — and for a
    # pass over tens of thousands of runs it is the number that decides whether to wait.
    inproc = []
    for j in jobs.list_jobs():
        entry = {"parent_id": None, "cancel_url": None, **j}
        eta = (
            _eta_ms(started_at=j.get("started_at"), current=j.get("current"), total=j.get("total"))
            if j.get("status") == "running"
            else Eta(None, None)
        )
        inproc.append(_with_eta(entry, eta))
    feed = adapters + inproc
    # One uniform shape for the whole feed: the dropdown renders a countdown for every entry,
    # so `eta_ms` must always be *present* (null where unknown or already finished) rather
    # than missing on whichever branch forgot it — and `queued` decides whether that number
    # is a countdown at all or a standing "this much work, once it starts". Guaranteed here
    # rather than trusted to each adapter, because a missing key and a null one look
    # identical until something reads it.
    for entry in feed:
        entry.setdefault("eta_ms", None)
        entry.setdefault("eta_basis", None)
        entry.setdefault("unit_ms", None)
        entry.setdefault("window_ms", None)
        entry.setdefault("queued", False)
        # The technical settings summary behind a call sign, for the row's tooltip. Present
        # (null where there is none) on every entry for the same reason `eta_ms` is.
        entry.setdefault("detail", None)
        entry.setdefault("stalled_ms", None)
        entry.setdefault("cancel_requested", False)

        if entry["status"] != "running":
            entry["eta_ms"] = entry["eta_basis"] = entry["unit_ms"] = None
            entry["queued"] = False

    # The badge counts distinct top-level running jobs — a nested chunk shouldn't double-count
    # with its parent.
    running = sum(1 for j in feed if j["status"] == "running" and not j.get("parent_id"))
    # The state of the pipeline gate itself, alongside the jobs queued on it. A feed of
    # eight "waiting" rows says everyone is waiting; only this says what they are waiting
    # *on*, and whether that thing is still alive.
    from .. import coordinator

    return {"jobs": feed, "running": running, "pipeline": coordinator.status()}
