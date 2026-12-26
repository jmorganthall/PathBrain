"""Blind A/B sessions (S28): swap two profiles in a hidden order while a person browses, and
ask which stretch felt better.

A sitting is a few pairs. In each pair both profiles are live once, in an order drawn at
random; the person browses the same pages in both stretches and says whether the second felt
better, the same or worse. The answer goes into ``perception_ratings`` with the times of both
stretches, so the page loads the extension recorded in them can be lined up with it
(``calibration.blind_compare``).

What keeps it blind: nothing served while the session runs says which profile is live, and
every switch takes at least ``SWITCH_S``, because a switch to the profile already live writes
nothing and would otherwise be noticeably quicker.

What keeps it safe: it holds the coordination lock throughout, so nothing else measures or
writes meanwhile. Every write goes through ``firewall_write``. It writes nothing until the
person says they're ready, so a session that waited in the queue overnight starts, finds
nobody, and ends without touching the firewall. The settings found at the start are put back
when it ends for any reason, including nobody pressing anything for ``IDLE_LIMIT_S``, and at
the next startup if the process died (``reconcile_interrupted_blind_sessions``).
"""
from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone

from sqlalchemy import select

from . import coordinator
from .config_store import get_config
from .database import session_scope
from .domain.blind import BlindJob, BlindPair, BlindRate, BlindSessionView, Phase, Pipes
from .firewall_write import apply_changes
from .lab import lab_config
from .logging_config import get_logger
from .models import BlindSession, BlindSessionStatus, PerceptionRating, Run
from .providers import get_provider
from .session_runtime import SessionAbort, describe_failure
from .settings_overrides import effective_fingerprint, effective_settings
from .settings_profile import describe_unreachable, normalize, plan_apply, unreachable_fields

log = get_logger("blind_ab")

#: The shortest a switch may look, whether or not anything had to be written.
SWITCH_S = 15.0
#: With no press on the page for this long, the session ends and puts the settings back.
IDLE_LIMIT_S = 10 * 60.0
#: How often a waiting session shows the pipeline watchdog it is alive.
_POLL_S = 5.0

_order = random.SystemRandom()


class StepStale(RuntimeError):
    """The press was for a step the session has already left (a double tap, an old tab)."""


class _Stopped(Exception):
    """The person ended the session."""


class _NobodyThere(Exception):
    """No press within ``IDLE_LIMIT_S``."""


class _Live:
    """The running session's state: what the page shows, and the press it is waiting for."""

    def __init__(self, session_id: int, pairs: int) -> None:
        self.id = session_id
        self.pairs = pairs
        self.phase: Phase = "ready"
        self.step = 1
        self.pair_no = 0
        self.slot: int | None = None
        self.rated = 0
        self.answer: BlindRate | None = None
        self.pressed = False
        self.stop = False


_cond = threading.Condition()
_live: _Live | None = None


def active() -> bool:
    return _live is not None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _settings_of(fingerprint: str) -> Pipes | None:
    """The profile's stored settings, from the latest run that captured them."""
    with session_scope() as session:
        return session.scalars(
            select(effective_settings())
            .where(effective_fingerprint() == fingerprint, effective_settings().is_not(None))
            .order_by(Run.created_at.desc()).limit(1)
        ).first()


def check(fingerprint_a: str, fingerprint_b: str) -> None:
    """Raise ``ValueError`` with the reason if these two can't be compared."""
    if fingerprint_a == fingerprint_b:
        raise ValueError("Pick two different profiles.")
    live = get_provider().discover()
    for fp in (fingerprint_a, fingerprint_b):
        target = _settings_of(fp)
        if not target:
            raise ValueError(f"No stored settings for profile {fp}.")
        missing = unreachable_fields(target, live)
        if missing:
            raise ValueError(f"The firewall can't be put on profile {fp}: {describe_unreachable(missing)}.")
    a, b = _settings_of(fingerprint_a), _settings_of(fingerprint_b)
    if not plan_apply(a, _as_live(live, b))[0]:
        raise ValueError("Those two profiles set the firewall the same way, so there is nothing to compare.")


def _as_live(live, target: list[dict] | None):
    """``live`` as it would read with ``target`` applied."""
    changes, _ = plan_apply(target, live)
    out = []
    for cfg in live:
        mine = {c["field"]: c["value"] for c in changes
                if "uuid" in cfg.extra and c["pipe_uuid"] == cfg.extra["uuid"]}
        out.append(replace(cfg, **mine))
    return out


def start(fingerprint_a: str, fingerprint_b: str, pairs: int) -> int:
    """Start a session and return its id. The job queue calls this when the pipeline is free."""
    global _live
    check(fingerprint_a, fingerprint_b)
    with _cond:
        if _live is not None:
            raise RuntimeError("A blind test is already running.")
        with session_scope() as session:
            row = BlindSession(fingerprint_a=fingerprint_a, fingerprint_b=fingerprint_b, pairs=pairs,
                               status=BlindSessionStatus.PENDING)
            session.add(row)
            session.flush()
            session_id = row.id
        _live = _Live(session_id, pairs)
        threading.Thread(target=_drive, args=(_live, fingerprint_a, fingerprint_b),
                         name="pathbrain-blind-ab", daemon=True).start()
    log.info("Blind test %s started: %s pair(s)", session_id, pairs)
    return session_id


# ── What the page can press ─────────────────────────────────────────────────────────────


def _press(step: int, phases: tuple[Phase, ...], act: Callable[[_Live], None]) -> None:
    with _cond:
        if _live is None or _live.step != step or _live.phase not in phases or _live.pressed:
            raise StepStale("That step is already over; the page will catch up.")
        act(_live)
        _live.pressed = True
        _cond.notify_all()


def advance(step: int) -> None:
    """ "I'm ready", or "done browsing this stretch"."""
    _press(step, ("ready", "browsing"), lambda live: None)


def rate(answer: BlindRate) -> None:
    def keep(live: _Live) -> None:
        live.answer = answer

    _press(answer.step, ("rating",), keep)


def stop() -> bool:
    """End the session and put the settings back. True if one was running."""
    with _cond:
        if _live is None:
            return False
        _live.stop = True
        _cond.notify_all()
    return True


# ── The session thread ──────────────────────────────────────────────────────────────────


def _enter(live: _Live, phase: Phase, *, slot: int | None = None) -> None:
    with _cond:
        live.phase, live.slot = phase, slot
        live.step += 1
        live.pressed, live.answer = False, None


def _pause(live: _Live, lease: coordinator.Lease, until: float, done: Callable[[], bool]) -> bool:
    """Wait until ``done()`` or the clock passes ``until``, staying alive to the watchdog and
    leaving at once on a stop. True if ``done()`` came true."""
    with _cond:
        while True:
            lease.check()
            lease.beat()
            if live.stop:
                raise _Stopped
            if done():
                return True
            left = until - time.monotonic()
            if left <= 0:
                return False
            _cond.wait(min(_POLL_S, left))


def _await_press(live: _Live, lease: coordinator.Lease) -> None:
    if not _pause(live, lease, time.monotonic() + IDLE_LIMIT_S, lambda: live.pressed):
        raise _NobodyThere


def _switch(live: _Live, lease: coordinator.Lease, provider, target: list[dict]) -> None:
    """Put the firewall on ``target``, check it took, and take the same time either way."""
    _enter(live, "switching")
    until = time.monotonic() + SWITCH_S
    _apply(provider, target)
    lease.beat()
    _require(provider, target, "The firewall did not take the profile")
    _pause(live, lease, until, lambda: False)


def _apply(provider, target: list[dict]) -> None:
    changes, _ = plan_apply(target, provider.discover())
    apply_changes(provider, changes)


def _require(provider, target: list[dict], problem: str) -> None:
    left, _ = plan_apply(target, provider.discover())
    if left:
        # The field names would give the profile away, and this text reaches the page.
        log.error("Blind test: %s: %s", problem, [(c["label"], c["field"]) for c in left])
        raise SessionAbort(f"{problem} ({len(left)} setting(s) differ), so the session stopped.")


def _browse(live: _Live, lease: coordinator.Lease, provider, target: list[dict],
            slot: int) -> tuple[datetime, datetime]:
    _switch(live, lease, provider, target)
    began = _now()
    _enter(live, "browsing", slot=slot)
    _await_press(live, lease)
    ended = _now()
    _require(provider, target, "The firewall settings changed while you were browsing")
    return began, ended


def _run_pairs(live: _Live, lease: coordinator.Lease, provider, profiles: dict[str, list[dict]]) -> None:
    a, b = profiles
    # Each profile goes first equally often (give or take one), in shuffled order.
    a_first = [i % 2 == 0 for i in range(live.pairs)]
    if live.pairs % 2 and _order.random() < 0.5:
        a_first = [not x for x in a_first]
    _order.shuffle(a_first)
    for n, lead in enumerate(a_first, start=1):
        first, second = (a, b) if lead else (b, a)
        with _cond:
            live.pair_no = n
        first_from, first_to = _browse(live, lease, provider, profiles[first], 1)
        second_from, second_to = _browse(live, lease, provider, profiles[second], 2)
        _enter(live, "rating")
        _await_press(live, lease)
        answer = live.answer
        assert answer is not None  # rate() sets it before the press it wakes us with
        with session_scope() as session:
            session.add(PerceptionRating(
                session_id=live.id, pair_no=n, first_fingerprint=first, second_fingerprint=second,
                first_from=first_from, first_to=first_to, second_from=second_from, second_to=second_to,
                rating=answer.rating, note=(answer.note or "").strip() or None))
        with _cond:
            live.rated = n


def _drive(live: _Live, fingerprint_a: str, fingerprint_b: str) -> None:
    global _live
    status, error = BlindSessionStatus.COMPLETE, None
    try:
        with coordinator.hold(f"blind-ab#{live.id}", abort=lambda: live.stop) as lease:
            provider = get_provider()
            baseline: list[dict] | None = None
            try:
                _await_press(live, lease)  # nothing is read or written before this
                profiles = {fp: _settings_of(fp) or [] for fp in (fingerprint_a, fingerprint_b)}
                if not all(profiles.values()):
                    raise SessionAbort("A profile's stored settings are gone, so nothing was changed.")
                baseline = normalize(provider.discover())
                with session_scope() as session:
                    row = session.scalars(select(BlindSession).where(BlindSession.id == live.id)).one()
                    row.baseline, row.status = baseline, BlindSessionStatus.RUNNING
                _run_pairs(live, lease, provider, profiles)
            except _Stopped:
                status = BlindSessionStatus.CANCELLED
            except _NobodyThere:
                status = BlindSessionStatus.CANCELLED
                error = f"Nothing was pressed for {IDLE_LIMIT_S / 60:.0f} minutes, so the session ended."
            except coordinator.LeaseRevoked:
                # Another session holds the firewall now, and a restore would land on top of it.
                baseline = None
                raise
            except Exception as exc:  # noqa: BLE001 — recorded on the session, after the restore
                log.exception("Blind test %s failed", live.id)
                status, error = BlindSessionStatus.FAILED, describe_failure(exc)
            finally:
                if baseline is not None:
                    _enter(live, "restoring")
                    try:
                        _apply(provider, baseline)
                        _require(provider, baseline, "The firewall did not take your settings back")
                    except Exception as exc:  # noqa: BLE001 — must be told, never raised out of cleanup
                        log.exception("Blind test %s: restore failed", live.id)
                        status = BlindSessionStatus.FAILED
                        error = ("Your settings were NOT put back. Apply your usual profile from Profile "
                                 f"standings. {describe_failure(exc)}")
    except coordinator.CoordinatorAborted:
        status = BlindSessionStatus.CANCELLED
    except coordinator.LeaseRevoked as exc:
        log.error("Blind test %s: lost the pipeline: %s", live.id, exc)
        status = BlindSessionStatus.FAILED
        error = ("Another job took over the firewall, so your settings were NOT put back here. Check "
                 "which profile is live on Profile standings.")
    except Exception as exc:  # noqa: BLE001 — record, never crash the thread
        log.exception("Blind test %s: unexpected failure", live.id)
        status, error = BlindSessionStatus.FAILED, describe_failure(exc)
    finally:
        try:
            with session_scope() as session:
                row = session.scalars(select(BlindSession).where(BlindSession.id == live.id)).one()
                row.status, row.error, row.finished_at = status, error, _now()
        finally:
            with _cond:
                _live = None
        log.info("Blind test %s ended: %s, %s pair(s) rated", live.id, status.value, live.rated)


# ── Reads ───────────────────────────────────────────────────────────────────────────────


def view() -> BlindSessionView:
    """The newest session as the rating page may see it."""
    with session_scope() as session:
        # Under the lock from here, so a session can't end between the two reads and show its
        # profiles beside a phase that says it is still going.
        with _cond:
            row = session.scalars(select(BlindSession).order_by(BlindSession.id.desc()).limit(1)).first()
            sites = lab_config(get_config(session)).sites
            out = BlindSessionView(sites=sites, idle_minutes=IDLE_LIMIT_S / 60)
            if row is None:
                return out
            out.id, out.pairs, out.status, out.error = row.id, row.pairs, row.status.value, row.error
            if _live is not None and _live.id == row.id:
                out.phase, out.step, out.slot = _live.phase, _live.step, _live.slot
                out.pair_no, out.rated = _live.pair_no, _live.rated
                return out
        ratings = session.scalars(select(PerceptionRating).where(PerceptionRating.session_id == row.id)
                                  .order_by(PerceptionRating.pair_no)).all()
        out.rated = len(ratings)
        out.pairs_rated = [
            BlindPair(pair_no=r.pair_no, first_fingerprint=r.first_fingerprint,
                      second_fingerprint=r.second_fingerprint, rating=r.rating, note=r.note)
            for r in ratings]
        return out


def running_job() -> list[BlindJob]:
    """The running session for the jobs feed; empty when there is none."""
    with _cond:
        if _live is None:
            return []
        waiting = _live.phase in ("ready", "browsing", "rating")
        return [BlindJob(id=f"blind_ab-{_live.id}", current=_live.rated, total=_live.pairs,
                         message="Waiting for you" if waiting else "Switching settings")]


def reconcile_interrupted_blind_sessions() -> int:
    """At startup: put back the settings of a session the last process left running, and close
    it. Ratings already given are kept. Returns how many were closed."""
    closed = 0
    with session_scope() as session:
        rows = session.scalars(select(BlindSession).where(
            BlindSession.status.in_([BlindSessionStatus.RUNNING, BlindSessionStatus.PENDING]))).all()
        for row in rows:
            row.error = "PathBrain restarted during the session. Your settings were put back."
            if not row.baseline:
                row.error = "PathBrain restarted before the session began. Nothing had been changed."
            else:
                try:
                    provider = get_provider()
                    _apply(provider, row.baseline)
                    _require(provider, row.baseline, "The firewall did not take your settings back")
                except Exception as exc:  # noqa: BLE001 — startup must go on
                    log.exception("Blind test %s: restore after a restart failed", row.id)
                    row.error = ("PathBrain restarted during the session and your settings were NOT put "
                                 f"back. {describe_failure(exc)}")
            row.status, row.finished_at = BlindSessionStatus.FAILED, _now()
            closed += 1
    return closed


__all__ = ["start", "check", "advance", "rate", "stop", "view", "active", "running_job", "StepStale",
           "reconcile_interrupted_blind_sessions"]
