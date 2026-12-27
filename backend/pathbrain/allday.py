"""All-day testing: the live settings against known good profiles, a pair at a time.

A source of tests (`test_queue`), asked last. While a PC is free in the hours a person allowed on it
(`testing_hours`; none set means any hour it is idle), one **set** follows another: two pairs of
the settings that are live and one rival, measured back to back on that PC as live, rival, rival,
live. So a set costs two switches, each side goes first once, and it starts and ends on the live
settings. Anything waiting ends a set after its first pair.

There is no pause between sets. The write ledger found that one setting took the line down, never
how often PathBrain wrote (`firewall_guard`), and that setting is never written.

The NAS measures nothing here, so its runs are ``RunStatus.PC_ONLY``: the lab judges them and the
NAS rankings never see them. Loads from hours that allow a PC in use are judged apart.

While it is on, the nightly race puts the profiles the PC hasn't tried first (`night_leaves`), and
hands each one over once it has been tried enough.

**Off until a person turns it on.** Rivals are known good (`known_good`), with stored settings that
this firewall can take and a switch that is known not to interrupt traffic. SQM off is never one,
and nothing runs while SQM is off. One firewall error pauses it for 12 hours. Switching, and
putting the live settings back whatever happens, are the queue's.
"""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import known_good, lab, lab_pairs, profile_names, test_queue
from .config_store import get_config, save_config
from .database import session_scope
from .domain.allday import (AlldayConfig, AlldayDetail, AlldayProfile, AlldayResult, AlldaySet, AlldayView)
from .domain.lab import HeadToHead, Matchups
from .domain.pipes import Pipes
from .domain.test_queue import Ask, Home, Tests, Want
from .logging_config import get_logger
from .models import AlldayPair, Run, RunStatus
from .settings_overrides import effective_fingerprint, effective_settings
from .settings_profile import fingerprint, is_sqm_off_profile, normalize, plan_apply, unreachable_fields
from .timezones import schedule_zone

log = get_logger("allday")

NAME = "All-day testing"
#: How many rivals PathBrain picks when nobody chose any.
RIVALS = 3
#: Profiles offered for choosing.
CHOICES = 12
#: Lab measures that aren't milliseconds.
NOT_MS = ("layout_shift", "long_task_count")
#: After finding nothing to switch to.
NOTHING_MINUTES = 10
#: The picked rivals are looked up again this often for the page; every pair looks afresh.
PICKS_S = 600.0

_picks: tuple[float, list[str]] | None = None


class CannotSet(ValueError):
    """The change can't be made; the message says why."""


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
    global _picks
    _picks = None


def _config(session: Session) -> AlldayConfig:
    return AlldayConfig.model_validate(get_config(session)["allday"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _paused(cfg: AlldayConfig, now: datetime) -> bool:
    return cfg.paused_until is not None and now < lab.as_utc(cfg.paused_until)


# ── What a person can press ─────────────────────────────────────────────────────────────


def change(session: Session, ask: AlldaySet) -> None:
    """Turn it on or off, or choose the profiles. Turning it off ends a pair under way."""
    global _picks
    new = ask.model_dump(exclude_none=True)
    for fp in ask.profiles or []:
        if is_sqm_off_profile(fp):
            raise CannotSet("SQM off is only tested at night.")
        if not _settings_of(fp):
            raise CannotSet(f"PathBrain has no stored settings for {fp}.")
    if ask.enabled:
        test_queue.hurry()
    if ask.enabled is not None:
        new.update(paused_until=None, paused_because=None)
    if new:
        save_config(session, {"allday": new})
        log.info("All-day testing changed: %s", new)
    _picks = None
    if ask.enabled is False:
        test_queue.halt(NAME, "It was turned off.")


def pause(session: Session, zone: str) -> None:
    """Nothing more today. A pair under way ends now and the settings go back."""
    local = _now().astimezone(schedule_zone({"timezone": zone}))
    until = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    _pause(session, until, None)
    test_queue.halt(NAME, "It was paused.")


def _pause(session: Session, until: datetime, because: str | None) -> None:
    save_config(session, {"allday": {"paused_until": until.astimezone(timezone.utc).isoformat(),
                                      "paused_because": because}})
    log.info("All-day testing paused until %s%s", until.isoformat(), f": {because}" if because else "")


def resume(session: Session) -> None:
    test_queue.hurry()
    save_config(session, {"allday": {"paused_until": None, "paused_because": None}})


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


# ── Its tests ───────────────────────────────────────────────────────────────────────────


def due(session: Session, now: datetime) -> Ask | None:
    cfg = _config(session)
    return None if not cfg.enabled or _paused(cfg, now) else Ask()


def tests(home: Home, device: str | None) -> Tests:
    """One set: up to two pairs against one rival, starting and ending on the live settings."""
    here = home.fingerprint
    with session_scope() as session:
        rivals = [] if home.sqm_off else _rivals(session, home.live, here)
        if not rivals:
            log.info("All-day testing: %s", "SQM is off, so nothing is switched" if home.sqm_off
                     else "no other good profile this firewall can take")
            test_queue.wait(NOTHING_MINUTES)
            return
        rival, home_first = _next_rival(session, here, rivals)
        names = profile_names.names_for(session, [here, rival])
    settings = {here: home.baseline, rival: _settings_of(rival) or []}
    # An earlier set that ended after its first pair is evened out by one that starts on the rival.
    for first, second in ((here, rival), (rival, here)) if home_first else ((rival, here),):
        tested: list[int] = []
        for fp, partner in ((first, second), (second, None)):
            got = yield Want(fingerprint=fp, settings=settings[fp], partner=partner, completes=partner is None,
                             label=f"All-day · {names[fp]}", notes=f"All-day testing, on {device}",
                             kept_as=RunStatus.PC_ONLY)
            if got.refused:
                give_up_today(got.why)
            if got.run_id is None:
                return
            tested.append(got.run_id)
        with session_scope() as session:
            lab_pairs.record(session, tested[0], tested[1], "all_day")
    log.info("All-day testing on %s: %s against %s, both measured", device, names[here], names[rival])


def give_up_today(why: str) -> None:
    """An error on the firewall during a workday is not something to keep trying."""
    with session_scope() as session:
        _pause(session, _now() + timedelta(hours=12), why)


failed = give_up_today


# ── Reads ───────────────────────────────────────────────────────────────────────────────


def _named(session: Session, fingerprints: list[str]) -> list[AlldayProfile]:
    names = profile_names.names_for(session, fingerprints)
    return [AlldayProfile(fingerprint=fp, name=names[fp]) for fp in fingerprints]


def _shown_rivals(session: Session) -> list[str]:
    """The rivals as last looked up, so an open page doesn't keep asking the firewall."""
    if _picks is not None and time.monotonic() - _picks[0] < PICKS_S:
        return _picks[1]
    try:
        live = test_queue.read_live()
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
    mine = test_queue.serving() == NAME
    if mine and test_queue.putting_back():
        return say("restoring", "Putting your settings back.")
    if test_queue.owes():
        return say("restoring", "Your settings are not back yet: the firewall didn't take them. Trying again every 2 minutes.")
    if mine:
        return say("testing", "Testing a pair now.")
    if not cfg.enabled:
        return say("off", "Off. Nothing switches.")
    if _paused(cfg, now):
        because = f" {cfg.paused_because}" if cfg.paused_because else ""
        return say("paused", f"Paused.{because}", lab.as_utc(cfg.paused_until))
    if (other := test_queue.serving()) is not None:
        return say("waiting", f"Waiting for {other[0].lower()}{other[1:]}.")
    _device, why = test_queue.waiting_for(session, now)
    if why is None and not rivals:
        why = "There is no other good profile this firewall can take."
    left = test_queue.seconds_to_wait()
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
        live = test_queue.read_live()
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


__all__ = ["CannotSet", "change", "detail", "due", "failed", "pause", "resume", "tests", "view"]
