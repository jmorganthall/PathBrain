"""The one queue of tests on a PC: whose turn it is, and everything that happens around a test.

A **source** wants tests (`domain.test_queue.Source`): the first look a person asked for, the
night, all-day testing, a forced test. It only says which profile it wants next. This module does the rest, the same way for all
of them:

- **Starting.** Sources are asked in order (`_sources`); the first that wants something and has a
  free PC in its hours gets the pipeline. Nothing starts while anything else holds or waits for the
  pipeline, a race or an update is near, or settings are still owed to the firewall. A forced test
  was pressed by a person, so it comes in through the job queue instead (`run`) and waits its turn.
- **A PC whose extension can update itself** gets a moment without tests to do it (`_updating`), or
  testing all day would keep it on the old version for ever.
- **Between tests** the same question is asked again. When the answer isn't this source on this PC
  any more, it gives way. Only the second half of a pair is measured first.
- **A test**: the firewall is read, switched if needed, read again, left to settle, and one PC gets
  the turn. The settings are read once more after it, and a test they moved under doesn't count.
- **A PC that goes quiet**, or somebody starting to use it, ends the test. The queue waits
  `RETRY_MINUTES`; `SHOOED_MINUTES` when the test tab was closed.
- **The person's settings go back** at the end, whatever ended it. Before the first write there is a
  record of what they are (``AlldayPair``), and it stays open until they were read back. If the
  firewall doesn't answer, `keep_promises` tries again, also at the next start. Settings somebody
  changed meanwhile are left as they are.

Every write goes through ``firewall_write``. A timed-out one is never sent again: the firewall is
read first, and only what still differs is written.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import coordinator, crown_follower, desktop, duel, extension_package, job_queue, lab, lab_pairs, link_watch, run_now, testing_hours, update_gate
from .config_store import get_config
from .database import session_scope
from .domain.lab import LabConfig, PairWhy
from .domain.test_queue import Ask, Home, Outcome, Source, Tests, Want
from .firewall_write import apply_changes, reshape, unshape
from .logging_config import get_logger
from .models import AlldayPair, FirewallWrite, Run, RunStatus
from .providers import get_provider
from .session_runtime import describe_failure
from .settings_profile import SQM_OFF_FINGERPRINT, fingerprint, is_sqm_off_profile, normalize, plan_apply

log = get_logger("test_queue")

OWNER = "test-queue"
#: Whose writes are the queue's own. All-day testing held the pipeline by its own name before it.
OWNERS = (OWNER, "allday")
#: Let the line settle after a switch before a page is loaded.
SETTLE_S = 10.0
#: A source starts only if the PC's hours have this long left. A pair needs about 4 minutes.
PAIR_MINUTES = 8
#: Kept clear before the nightly race, so a pair under way ends in time.
NIGHT_MARGIN_MINUTES = 10
#: After a test that didn't work out on the PC, or settings changed by hand.
RETRY_MINUTES = 5
#: Closing the test tab on the PC means "not now": wait this long.
SHOOED_MINUTES = 60
#: No extension changes itself this close to the nightly session: a bad one should show before it.
UPDATE_MARGIN_MINUTES = 30
#: How long a PC gets to update its extension once nothing runs. It asks for work every 30 seconds.
UPDATE_WAIT_S = 180.0
#: How long until settings that could not be put back are tried again.
RETRY_S = 120.0
#: How long a test a person started waits for the one before it to leave, once the pipeline is free.
LEAVE_S = 10.0

_lock = threading.Lock()
_running: str | None = None  # the source that has the pipeline
_restoring = False
_stop: str | None = None
_not_before = 0.0  # monotonic
_retry_at = 0.0  # monotonic
_owes: bool | None = None  # are settings owed to the firewall? None: not looked up since the start
_quiet_since: dict[tuple[str, str], float] = {}  # (PC, version it can update to) → when tests made room for it
_home: list | None = None  # the person's own settings while a source has the pipeline


class _Halted(Exception):
    """The tests end early, for a reason that is nobody's fault."""


class _NotTaken(RuntimeError):
    """The firewall answered, but reads as another profile than the one written."""


class _ChangedByHand(Exception):
    """The firewall isn't on the profile the queue left it on: somebody else set it."""


def reset() -> None:
    """Forget everything (tests)."""
    global _running, _restoring, _stop, _not_before, _retry_at, _owes, _home
    with _lock:
        _running, _restoring, _stop, _home = None, False, None, None
        _not_before, _retry_at, _owes = 0.0, 0.0, None
        _quiet_since.clear()


def _sources() -> Sequence[Source]:
    """Who may want tests, the first to be served first."""
    from . import allday, first_look, line_up, nas_trial, night, off_match, stagger_trial  # they import this module

    return (first_look, nas_trial, stagger_trial, off_match, line_up, night, allday)


# ── What it is doing ────────────────────────────────────────────────────────────────────


def active() -> bool:
    return _running is not None


def serving() -> str | None:
    """The source whose tests are running. None: none."""
    return _running


def putting_back() -> bool:
    """Is what runs now over, but for the person's settings?"""
    return _running is not None and (_restoring or _stop is not None)


def owes() -> bool:
    """Are settings still not back after the tests ended, because the firewall didn't take them?"""
    return bool(_owes) and _running is None


def seconds_to_wait() -> float:
    """Until the queue may start something again; not above 0: now."""
    return _not_before - time.monotonic()


def read_live() -> list:
    """The person's own settings: while tests run, the ones they started from."""
    return _home if _home is not None else get_provider().discover()


# ── Whose turn it is ────────────────────────────────────────────────────────────────────


def wait(minutes: float) -> None:
    """Start nothing for this long."""
    global _not_before
    _not_before = max(_not_before, time.monotonic() + minutes * 60)


def hurry() -> None:
    """A person asked for something: don't wait."""
    global _not_before
    _not_before = 0.0


def halt(source: str, reason: str) -> None:
    """End this source's tests, if they are running, and put the settings back."""
    global _stop
    with _lock:
        if _running == source:
            _stop = reason


def waiting_for(session: Session, now: datetime, only: str | None = None) -> tuple[str | None, str | None]:
    """``(the PC a test would use, why none starts now)``; one of them is None. ``only``: no PC
    but this one will do."""
    config = get_config(session)
    cfg = lab.lab_config(config)
    if only is not None:
        cfg = cfg.model_copy(update={"device": only})
    if not cfg.enabled:
        return None, "Testing on PCs is off."
    if duel.active():
        return None, "Waiting for the head-to-head race to finish."
    owner = coordinator.owner()
    if owner and _running is None:
        return None, f"Waiting for {coordinator.describe(owner)} to finish."
    if coordinator.waiting():
        return None, "Waiting for another test to start."
    if job_queue.pending():
        return None, "Waiting for the jobs in the queue."
    if update_gate.waiting():
        return None, "Waiting for PathBrain to update."
    left = run_now.minutes_to_nightly(config, now)
    if left is not None and left < NIGHT_MARGIN_MINUTES:
        return None, "Tonight's race is about to start."
    device = desktop.next_in_hours(cfg.device, PAIR_MINUTES, now)
    if device is None:
        return None, _no_pc(session, cfg, now)
    if (left is None or left > UPDATE_MARGIN_MINUTES) and _updating(device, now):
        return None, f"Waiting for {device} to update its extension."
    return device, None


def _updating(device: str, now: datetime) -> bool:
    """Should this PC get a moment without tests, to update its extension? Once per version, and only
    where updates are on. Tests under way end first, but the night's are left alone."""
    from . import night  # it imports this module

    seen = desktop.seen(device, now)
    offered = extension_package.newer_than(seen.version) if seen is not None and seen.updates == "on" else None
    if offered is None or _running == night.NAME:
        return False
    if _running is not None:
        return (device, offered) not in _quiet_since
    return time.monotonic() - _quiet_since.setdefault((device, offered), time.monotonic()) < UPDATE_WAIT_S


def _no_pc(session: Session, cfg: LabConfig, now: datetime) -> str:
    hours = testing_hours.current(session)
    states = {c.device: state for c, state, _round, _skew in desktop.connected(now) if cfg.device in (None, c.device)}
    if "in_use" in states.values():
        return "Waiting until a PC has been idle for 5 minutes."
    if "ready" in states.values():
        return "These testing hours are nearly over."
    if "off_hours" in states.values() or (hours and not any(testing_hours.open_window(h, now) for h in hours.values())):
        return "Outside the testing hours."
    return "Waiting for a PC to come online."


def _pick(session: Session, now: datetime) -> tuple[Source, Ask, str] | None:
    """The first source that wants something and has a PC for it, what it asked, and that PC."""
    for source in _sources():
        ask = source.due(session, now)
        if ask is None:
            continue
        device, _why = waiting_for(session, now, ask.device)
        if device is not None:
            return source, ask, device
    return None


def goes_first(session: Session) -> bool:
    """Does the NAS's own hourly check wait? While the PC's pairs decide the winner, a test that a PC
    is free for comes before it: that check decides nothing, and takes minutes no PC can test in. So
    does a PC's extension update, which needs those minutes too."""
    if not lab.lab_config(get_config(session)).decides_crown:
        return False
    now = datetime.now(timezone.utc)
    return _pick(session, now) is not None or any(_updating(device, now) for device, _version in list(_quiet_since))


def _may_start() -> bool:
    return _running is None and _owes is False and time.monotonic() >= _not_before


def _may_go_on(source: Source, device: str | None) -> bool:
    """May this source start another test or pair, or does something else come first?"""
    if _stop is not None:
        return False
    with session_scope() as session:
        turn = _pick(session, datetime.now(timezone.utc))
        return turn is not None and (turn[0].NAME, turn[2]) == (source.NAME, device)


def step(*, hold: bool = False) -> bool:
    """Scheduler tick: start on the next wanted test, if a PC is free for one. True when it did.
    ``hold``: the server is short of memory or busy, so nothing scheduled may start."""
    if hold or not _may_start():
        return False
    with session_scope() as session:
        turn = _pick(session, datetime.now(timezone.utc))
        if turn is None:
            return False
        source, ask, device = turn
        loads = {} if ask.loads_per_site is None else {"loads_per_site": ask.loads_per_site}
        cfg = lab.lab_config(get_config(session)).model_copy(update={"device": device, **loads})
    if not _claim(source):
        return False
    threading.Thread(target=_drive, args=(source, ask, device, cfg), name="pathbrain-test-queue", daemon=True).start()
    return True


def _claim(source: Source) -> bool:
    """Make this source the one that is served. False: another is."""
    global _running, _stop
    with _lock:
        if _running is not None:
            return False
        _running, _stop = source.NAME, None
        return True


def _release() -> None:
    global _running, _restoring, _home
    with _lock:
        _running, _restoring, _home = None, False, None


# ── One source's tests ──────────────────────────────────────────────────────────────────


def _drive(source: Source, ask: Ask, device: str, cfg: LabConfig) -> None:
    watch = ask.times_switches and not link_watch.status()["running"]
    try:
        with coordinator.try_hold(OWNER) as lease:
            if watch:
                link_watch.start()  # pings only
            _serve(source, device, cfg, lease)
    except coordinator.CoordinatorBusy:
        pass  # something else got there first
    except coordinator.LeaseRevoked as exc:
        log.error("%s lost the pipeline; the settings go back when it is free: %s", source.NAME, exc)
    except Exception as exc:  # noqa: BLE001 — recorded, never crash the thread
        log.exception("%s: an error ended its tests", source.NAME)
        source.failed(describe_failure(exc))
    finally:
        if watch and not link_watch.config()["enabled"]:
            link_watch.stop()
        _release()


def run(source: Source, device: str | None, cfg: LabConfig, *, abort: Callable[[], bool]) -> None:
    """Serve a source a person started, on this thread, as soon as the pipeline is free. ``abort``:
    they changed their mind before that (raises `coordinator.CoordinatorAborted`)."""
    with coordinator.hold(OWNER, abort=abort) as lease:
        give_up = time.monotonic() + LEAVE_S
        while not _claim(source):  # one that found the pipeline taken is just leaving
            if abort():
                raise coordinator.CoordinatorAborted("stopped before it started")
            if time.monotonic() > give_up:  # it lost the pipeline and hangs: don't hold it up as well
                log.error("%s: %s still hasn't ended, so it didn't start", source.NAME, serving())
                source.failed("The test before it hasn't ended yet. Try again in a few minutes.")
                return
            time.sleep(0.05)
        try:
            _serve(source, device, cfg, lease)
        except coordinator.LeaseRevoked as exc:
            log.error("%s lost the pipeline: %s", source.NAME, exc)
            source.failed("Another job took over from it.")
        except Exception as exc:  # noqa: BLE001 — recorded, never crash the thread
            log.exception("%s: an error ended its tests", source.NAME)
            source.failed(describe_failure(exc))
        finally:
            _release()


def _serve(source: Source, device: str | None, cfg: LabConfig, lease: coordinator.Lease) -> None:
    """One wanted test after another until there are no more or something else comes first, then
    the person's settings back."""
    global _restoring, _home
    provider = get_provider()
    live = _home = provider.discover()
    baseline = normalize(live)
    on = fingerprint(baseline)
    home = Home(live=live, baseline=baseline, fingerprint=on, sqm_off=is_sqm_off_profile(on, baseline) or any(
        "enabled" in p and p["enabled"] is False for p in baseline))
    tests = source.tests(home, device)
    owed: int | None = None  # the open record of what the firewall is owed
    covered: tuple[str, ...] = ()  # the profiles it says the firewall may be on
    failed: Exception | None = None
    note: str | None = None
    tested = 0
    before: str | None = None  # the profile measured last
    ready_at = 0.0  # no page may load before this: the firewall was just switched
    want: Want | None = None
    try:
        want = next(tests, None)
        while want is not None and (tested == 0 or want.completes or _may_go_on(source, device)):
            _check(lease)
            if fingerprint(normalize(provider.discover())) != on:
                raise _ChangedByHand("The firewall settings were changed.")
            fp = want.fingerprint
            if want.partner is not None or (fp != on and fp not in covered):
                assert device is not None  # only a forced test runs on a PC without a name
                owed, covered = _open_record(device, home, want, on)
            if fp != on:
                assert owed is not None
                try:
                    _put_on(provider, owed, want, home, was_off=on == SQM_OFF_FINGERPRINT)
                except _NotTaken as exc:
                    log.warning("%s: %s", source.NAME, exc)
                    on = fingerprint(normalize(provider.discover()))
                    want = _tell(tests, Outcome(why="The firewall read back as another profile.", refused=True))
                    continue
                on = fp
                ready_at = time.monotonic() + SETTLE_S
                if not _gets_ready(want.device or device, cfg):
                    _settle(lease, ready_at)
            run_id = _measure(provider, want, want.device or device, cfg, lease, ready_at)
            if want.completes and owed is not None and home.fingerprint in (fp, before):
                _edit(owed, measured=True)  # a pair of the live settings and the record's other profile
            before = fp
            tested += 1
            want = _tell(tests, Outcome(run_id=run_id))
    except coordinator.LeaseRevoked:
        raise  # someone else has the firewall now: `keep_promises` puts it right once it is free
    except (_Halted, _ChangedByHand) as exc:
        note = str(exc)
        if _stop is None:
            wait(RETRY_MINUTES)
    except Exception as exc:  # noqa: BLE001 — told after the settings are back
        failed, note = exc, describe_failure(exc)
    lease.check()
    _restoring = True
    try:
        if note is not None and _stop is None and want is not None:
            _tell(tests, Outcome(why=note))
        tests.close()
    finally:
        if owed is not None:
            _put_back(provider, owed, note)
    if failed is not None:
        raise failed
    crown_follower.notify_run_complete(before)  # its pairs may have put another profile in front
    log.info("%s on %s: %d tested, then your settings back. %s", source.NAME, device, tested, note or "")


def there_and_back(a: str, b: str, settings: Mapping[str, list[dict]], names: Mapping[str, str], *,
                   why: PairWhy, label: str, device: str | None, only_back: bool = False,
                   on_pair: Callable[[str], None] | None = None) -> Generator[Want, Outcome, tuple[str, Outcome] | None]:
    """Two pairs for two switches: a, b, b, a, so each goes first once, each written down as it is
    measured. ``only_back``: just the second. A pair in which a page failed or stalled doesn't count, so
    it is run again, once. Returns the profile and outcome that ended it early."""
    due = [(b, a)] if only_back else [(a, b), (b, a)]
    again = set(due)
    while due:
        first, second = due.pop(0)
        tested: list[int] = []
        for fp, partner in ((first, second), (second, None)):
            got = yield Want(fingerprint=fp, settings=settings[fp], partner=partner, completes=partner is None,
                             label=f"{label} · {names[fp]}", notes=f"{label} head-to-head, on {device}",
                             kept_as=RunStatus.PC_ONLY)
            if got.run_id is None:
                return fp, got
            tested.append(got.run_id)
        with session_scope() as session:
            counts = lab_pairs.record(session, tested[0], tested[1], why)
        if not counts and (first, second) in again:
            again.remove((first, second))
            due.append((first, second))
            log.info("%s: a page load went wrong, so %s and %s race again", label, names[first], names[second])
        if on_pair is not None:
            on_pair(second)
    return None


def _tell(tests: Tests, outcome: Outcome) -> Want | None:
    """Give the source the outcome; returns what it wants next."""
    try:
        return tests.send(outcome)
    except StopIteration:
        return None


def _check(lease: coordinator.Lease) -> None:
    lease.check()
    lease.beat()
    if _stop is not None:
        raise _Halted(_stop)


def _gets_ready(device: str | None, cfg: LabConfig) -> bool:
    """Can the PC sit out the pause itself, with its test tab open and blank by the end of it? An
    extension before 0.9.0 would load its first page at once."""
    seen = desktop.seen(device)
    return cfg.enabled and seen is not None and seen.can_wait


def _settle(lease: coordinator.Lease, until: float) -> None:
    while time.monotonic() < until:
        _check(lease)
        time.sleep(min(0.5, SETTLE_S))


# ── Switching ───────────────────────────────────────────────────────────────────────────


def _open_record(device: str, home: Home, want: Want, on: str) -> tuple[int, tuple[str, str]]:
    """What the firewall is owed, on record before a write. The record still open closes in the same
    step, so at no moment is the firewall away from home without one that says so. ``on``: the
    profile it is on now. When that is neither of the new record's two, the record is ``unsure``
    until the switch was read back. Returns it, and those two."""
    global _owes
    rival = want.partner if want.partner is not None and want.fingerprint == home.fingerprint else want.fingerprint
    with session_scope() as session:
        for before in session.scalars(select(AlldayPair).where(
                AlldayPair.finished_at.is_(None), AlldayPair.home_fingerprint == home.fingerprint)):
            before.finished_at = datetime.now(timezone.utc)
        record = AlldayPair(device=device, home_fingerprint=home.fingerprint, rival_fingerprint=rival,
                            baseline=home.baseline, unsure=on not in (home.fingerprint, rival))
        session.add(record)
        session.flush()
        record_id = record.id
    _owes = True
    return record_id, (home.fingerprint, rival)


def _edit(record_id: int, **fields) -> None:
    with session_scope() as session:
        record = session.get_one(AlldayPair, record_id)
        for name, value in fields.items():
            setattr(record, name, value)


def _put_on(provider, owed: int, want: Want, home: Home, *, was_off: bool) -> None:
    """One switch, checked. ``unsure`` from before the write, so a crash part-way is put right."""
    _edit(owed, unsure=True)
    if want.fingerprint == SQM_OFF_FINGERPRINT:
        unshape(provider)
    else:
        if was_off:
            reshape(provider, home.baseline)
            if fingerprint(normalize(provider.discover())) == SQM_OFF_FINGERPRINT:
                raise RuntimeError("The firewall did not turn SQM back on.")
        apply_changes(provider, plan_apply(want.settings, provider.discover())[0])
    reached = fingerprint(normalize(provider.discover()))
    if reached != want.fingerprint:
        raise _NotTaken(f"The firewall did not take profile {want.fingerprint}; it reads as {reached}.")
    _edit(owed, unsure=False)


# ── Measuring ───────────────────────────────────────────────────────────────────────────

_ENDED = {
    "not_ready": "The PC was no longer free.",
    "not_started": "The PC didn't start. Check that its test browser is open.",
    "timed_out": "The PC took too long.",
    "abandoned": "The test tab was closed on the PC.",
    "off": "Testing on PCs was switched off.",
}


def _measure(provider, want: Want, device: str | None, cfg: LabConfig, lease: coordinator.Lease,
             ready_at: float = 0.0) -> int:
    """One turn of the PC on the wanted profile, as a run of its own. Returns the run."""
    settings = normalize(provider.discover())
    with session_scope() as session:
        run = Run(label=want.label, status=RunStatus.RUNNING, iterations=1, started_at=datetime.now(timezone.utc),
                  settings=settings, settings_fingerprint=fingerprint(settings), notes=want.notes)
        session.add(run)
        session.flush()
        run_id = run.id
    problem: str | None = "PathBrain hit an error during it."
    stopped: Callable[[], bool] = lambda: _stop is not None or lease.revoked or (
        not want.forced and device is not None and desktop.taken_back(device))
    try:
        there = desktop.seen(device) if want.forced else None
        outcome = "not_started" if want.forced and there is None else desktop.give_turn(
            run_id, cfg.model_copy(update={"device": device}), forced=there, ready_at=ready_at,
            stagger_ms=want.stagger_ms, stopped=stopped, beat=lease.beat)
        lease.check()
        if outcome == "abandoned":
            wait(SHOOED_MINUTES)
        if fingerprint(normalize(provider.discover())) != want.fingerprint:
            problem = "The firewall settings were changed during the test."
            raise _ChangedByHand(problem)
        problem = (_stop or "Someone started using the PC.") if outcome == "stopped" else _ENDED[outcome] if outcome in _ENDED else None
    finally:
        with session_scope() as session:
            run = session.get_one(Run, run_id)
            if run.status != RunStatus.RUNNING:
                problem = problem or "It was cancelled."  # from the jobs menu, which closed the run
            else:
                run.status = want.kept_as if problem is None else RunStatus.FAILED
                run.error, run.finished_at = problem, datetime.now(timezone.utc)
    if problem is not None:
        raise _Halted(problem)
    return run_id


# ── Putting the settings back ───────────────────────────────────────────────────────────


def _someone_else_wrote(session: Session, record: AlldayPair) -> bool:
    return session.scalar(select(func.count(FirewallWrite.id)).where(
        FirewallWrite.at >= record.started_at, FirewallWrite.outcome.in_(("ok", "verified")),
        or_(FirewallWrite.owner.is_(None), FirewallWrite.owner.not_in(OWNERS)))) > 0


def _put_back(provider, record_id: int, note: str | None = None) -> None:
    """The person's settings back on the firewall, checked, and the record closed. Raises, with the
    record still open, when the firewall doesn't take them. Settings changed by anyone else stay."""
    global _owes
    with session_scope() as session:
        record = session.get_one(AlldayPair, record_id)
        baseline, home, ours = record.baseline, record.home_fingerprint, (record.home_fingerprint, record.rival_fingerprint)
        may_be_off = record.unsure or is_sqm_off_profile(record.rival_fingerprint)
        unsure, replaced = record.unsure, _someone_else_wrote(session, record)
    live = provider.discover()
    if replaced or (not unsure and fingerprint(normalize(live)) not in ours):
        note = "The firewall settings were changed during it, so they were left as they are."
        log.warning("Record %s: %s", record_id, note)
    else:
        changes = plan_apply(baseline, live)[0]
        if changes:
            _edit(record_id, unsure=True)
            apply_changes(provider, changes)
            left = plan_apply(baseline, provider.discover())[0]
            if left:
                raise RuntimeError(f"The firewall did not take your settings back: {len(left)} still differ.")
        if may_be_off and is_sqm_off_profile(fingerprint(normalize(live))):  # only a test of SQM off turns it off
            _edit(record_id, unsure=True)
            reshape(provider, baseline)
            if fingerprint(normalize(provider.discover())) != home:
                raise RuntimeError("The firewall did not turn SQM back on.")
    _edit(record_id, finished_at=datetime.now(timezone.utc), unsure=False, **({"note": note} if note else {}))
    _owes = False


def keep_promises() -> None:
    """Every scheduler tick: if the settings could not be put back (the firewall didn't answer, or
    the pipeline was taken), do it now that it is free. Not the same write again: the firewall is
    read first, and only what still differs is written."""
    global _owes, _retry_at
    if _running is not None or _owes is False or time.monotonic() < _retry_at:
        return
    with session_scope() as session:
        still_open = session.scalars(select(AlldayPair.id).where(AlldayPair.finished_at.is_(None))
                                     .order_by(AlldayPair.id)).all()
    _owes = bool(still_open)
    if not still_open:
        return
    try:
        with coordinator.try_hold(OWNER):
            for record_id in still_open:
                _put_back(get_provider(), record_id)
            log.info("Your settings are back")
    except coordinator.CoordinatorBusy:
        return
    except Exception:  # noqa: BLE001 — tried again
        log.exception("Your settings are NOT back yet; trying again in %.0f s", RETRY_S)
        _retry_at = time.monotonic() + RETRY_S


__all__ = ["active", "halt", "hurry", "keep_promises", "owes", "putting_back", "read_live", "run",
           "seconds_to_wait", "serving", "step", "wait", "waiting_for"]
