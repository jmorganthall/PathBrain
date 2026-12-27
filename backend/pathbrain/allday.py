"""All-day testing: the live settings against known good profiles, a pair at a time.

While a PC is free in the hours a person allowed on it (`testing_hours`; none set means any hour
it is idle), one **set** follows another: two pairs of the settings that are live and one rival,
measured back to back on that PC as live, rival, rival, live. So a set costs two switches, each
side goes first once, and it starts and ends on the live settings. Anything that needs the
pipeline or the firewall waiting its turn ends a set after its first pair, with the live settings
back on. Between sets the pipeline is free, so queued jobs, monitoring, the crown follower, the
nightly race and a waiting update all get in.

There is no pause between sets. The write ledger found that one setting took the line down, never
how often PathBrain wrote (`firewall_guard`), and that setting is never written.

The NAS measures nothing here, so its runs are ``RunStatus.PC_ONLY``: the lab judges them and the
NAS rankings never see them. Loads from hours that allow a PC in use are judged apart.

While it is on, the nightly race puts the profiles the PC hasn't tried first (`night_leaves`), and
hands each one over once it has been tried enough.

**Off until a person turns it on**, and what keeps it safe once it is:

- It starts only when nothing holds or waits for the pipeline, no nightly race is near, and a
  PC is ready *before* anything is written. It holds the coordination lock for the pair.
- Rivals are known good (`known_good`), with stored settings that this firewall can take and a
  switch that is known not to interrupt traffic. SQM off is never one, and nothing runs while
  SQM is off.
- Every write goes through ``firewall_write``, and the pair is on record before the first one.
  Pausing, turning it off, a PC that goes away and an error all end in `_put_back`. If the
  firewall doesn't answer, `keep_promises` tries again, also at the next start.
- Settings somebody changed meanwhile are left as they are.
- Someone starting to use the PC ends the pair before its next round of page loads, unless the
  hours allow that.
- One firewall error pauses it for 12 hours.
"""
from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import coordinator, desktop, duel, job_queue, known_good, lab, lab_pairs, profile_names, run_now, testing_hours, update_gate
from .config_store import get_config, save_config
from .database import session_scope
from .domain.allday import (AlldayConfig, AlldayDetail, AlldayProfile, AlldayResult, AlldaySet, AlldayView)
from .domain.lab import HeadToHead, LabConfig, Matchups
from .domain.pipes import Pipes
from .firewall_write import apply_changes, reshape
from .logging_config import get_logger
from .models import AlldayPair, FirewallWrite, Run, RunStatus
from .providers import get_provider
from .session_runtime import describe_failure
from .settings_overrides import effective_fingerprint, effective_settings
from .settings_profile import fingerprint, is_sqm_off_profile, normalize, plan_apply, unreachable_fields
from .timezones import schedule_zone

log = get_logger("allday")

OWNER = "allday"
#: How many rivals PathBrain picks when nobody chose any.
RIVALS = 3
#: Profiles offered for choosing.
CHOICES = 12
#: Let the line settle after a switch before a page is loaded.
SETTLE_S = 10.0
#: Lab measures that aren't milliseconds.
NOT_MS = ("layout_shift", "long_task_count")
#: A pair starts only if its hours have this long left. It needs about 4.
PAIR_MINUTES = 8
#: Kept clear before the nightly race, so a pair under way ends in time.
NIGHT_MARGIN_MINUTES = 10
#: After a pair that didn't work out on the PC, or settings changed by hand.
RETRY_MINUTES = 5
#: After finding nothing to switch to.
NOTHING_MINUTES = 10
#: Closing the test tab on the PC means "not now": wait this long.
SHOOED_MINUTES = 60
#: How long until settings that could not be put back are tried again.
RETRY_S = 120.0
#: The picked rivals are looked up again this often for the page; every pair looks afresh.
PICKS_S = 600.0

_lock = threading.Lock()
_running = False
_looking = False  # what runs is a first look (`first_look`), which borrows this module's switching
_restoring = False
_stop: str | None = None
_not_before = 0.0  # monotonic
_retry_at = 0.0  # monotonic
_owes: bool | None = None  # is a pair still open? None: not looked up since the start
_picks: tuple[float, list[str]] | None = None
_at_home: list | None = None  # the live settings as read when the set under way began


class CannotSet(ValueError):
    """The change can't be made; the message says why."""


class _Halted(Exception):
    """The pair ends early, for a reason that is nobody's fault."""


class _NotTaken(RuntimeError):
    """The firewall answered, but reads as another profile than the one written."""


class _ChangedByHand(Exception):
    """The firewall is on neither of the pair's profiles: somebody else set it."""


def _settings_of(fingerprint: str) -> Pipes | None:
    """The profile's stored settings, from the latest run that captured them."""
    with session_scope() as session:
        return session.scalars(
            select(effective_settings())
            .where(effective_fingerprint() == fingerprint, effective_settings().is_not(None))
            .order_by(Run.created_at.desc()).limit(1)
        ).first()


def reset() -> None:
    """Forget everything (tests)."""
    global _running, _looking, _restoring, _stop, _not_before, _retry_at, _owes, _picks, _at_home
    with _lock:
        _running = _looking = _restoring = False
        _at_home = None
        _stop, _not_before, _retry_at, _owes, _picks = None, 0.0, 0.0, None, None


def active() -> bool:
    return _running


def _config(session: Session) -> AlldayConfig:
    return AlldayConfig.model_validate(get_config(session)["allday"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _paused(cfg: AlldayConfig, now: datetime) -> bool:
    return cfg.paused_until is not None and now < lab.as_utc(cfg.paused_until)


# ── What a person can press ─────────────────────────────────────────────────────────────


def change(session: Session, ask: AlldaySet) -> None:
    """Turn it on or off, or choose the profiles. Turning it off ends a pair under way."""
    global _picks, _not_before
    new = ask.model_dump(exclude_none=True)
    for fp in ask.profiles or []:
        if is_sqm_off_profile(fp):
            raise CannotSet("SQM off is only tested at night.")
        if not _settings_of(fp):
            raise CannotSet(f"PathBrain has no stored settings for {fp}.")
    if ask.enabled:
        _not_before = 0.0
    if ask.enabled is not None:
        new.update(paused_until=None, paused_because=None)
    if new:
        save_config(session, {"allday": new})
        log.info("All-day testing changed: %s", new)
    _picks = None
    if ask.enabled is False:
        halt("It was turned off.")


def pause(session: Session, zone: str) -> None:
    """Nothing more today. A pair under way ends now and the settings go back."""
    local = _now().astimezone(schedule_zone({"timezone": zone}))
    until = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    _pause(session, until, None)
    halt("It was paused.")


def _pause(session: Session, until: datetime, because: str | None) -> None:
    save_config(session, {"allday": {"paused_until": until.astimezone(timezone.utc).isoformat(),
                                      "paused_because": because}})
    log.info("All-day testing paused until %s%s", until.isoformat(), f": {because}" if because else "")


def resume(session: Session) -> None:
    global _not_before
    _not_before = 0.0
    save_config(session, {"allday": {"paused_until": None, "paused_because": None}})


def halt(reason: str, *, look: bool = False) -> None:
    """End the pair under way (``look``: the first look), if any, and put the settings back."""
    global _stop
    with _lock:
        if _running and _looking == look:
            _stop = reason


# ── Which profiles ──────────────────────────────────────────────────────────────────────


def _able(session: Session, fingerprints: list[str], live, home: str, most: int) -> list[str]:
    """Those this firewall can be put on, that would change something, and whose switch leaves the
    connection alone (`known_good.quiet_fields`)."""
    quiet = known_good.quiet_fields(session)
    out: list[str] = []
    for fp in fingerprints:
        if len(out) == most:
            break
        target = None if fp == home or is_sqm_off_profile(fp) else _settings_of(fp)
        if not target or unreachable_fields(target, live):
            continue
        changes = plan_apply(target, live)[0]
        if changes and {c["param"] for c in changes} <= quiet:
            out.append(fp)
    return out


def _known_good(session: Session, home: str) -> list[str]:
    return known_good.best_first(session, lab.crown_matchups(session), home)


def _rivals(session: Session, live, home: str) -> list[str]:
    global _picks
    chosen = _config(session).profiles
    rivals = _able(session, chosen or _known_good(session, home), live, home, len(chosen) or RIVALS)
    _picks = (time.monotonic(), rivals)
    return rivals


def night_leaves(session: Session, found: Matchups, defender: str, live: list[dict]) -> tuple[set[str], bool]:
    """What this takes off the nightly race while it is on: the profiles it covers, and whether
    it takes over a profile the night has tried enough (not when a person chose the list).
    ``live`` is the normalized settings the night switches from."""
    cfg = _config(session)
    if not cfg.enabled:
        return set(), False
    quiet = known_good.quiet_fields(session)
    covers = cfg.profiles or known_good.best_first(session, found, defender)
    return ({fp for fp in covers if (there := _settings_of(fp)) and known_good.switched(live, there) <= quiet},
            not cfg.profiles)


def _next_rival(session: Session, home: str, rivals: list[str]) -> tuple[str, bool]:
    """The rival with the fewest pairs against the live settings this week, and whether the live
    settings go first: the sides take turns."""
    since = _now() - timedelta(days=7)
    done = Counter(session.scalars(select(AlldayPair.rival_fingerprint).where(
        AlldayPair.home_fingerprint == home, AlldayPair.measured.is_(True), AlldayPair.started_at >= since)))
    rival = min(rivals, key=lambda fp: done[fp])
    return rival, done[rival] % 2 == 0


# ── When ────────────────────────────────────────────────────────────────────────────────


def _waiting_for(session: Session, now: datetime, only: str | None = None) -> tuple[str | None, str | None]:
    """``(the PC a pair would use, why none starts now)``; one of them is None. ``only``: no PC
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
    if owner and not _running:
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
    return device, None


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


def _may_start() -> bool:
    return not _running and _owes is False and time.monotonic() >= _not_before


def _launch(target: Callable[..., None], *args, look: bool = False) -> None:
    global _running, _looking, _stop
    with _lock:
        _running, _looking, _stop = True, look, None
    threading.Thread(target=target, args=args, name="pathbrain-allday", daemon=True).start()


def _landed() -> None:
    """The thread that switches is done."""
    global _running, _looking, _restoring, _at_home
    with _lock:
        _running = _looking = _restoring = False
        _at_home = None


def step(*, hold: bool = False) -> bool:
    """Scheduler tick: start a pair if one is due. True when it did. ``hold``: the server is short
    of memory or busy, so nothing scheduled may start."""
    if hold or not _may_start():
        return False
    now = _now()
    with session_scope() as session:
        cfg = _config(session)
        if not cfg.enabled or _paused(cfg, now):
            return False
        device, _why = _waiting_for(session, now)
        if device is None:
            return False
        lab_cfg = lab.lab_config(get_config(session)).model_copy(update={"device": device})
    _launch(_drive, device, lab_cfg)
    return True


def _wait(minutes: float) -> None:
    global _not_before
    _not_before = max(_not_before, time.monotonic() + minutes * 60)


# ── One pair ────────────────────────────────────────────────────────────────────────────


def _drive(device: str, lab_cfg: LabConfig) -> None:
    try:
        with coordinator.try_hold(OWNER) as lease:
            _set(device, lab_cfg, lease)
    except coordinator.CoordinatorBusy:
        pass  # something else got there first
    except coordinator.LeaseRevoked as exc:
        log.error("All-day testing lost the pipeline; the settings go back when it is free: %s", exc)
    except Exception as exc:  # noqa: BLE001 — recorded, never crash the thread
        log.exception("All-day testing: a pair failed")
        _give_up_today(describe_failure(exc))
    finally:
        _landed()


def _give_up_today(why: str) -> None:
    """An error on the firewall during a workday is not something to keep trying."""
    with session_scope() as session:
        _pause(session, _now() + timedelta(hours=12), why)


def _set(device: str, lab_cfg: LabConfig, lease: coordinator.Lease) -> None:
    """Up to two pairs against one rival, starting and ending on the live settings."""
    global _at_home
    provider = get_provider()
    live = _at_home = provider.discover()
    baseline = normalize(live)
    home = fingerprint(baseline)
    if is_sqm_off_profile(home) or any("enabled" in p and p["enabled"] is False for p in baseline):
        log.info("All-day testing: SQM is off, so nothing is switched")
        _wait(NOTHING_MINUTES)
        return
    with session_scope() as session:
        rivals = _rivals(session, live, home)
        if not rivals:
            log.info("All-day testing: no other good profile this firewall can take")
            _wait(NOTHING_MINUTES)
            return
        rival, home_first = _next_rival(session, home, rivals)
    target = _settings_of(rival) or []
    if not home_first:  # an earlier set ended after its first pair, so this one evens it out
        _pair(provider, device, lab_cfg, lease, (home, baseline), (rival, target), home_first=False)
    elif _pair(provider, device, lab_cfg, lease, (home, baseline), (rival, target), home_first=True):
        _pair(provider, device, lab_cfg, lease, (home, baseline), (rival, target), home_first=False)


def _go_on(device: str) -> bool:
    """May the set's second pair follow at once? Not when anything else is waiting."""
    with session_scope() as session:
        now, cfg = _now(), _config(session)
        return (_stop is None and cfg.enabled and not _paused(cfg, now)
                and _waiting_for(session, now)[0] == device)


def _open_pair(device: str, home: str, rival: str, baseline: list[dict], *, look: bool = False) -> int:
    """A new pair on record. One still open is this set's first pair, on the same rival: it closes
    in the same step, so at no moment is the firewall away from home without a pair that says so.
    ``look``: a step of the first look. The one still open is its step before, on another profile,
    so the new one starts out ``unsure``."""
    global _owes
    with session_scope() as session:
        still_open = select(AlldayPair).where(AlldayPair.finished_at.is_(None), AlldayPair.home_fingerprint == home)
        for before in session.scalars(still_open if look else still_open.where(AlldayPair.rival_fingerprint == rival)):
            before.finished_at = _now()
        pair = AlldayPair(device=device, home_fingerprint=home, rival_fingerprint=rival, baseline=baseline,
                          unsure=look, note="A step of the first look." if look else None)
        session.add(pair)
        session.flush()
        pair_id = pair.id
    _owes = True
    return pair_id


def _pair(provider, device: str, lab_cfg: LabConfig, lease: coordinator.Lease,
          here: tuple[str, list[dict]], there: tuple[str, list[dict]], *, home_first: bool) -> bool:
    """One pair. True: the firewall was left on the rival, because the next pair starts with it."""
    global _restoring
    (home, baseline), (rival, _target) = here, there
    with session_scope() as session:
        names = profile_names.names_for(session, [home, rival])
    pair_id = _open_pair(device, home, rival, baseline)
    note: str | None = None
    failed: Exception | None = None
    tests: list[int] = []
    try:
        for fp, settings in (here, there) if home_first else (there, here):
            _check(lease)
            reads = fingerprint(normalize(provider.discover()))
            if reads not in (home, rival):
                raise _ChangedByHand("The firewall settings were changed.")
            if reads != fp:
                _switch(provider, pair_id, settings, fp)
                _settle(lease)
            tests.append(_measure(provider, fp, device, lab_cfg, lease, label=f"All-day · {names[fp]}",
                                  notes=f"All-day pair {pair_id}, on {device}"))
        with session_scope() as session:
            lab_pairs.record(session, tests[0], tests[1], "all_day")
        _edit(pair_id, measured=True)
    except coordinator.LeaseRevoked:
        raise  # someone else has the firewall now: `keep_promises` puts it right once it is free
    except (_Halted, _ChangedByHand) as exc:
        note = str(exc)
        if _stop is None:
            _wait(RETRY_MINUTES)
    except Exception as exc:  # noqa: BLE001 — told after the settings are back
        failed, note = exc, describe_failure(exc)
    lease.check()
    if note is None and home_first and _go_on(device):
        return True
    _restoring = True
    _put_back(provider, pair_id, note)
    if failed is not None:
        raise failed
    log.info("All-day pair %s on %s: %s against %s, %s", pair_id, device, names[home], names[rival],
             note or "both measured")
    return False


def _check(lease: coordinator.Lease) -> None:
    lease.check()
    lease.beat()
    if _stop is not None:
        raise _Halted(_stop)


def _settle(lease: coordinator.Lease) -> None:
    until = time.monotonic() + SETTLE_S
    while time.monotonic() < until:
        _check(lease)
        time.sleep(min(0.5, SETTLE_S))


def _edit(pair_id: int, **fields) -> None:
    with session_scope() as session:
        pair = session.get_one(AlldayPair, pair_id)
        for name, value in fields.items():
            setattr(pair, name, value)


def _switch(provider, pair_id: int, settings: list[dict], fp: str) -> None:
    """One switch, checked. On record first, so a crash part-way through is put right."""
    _edit(pair_id, unsure=True)
    apply_changes(provider, plan_apply(settings, provider.discover())[0])
    reached = fingerprint(normalize(provider.discover()))
    if reached != fp:
        raise _NotTaken(f"The firewall did not take profile {fp}; it reads as {reached}.")
    _edit(pair_id, unsure=False)


_ENDED = {
    "not_ready": "The PC was no longer free.",
    "not_started": "The PC didn't start.",
    "timed_out": "The PC took too long.",
    "abandoned": "The test tab was closed on the PC.",
    "off": "Testing on PCs was switched off.",
}


def _measure(provider, fp: str, device: str, cfg: LabConfig, lease: coordinator.Lease, *, label: str, notes: str,
             kept_as: RunStatus = RunStatus.PC_ONLY) -> int:
    """One turn of the PC on ``fp``, as a run of its own. Returns the run."""
    settings = normalize(provider.discover())
    with session_scope() as session:
        run = Run(label=label, status=RunStatus.RUNNING, iterations=1, started_at=_now(),
                  settings=settings, settings_fingerprint=fingerprint(settings), notes=notes)
        session.add(run)
        session.flush()
        run_id = run.id
    problem: str | None = "PathBrain hit an error during it."
    try:
        outcome = desktop.give_turn(run_id, cfg, stopped=lambda: _stop is not None or lease.revoked or desktop.taken_back(device), beat=lease.beat)
        lease.check()
        if outcome == "abandoned":
            _wait(SHOOED_MINUTES)
        if fingerprint(normalize(provider.discover())) != fp:
            problem = "The firewall settings were changed during the test."
            raise _ChangedByHand(problem)
        problem = (_stop or "Someone started using the PC.") if outcome == "stopped" else _ENDED[outcome] if outcome in _ENDED else None
    finally:
        with session_scope() as session:
            run = session.get_one(Run, run_id)
            if run.status != RunStatus.RUNNING:
                problem = problem or "It was cancelled."  # from the jobs menu, which closed the run
            else:
                run.status = kept_as if problem is None else RunStatus.FAILED
                run.error, run.finished_at = problem, _now()
    if problem is not None:
        raise _Halted(problem)
    return run_id


# ── Putting the settings back ───────────────────────────────────────────────────────────


def _someone_else_wrote(session: Session, pair: AlldayPair) -> bool:
    return session.scalar(select(func.count(FirewallWrite.id)).where(
        FirewallWrite.at >= pair.started_at, FirewallWrite.outcome.in_(("ok", "verified")),
        or_(FirewallWrite.owner.is_(None), FirewallWrite.owner != OWNER))) > 0


def _put_back(provider, pair_id: int, note: str | None = None) -> None:
    """The live settings back on the firewall, checked, and the pair closed. Raises, with the pair
    still open, when the firewall doesn't take them. Settings changed by anyone else stay."""
    global _owes
    with session_scope() as session:
        pair = session.get_one(AlldayPair, pair_id)
        baseline, home, ours = pair.baseline, pair.home_fingerprint, (pair.home_fingerprint, pair.rival_fingerprint)
        may_be_off = pair.unsure or is_sqm_off_profile(pair.rival_fingerprint)
        unsure, replaced = pair.unsure, _someone_else_wrote(session, pair)
    live = provider.discover()
    if replaced or (not unsure and fingerprint(normalize(live)) not in ours):
        note = "The firewall settings were changed during it, so they were left as they are."
        log.warning("All-day pair %s: %s", pair_id, note)
    else:
        changes = plan_apply(baseline, live)[0]
        if changes:
            _edit(pair_id, unsure=True)
            apply_changes(provider, changes)
            left = plan_apply(baseline, provider.discover())[0]
            if left:
                raise RuntimeError(f"The firewall did not take your settings back: {len(left)} still differ.")
        if may_be_off and is_sqm_off_profile(fingerprint(normalize(live))):  # only the first look turns SQM off
            _edit(pair_id, unsure=True)
            reshape(provider, baseline)
            if fingerprint(normalize(provider.discover())) != home:
                raise RuntimeError("The firewall did not turn SQM back on.")
    _edit(pair_id, finished_at=_now(), unsure=False, **({"note": note} if note else {}))
    _owes = False


def keep_promises() -> None:
    """Every scheduler tick: if a pair could not put the settings back (the firewall didn't answer,
    or the pipeline was taken), do it now that it is free. Not the same write again: the firewall
    is read first, and only what still differs is written."""
    global _owes, _retry_at
    if _running or _owes is False or time.monotonic() < _retry_at:
        return
    with session_scope() as session:
        open_pairs = session.scalars(select(AlldayPair.id).where(AlldayPair.finished_at.is_(None))
                                     .order_by(AlldayPair.id)).all()
    _owes = bool(open_pairs)
    if not open_pairs:
        return
    try:
        with coordinator.try_hold(OWNER):
            for pair_id in open_pairs:
                _put_back(get_provider(), pair_id)
            log.info("All-day testing: your settings are back")
    except coordinator.CoordinatorBusy:
        return
    except Exception:  # noqa: BLE001 — tried again
        log.exception("All-day testing: your settings are NOT back yet; trying again in %.0f s", RETRY_S)
        _retry_at = time.monotonic() + RETRY_S


# ── Reads ───────────────────────────────────────────────────────────────────────────────


def _named(session: Session, fingerprints: list[str]) -> list[AlldayProfile]:
    names = profile_names.names_for(session, fingerprints)
    return [AlldayProfile(fingerprint=fp, name=names[fp]) for fp in fingerprints]


def _read_live() -> list:
    """The person's own settings: during a set, the ones it started from."""
    return _at_home if _at_home is not None else get_provider().discover()


def _shown_rivals(session: Session) -> list[str]:
    """The rivals as last looked up, so an open page doesn't keep asking the firewall."""
    if _picks is not None and time.monotonic() - _picks[0] < PICKS_S:
        return _picks[1]
    try:
        live = _read_live()
        return _rivals(session, live, fingerprint(normalize(live)))
    except Exception:  # noqa: BLE001 — the page still shows the switch
        log.warning("All-day testing: the firewall could not be read for the page", exc_info=True)
        return _config(session).profiles


def view(session: Session) -> AlldayView:
    now, cfg = _now(), _config(session)
    say: Callable[..., AlldayView] = lambda state, says, until=None: AlldayView(
        enabled=cfg.enabled, state=state, says=says, paused_until=until,
        automatic=not cfg.profiles, profiles=_named(session, rivals),
        pairs_today=session.scalar(select(func.count(AlldayPair.id)).where(
            AlldayPair.measured.is_(True), AlldayPair.started_at >= now - timedelta(days=1))) or 0)
    rivals = _shown_rivals(session)
    if not _looking and (_restoring or (_running and _stop is not None)):
        return say("restoring", "Putting your settings back.")
    if _owes and not _running:
        return say("restoring", "Your settings are not back yet: the firewall didn't take them. Trying again every 2 minutes.")
    if _running and not _looking:
        return say("testing", "Testing a pair now.")
    if not cfg.enabled:
        return say("off", "Off. Nothing switches.")
    if _paused(cfg, now):
        because = f" {cfg.paused_because}" if cfg.paused_because else ""
        return say("paused", f"Paused.{because}", lab.as_utc(cfg.paused_until))
    if _looking:
        return say("waiting", "Waiting for the first look.")
    _device, why = _waiting_for(session, now)
    if why is None and not rivals:
        why = "There is no other good profile this firewall can take."
    left = _not_before - time.monotonic()
    if why is None and left > 60:
        why = f"Next pair in about {round(left / 60)} minutes."
    return say("waiting", why or "The next pair starts within a minute.")


def _in_ms(h: HeadToHead, fp: str) -> str:
    """How much faster or slower ``fp`` was, each judged measure in its own unit."""
    parts = []
    judged = h.grade or h.judged_on  # a chosen grading rule is told by the measures it multiplies
    for m in h.metrics:
        if m.metric not in judged or m.gap is None:
            continue
        ahead = m.gap if fp == h.a else -m.gap
        amount = f"{abs(ahead):.2g}" if m.metric in NOT_MS else f"{abs(ahead):.0f} ms"
        good, bad = ("faster", "slower") if "paint" in m.metric else ("lower", "higher")
        parts.append(f"{lab.METRIC_WORDS[m.metric]} {f'{amount} {good if ahead > 0 else bad}' if ahead else 'even'}")
    parts += [f"clearly worse on {c.site}" for c in h.site_calls if (c.better == "a") != (fp == h.a)]
    return ", ".join(dict.fromkeys(parts))


def detail(session: Session) -> AlldayDetail:
    """The live settings against every profile they met on a PC, and what can be chosen."""
    cfg = _config(session)
    try:
        live = _read_live()
    except Exception:  # noqa: BLE001 — said on the page
        log.warning("All-day testing: the firewall could not be read", exc_info=True)
        return AlldayDetail(results=[], choices=_named(session, cfg.profiles))
    home = fingerprint(normalize(live))
    offered = _able(session, list(dict.fromkeys([*cfg.profiles, *_known_good(session, home)])), live, home, CHOICES)
    results: list[AlldayResult] = []
    for condition in (lab.CROWN_CONDITION, lab.IN_USE):
        for h in lab.matchups(session, condition=condition).matchups:
            if home not in (h.a, h.b):
                continue
            rival = h.b if h.a == home else h.a
            won = None if h.winner is None else "live" if (h.winner == "a") == (h.a == home) else "rival"
            results.append(AlldayResult(rival=_named(session, [rival])[0], pairs=h.pairs, winner=won,
                                         says=_in_ms(h, rival), in_use=condition == lab.IN_USE))
    results.sort(key=lambda r: (r.in_use, -r.pairs))
    return AlldayDetail(live=_named(session, [home])[0], results=results, choices=_named(session, offered))


__all__ = ["CannotSet", "active", "change", "detail", "halt", "keep_promises", "pause", "resume", "step", "view"]
