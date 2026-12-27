"""**Force test now**: one round on one PC right away, even while someone is using it.

A PC normally measures only when nobody has touched it for 5 minutes. This skips that wait,
because a person pressed the button and confirmed the warning. It measures the settings the
firewall has now and never writes them: the run holds the pipeline, reads the fingerprint,
gives that PC a turn (`desktop.give_turn`) and reads the fingerprint again. The server itself
measures nothing, so the PC starts within seconds.

**Its loads count for the profile they ran on** (`lab.FINISHED`): the page-load medians, spread
and counts. Its run ends as ``RunStatus.FORCED`` so that no head-to-head and no score reads it:
it has no back-to-back partner, and someone at the PC can slow a load. Against SQM off it is
compared only with other forced tests (`results_table`).

**Short tests use it too** (`test_plans`). A PC joins an ordinary test only after 5 idle minutes,
so a 1 or 5 minute test on a PC in use would end first. With ``minutes`` it repeats rounds until
the PC has measured for about that long, counted from when the PC starts. One minute is a quick
check: each round loads every site once.

It goes through the job queue like every session, with one difference: a window must not open
in front of somebody long after they asked, so one that could not start within
``MAX_WAIT_S`` is dropped instead (also after a restart).
"""
from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import coordinator, desktop, device_times, job_queue
from .config_store import get_config
from .database import session_scope
from .domain.devices import ForceAnswer, ForcedResult, ForcedSite, ForcedTest, PaintTiming, ShortMinutes
from .domain.lab import FLAG_WORDS, PAINTS, LabConfig
from .logging_config import get_logger
from .models import LabSample, Run, RunStatus
from .providers import get_provider
from .session_runtime import describe_failure
from .settings_profile import fingerprint, normalize

log = get_logger("forced_test")

MAX_WAIT_S = 600
OFFLINE = "It isn't connected."

_ENDED = {
    "not_started": "The PC didn't start. Check that its test browser is open, then try again.",
    "timed_out": "The PC took too long, so the test was dropped.",
    "abandoned": "The PC gave up on the test.",
    "off": "Testing on PCs was switched off.",
}

_lock = threading.Lock()
_test: ForcedTest | None = None
_ticket_id: int | None = None
_running = False
_stop: str | None = None


class CannotForce(ValueError):
    """This PC can't be forced right now; the message says why."""


def reset() -> None:
    """Forget everything (tests)."""
    global _test, _ticket_id, _running, _stop
    with _lock:
        _test, _ticket_id, _running, _stop = None, None, False, None


def active() -> bool:
    return _running


def rounds_in(minutes: ShortMinutes | None, loading_s: float) -> int:
    """How many rounds a test of this length does, when one takes ``loading_s`` to load."""
    rounds = 1
    while loading_s > 0 and another(minutes, rounds * loading_s, loading_s):
        rounds += 1
    return rounds


def about_seconds(session: Session, device: str | None, minutes: ShortMinutes | None, cfg: LabConfig) -> float:
    """How long a whole forced test takes on this PC, going by its own past rounds."""
    took = device_times.times(session, device, forced=True)
    pages = device_times.pages(round_of(minutes, cfg))
    return rounds_in(minutes, took.loading_s(pages)) * took.round_s(pages)


def _seconds_left(test: ForcedTest) -> float | None:
    """Until this test is done; while it is queued, how long it takes once it starts."""
    if test.state not in ("queued", "starting", "measuring"):
        return None
    with session_scope() as session:
        cfg = _config(session)
        whole = about_seconds(session, test.device, test.minutes, cfg)
        this_round = device_times.left_in_turn(session)
        if test.state == "queued" or this_round is None:
            return whole
        took = device_times.times(session, test.device, forced=True)
        pages = device_times.pages(round_of(test.minutes, cfg))
        after = max(0, rounds_in(test.minutes, took.loading_s(pages)) - test.round)
        return this_round + after * took.round_s(pages)


def title(minutes: ShortMinutes | None) -> str:
    return "Forced test" if minutes is None else "Quick check" if minutes == 1 else f"{minutes} minute test"


def round_of(minutes: ShortMinutes | None, cfg: LabConfig) -> LabConfig:
    """The lab's settings for one of its rounds."""
    return cfg.model_copy(update={"loads_per_site": 1}) if minutes == 1 else cfg


def another(minutes: ShortMinutes | None, elapsed_s: float, round_s: float) -> bool:
    """Is there time for one more round? Yes while at least half of it still fits."""
    return minutes is not None and elapsed_s + round_s / 2 <= minutes * 60


def refusal(device: str | None, cfg: LabConfig) -> str | None:
    """Why this PC can't be forced, or None when it can."""
    if not cfg.enabled:
        return "Testing on PCs is off."
    seen = desktop.seen(device)
    if seen is None:
        return OFFLINE
    if not seen.can_force and seen.idle not in desktop.FREE:
        return "Its extension is too old. Update it on that PC first."
    return None


def _set(state: str, message: str) -> None:
    with _lock:
        if _test is not None:
            _test.state, _test.message = state, message


def current() -> ForcedTest | None:
    """The latest forced test, with the PC's progress while it measures."""
    turn = desktop.turn()
    waiting = {t["ticket_id"] for t in job_queue.pending()}
    with _lock:
        if _test is None:
            return None
        if _test.state == "queued" and _ticket_id not in waiting and not _running:
            # Cancelled from the jobs menu. (One being started or refused right now sets its own
            # state a moment later, in `start`.)
            _test.state, _test.message = "stopped", "Stopped before it started."
        out = _test.model_copy()
    if turn is not None and turn.forced and turn.started and out.state == "starting":
        out.state, out.page, out.pages, out.message = "measuring", turn.page, turn.pages, "Loading pages."
    out.seconds_left = _seconds_left(out)
    return out


def ask(device: str | None, cfg: LabConfig, minutes: ShortMinutes | None = None) -> ForceAnswer:
    """Start a forced test, or queue it. Pressing twice is one test."""
    global _test, _ticket_id, _stop
    why = refusal(device, cfg)
    if why:
        raise CannotForce(why)
    now_on = current()
    if now_on is not None and now_on.state in ("queued", "starting", "measuring"):
        if now_on.device != device:
            raise CannotForce(f"A forced test on {now_on.device or 'the unnamed PC'} is still going.")
        return ForceAnswer(test=now_on, queued=now_on.state == "queued")
    now = datetime.now(timezone.utc)
    with _lock:
        _test = ForcedTest(device=device, minutes=minutes, state="queued", message="Waiting to start.", asked_at=now)
        _ticket_id = _stop = None
    sub = job_queue.submit("forced_test", f"{title(minutes)} on {device or 'the unnamed PC'}",
                           spec={"device": device, "asked_at": now.isoformat(), "minutes": minutes})
    if sub.ticket is not None:
        with _lock:
            _ticket_id = sub.ticket.id
            _test.message = (f"Waiting for {sub.blocked_by or 'other work'}. Dropped if it can't start "
                             f"within {MAX_WAIT_S // 60} minutes.")
    got = current()
    assert got is not None
    return ForceAnswer(test=got, **sub.placement())


def start(device: str | None, asked_at: str, minutes: ShortMinutes | None = None) -> None:
    """The job queue's starter."""
    global _test, _running, _stop
    asked = datetime.fromisoformat(asked_at)
    with session_scope() as session:
        cfg = _config(session)
    why = refusal(device, cfg)
    if datetime.now(timezone.utc) - asked > timedelta(seconds=MAX_WAIT_S):
        why = f"PathBrain was busy for more than {MAX_WAIT_S // 60} minutes, so it was dropped."
    if why:
        with _lock:
            _test = ForcedTest(device=device, minutes=minutes, state="failed", message=why, asked_at=asked)
        raise CannotForce(why)
    with _lock:
        _test = ForcedTest(device=device, minutes=minutes, state="starting",
                           message="Telling the PC to start.", asked_at=asked)
        _running, _stop = True, None
    threading.Thread(target=_drive, args=(device, cfg, minutes), name="pathbrain-forced-test", daemon=True).start()


def stop(reason: str) -> ForcedTest | None:
    """End the test, or drop it from the queue. The round it was in is dropped; earlier ones stay."""
    global _stop
    with _lock:
        ticket = _ticket_id
        if _running:
            _stop = reason
    if not _running and ticket is not None and job_queue.cancel(ticket):
        _set("stopped", "Stopped before it started.")
    elif _running:
        _set("stopped", reason)
    return current()


def _config(session: Session) -> LabConfig:
    from .lab import lab_config

    return lab_config(get_config(session))


def _drive(device: str | None, cfg: LabConfig, minutes: ShortMinutes | None) -> None:
    global _running
    run_id: int | None = None
    cfg = round_of(minutes, cfg)
    done: list[int] = []
    began = 0.0
    try:
        with coordinator.hold("forced-test", abort=lambda: _stop is not None):
            while True:
                run_id = _open_run(device, minutes)
                seen = desktop.seen(device)
                outcome = "not_started" if seen is None else desktop.give_turn(
                    run_id, cfg, forced=seen, stopped=lambda: _stop is not None, beat=coordinator.beat)
                if not _close_run(run_id, outcome):
                    break
                done.append(run_id)
                run_id = None
                now, this_round = time.monotonic(), desktop.round_began() or 0.0
                began = began or this_round
                if _stop is not None or not another(minutes, now - began, now - this_round):
                    _set("done", _note(done, cfg))
                    break
                with _lock:
                    if _test is not None:
                        _test.round += 1
    except coordinator.CoordinatorAborted:
        log.info("Forced test on %s stopped before it started", device)
    except Exception as exc:  # noqa: BLE001 — recorded, never crash the thread
        log.exception("Forced test on %s failed", device)
        why = describe_failure(exc)
        if run_id is not None:
            _finish(run_id, RunStatus.FAILED, error=why)
        _set("failed", why)
    finally:
        if done:
            _join(done, _note(done, cfg))
        _running = False


def _open_run(device: str | None, minutes: ShortMinutes | None) -> int:
    settings = normalize(get_provider().discover())
    with session_scope() as session:
        run = Run(label=f"{title(minutes)} · {device or 'unnamed PC'}", status=RunStatus.RUNNING, iterations=1,
                  started_at=datetime.now(timezone.utc), settings=settings,
                  settings_fingerprint=fingerprint(settings))
        session.add(run)
        session.flush()
        return run.id


def _close_run(run_id: int, outcome: str) -> bool:
    """End one round. False when it failed or was stopped, and so was the test."""
    if outcome == "stopped":
        _finish(run_id, RunStatus.FAILED, error=f"Cancelled: {_stop}")
        _set("stopped", _stop or "Stopped.")
        return False
    if outcome != "measured":
        _finish(run_id, RunStatus.FAILED, error=_ENDED[outcome])
        _set("failed", _ENDED[outcome])
        return False
    after = fingerprint(normalize(get_provider().discover()))
    with session_scope() as session:
        before = session.get_one(Run, run_id).settings_fingerprint
    if before != after:
        why = "The firewall settings changed during the test, so it was dropped."
        _finish(run_id, RunStatus.FAILED, error=why)
        _set("failed", why)
        return False
    _finish(run_id, RunStatus.FORCED)
    return True


def _note(run_ids: list[int], cfg: LabConfig) -> str:
    with session_scope() as session:
        records = session.scalars(select(LabSample.record).where(LabSample.run_id.in_(run_ids))).all()
        kept = sum(not r.flags for r in records)
        why_not = Counter(FLAG_WORDS[r.flags[0]] for r in records if r.flags)
    asked = len(cfg.sites) * cfg.loads_per_site * len(run_ids)
    note = f"{kept} of {asked} page loads were usable."
    if kept < asked:
        why_not["never arrived"] += max(0, asked - len(records))
        note += " Left out: " + ", ".join(f"{why} ({n})" for why, n in why_not.most_common() if n) + "."
    return note


def _join(run_ids: list[int], note: str) -> None:
    """Mark a test's finished rounds as one, once none is running: the jobs list nests a running
    run under a parent job, and this test has none."""
    with session_scope() as session:
        for run in session.scalars(select(Run).where(Run.id.in_(run_ids))):
            run.job_group, run.notes = f"forced_test-{run_ids[0]}", note


def _finish(run_id: int, status: RunStatus, *, error: str | None = None) -> None:
    with session_scope() as session:
        run = session.get_one(Run, run_id)
        run.status, run.error = status, error
        run.finished_at = datetime.now(timezone.utc)


def latest_result(session: Session, device: str | None, cfg: LabConfig) -> ForcedResult | None:
    """This PC's latest finished forced test, read from its raw loads."""
    from .lab import METRIC_WORDS, _FROM_RECORD, _site_of, as_utc

    run = session.scalars(
        select(Run).join(LabSample, LabSample.run_id == Run.id)
        .where(Run.status == RunStatus.FORCED, LabSample.device.is_not_distinct_from(device))
        .order_by(Run.id.desc()).limit(1)).first()
    if run is None:
        return None
    rounds = [run.id] if run.job_group is None else session.scalars(
        select(Run.id).where(Run.job_group == run.job_group)).all()
    records = session.scalars(select(LabSample.record).where(LabSample.run_id.in_(rounds))).all()
    by_site: dict[str, list] = defaultdict(list)
    for rec in records:
        if not rec.flags:
            by_site[_site_of(rec.host, cfg.sites)].append(rec)
    sites = []
    for site, recs in sorted(by_site.items()):
        timings = []
        for m in PAINTS:
            got = [v for v in (_FROM_RECORD[m](r) for r in recs) if v is not None]
            if got:
                timings.append(PaintTiming(label=METRIC_WORDS[m], ms=round(median(got), 1)))
        sites.append(ForcedSite(site=site, loads=len(recs), timings=timings))
    return ForcedResult(run_id=run.id, title=(run.label or "Forced test").split(" · ")[0], at=as_utc(run.finished_at), note=run.notes or "", sites=sites)
