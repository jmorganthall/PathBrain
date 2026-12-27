"""An experiment Josh asked for: do pages that load beside one another compete for the connection?

On each of a few profiles, SQM off among them, one PC loads the test sites one at a time and then with
their starts ``STAGGER_MS`` apart, or the other way round, with no firewall change between the two. The
profiles take turns, and each round starts with another one and swaps which way goes first.

**It judges a way of loading pages, never a profile.** Its runs are ``RunStatus.STAGGER_TRIAL``, which
is not in `lab.FINISHED`: the loads are stored and can be read back (``GET /api/lab/raw-loads``), and
count toward no profile, head-to-head or winner.

A person starts it. It is a source of tests (`test_queue`), which switches the firewall and puts the
settings back. The experiment is one small record of its own, so a restart carries on with it.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import median
from typing import get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import desktop, first_look, lab, matchmaking, profile_names, test_queue
from .config_store import get_config
from .database import session_scope
from .domain.stagger_trial import Measure, StaggerLoads, StaggerPair, StaggerProfile, StaggerSite, StaggerTrial, StaggerTrialView
from .domain.test_queue import Ask, Home, Tests, Want
from .logging_config import get_logger
from .models import AppConfig, LabSample, RunStatus
from .settings_profile import SQM_OFF_FINGERPRINT

log = get_logger("stagger_trial")

NAME = "The staggered loading test"
KEY = "stagger_trial"
#: How long after one page the next one starts. "Maybe 2 seconds each" (Josh, 2026-12-27).
STAGGER_MS = 2000
#: How often every profile is measured both ways.
ROUNDS = 12


class CannotStart(ValueError):
    """It can't be started; the message says why."""


def _load(session: Session) -> StaggerTrial | None:
    row = session.scalar(select(AppConfig).where(AppConfig.key == KEY))
    return None if row is None else StaggerTrial.model_validate(row.value)


def _save(session: Session, trial: StaggerTrial) -> None:
    row = session.scalar(select(AppConfig).where(AppConfig.key == KEY))
    if row is None:
        session.add(AppConfig(key=KEY, value=trial.model_dump(mode="json")))
    else:
        row.value = trial.model_dump(mode="json")
    session.commit()


def _open(session: Session) -> StaggerTrial | None:
    trial = _load(session)
    return trial if trial is not None and trial.finished_at is None else None


def _able() -> list[str]:
    """The connected PCs whose extension can load pages side by side (0.9.0 and later)."""
    return sorted({c.device for c, _state, _round, _skew in desktop.connected() if c.can_wait and not c.trial and c.device})


def _refusal(session: Session) -> str | None:
    if not lab.lab_config(get_config(session)).enabled:
        return "Testing on PCs is off."
    return None if _able() else "No connected PC has version 0.9.0 of the extension yet."


def start(session: Session, device: str) -> None:
    """Begin a new experiment. The one before keeps its page loads, but not its list of pairs."""
    if _open(session) is not None:
        raise CannotStart("It is already running.")
    if (refusal := _refusal(session)) is not None:
        raise CannotStart(refusal)
    if device not in _able():
        raise CannotStart(f"{device} is not connected, or its extension is older than 0.9.0.")
    _save(session, StaggerTrial(device=device, started_at=datetime.now(timezone.utc), rounds=ROUNDS))
    test_queue.hurry()
    log.info("Staggered loading test started on %s: %d rounds, %d ms apart", device, ROUNDS, STAGGER_MS)


def stop(session: Session) -> None:
    trial = _open(session)
    if trial is not None:
        _finish(session, trial, "You stopped it.")
        test_queue.halt(NAME, "The staggered loading test was stopped.")


def _finish(session: Session, trial: StaggerTrial, note: str = "") -> None:
    trial.finished_at, trial.note = datetime.now(timezone.utc), note
    _save(session, trial)
    log.info("Staggered loading test ended after %d pairs. %s", len(trial.pairs), note)


def _profiles(session: Session, home: Home) -> list[str]:
    """SQM off, the settings in use, and the middle and the last of what the PC compared: profiles
    that already differ, so a changed order can show."""
    placed = [p.fingerprint for p in matchmaking.standings(session)]
    reach = [fp for fp in placed if fp not in (SQM_OFF_FINGERPRINT, home.fingerprint)
             and first_look._settings_to_reach(fp, home)[1] is None]
    others = [reach[len(reach) // 2], reach[-1]] if reach else []
    return list(dict.fromkeys([SQM_OFF_FINGERPRINT, home.fingerprint, *others]))


def due(session: Session, now: datetime) -> Ask | None:
    trial = _open(session)
    return Ask(device=trial.device) if trial is not None and trial.device in _able() else None


def failed(why: str) -> None:
    with session_scope() as session:
        trial = _open(session)
        if trial is not None:
            trial.note = why
            _save(session, trial)
    test_queue.wait(test_queue.RETRY_MINUTES)


def tests(home: Home, device: str | None) -> Tests:
    """Pair after pair until every round is done. A pair cut short is measured again whole."""
    with session_scope() as session:
        trial = _open(session)
        if trial is None:
            return
        if home.sqm_off:
            _finish(session, trial, "SQM is off on your firewall, so there was nothing to go back to.")
            return
        if not trial.profiles:
            trial.profiles = _profiles(session, home)
            _save(session, trial)
        each = trial.profiles
    while True:
        with session_scope() as session:
            trial = _open(session)
            if trial is None:
                return
            if len(trial.pairs) >= trial.rounds * len(each):
                _finish(session, trial)
                return
            round_no, place = divmod(len(trial.pairs), len(each))
        fp, staggered_first = each[(place + round_no) % len(each)], round_no % 2 == 1
        settings, wont = first_look._settings_to_reach(fp, home)
        runs: dict[bool, int] = {}
        for staggered in (staggered_first, not staggered_first):
            if wont is None:
                got = yield Want(
                    fingerprint=fp, settings=settings, label=f"Staggered loading test · {first_look._name(fp)}",
                    notes=f"{'Starts %d ms apart' % STAGGER_MS if staggered else 'One page at a time'}, on {device}",
                    kept_as=RunStatus.STAGGER_TRIAL, stagger_ms=STAGGER_MS if staggered else None, completes=bool(runs))
                wont = got.why if got.run_id is None else None
                if got.run_id is not None:
                    runs[staggered] = got.run_id
            if wont is not None:
                failed(wont)
                return
        with session_scope() as session:
            trial = _open(session)
            if trial is None:
                return
            trial.pairs.append(StaggerPair(fingerprint=fp, staggered_first=staggered_first,
                                           one_at_a_time=runs[False], staggered=runs[True]))
            trial.note = ""
            _save(session, trial)


# ── What it found ───────────────────────────────────────────────────────────────────────

_MEASURES: tuple[Measure, ...] = get_args(Measure)
#: ``(profile, site, measure)``, then the two middles of each pair: one at a time, staggered.
_Found = dict[tuple[str, str, Measure], list[tuple[float, float]]]


def _middles(session: Session, trial: StaggerTrial) -> tuple[_Found, list[StaggerLoads]]:
    """Each test's middle load per site. A load the extension flagged is left out, and counted."""
    way = {p.one_at_a_time: False for p in trial.pairs} | {p.staggered: True for p in trial.pairs}
    values: dict[tuple[int, str, Measure], list[float]] = defaultdict(list)
    seen, usable = Counter[bool](), Counter[bool]()
    for sample in session.scalars(select(LabSample).where(LabSample.run_id.in_(way))):
        rec = sample.record
        seen[way[sample.run_id]] += 1
        if rec.hidden_before_paint or rec.flags:
            continue
        usable[way[sample.run_id]] += 1
        for m in _MEASURES:
            v = lab._FROM_RECORD[m](rec)
            if v is not None:
                values[sample.run_id, rec.host, m].append(float(v))
    found: _Found = defaultdict(list)
    for pair in trial.pairs:
        for run, site, m in [k for k in values if k[0] == pair.one_at_a_time]:
            if (pair.staggered, site, m) in values:
                found[pair.fingerprint, site, m].append(
                    (median(values[run, site, m]), median(values[pair.staggered, site, m])))
    return found, [StaggerLoads(staggered=w, loads=seen[w], usable=usable[w]) for w in (False, True)]


def _scatter(groups: list[list[float]]) -> float:
    """How far a test usually is from the middle one of its own profile."""
    return median(abs(v - median(g)) for g in groups for v in g)


def _sites(found: _Found) -> list[StaggerSite]:
    out = []
    for m in _MEASURES:
        for site in sorted({s for _fp, s, of in found if of == m}):
            groups = [pairs for (_fp, s, of), pairs in found.items() if (s, of) == (site, m)]
            both = [pair for g in groups for pair in g]
            out.append(StaggerSite(
                site=site, measure=m, pairs=len(both), one_at_a_time=median(a for a, _b in both),
                slower_staggered=median(b - a for a, b in both),
                scatter_one_at_a_time=_scatter([[a for a, _b in g] for g in groups]),
                scatter_staggered=_scatter([[b for _a, b in g] for g in groups])))
    return out


def _against_off(found: _Found, trial: StaggerTrial) -> list[StaggerProfile]:
    out = []
    for m in _MEASURES:
        for fp in trial.profiles:
            shared = [(found[fp, s, of], found[SQM_OFF_FINGERPRINT, s, of]) for f, s, of in list(found)
                      if (f, of) == (fp, m) and (SQM_OFF_FINGERPRINT, s, of) in found]
            if fp == SQM_OFF_FINGERPRINT or not shared:
                continue
            one, staggered = (median(median(p[i] for p in mine) - median(p[i] for p in off) for mine, off in shared)
                              for i in (0, 1))
            out.append(StaggerProfile(fingerprint=fp, measure=m, one_at_a_time=one, staggered=staggered))
    return out


def view(session: Session) -> StaggerTrialView:
    trial, cannot = _load(session), _refusal(session)
    if trial is None:
        return StaggerTrialView(state="none", cannot=cannot, devices=_able())
    if trial.finished_at is not None:
        state, says = "done", trial.note
    elif test_queue.serving() == NAME:
        state, says = "testing", "Testing now."
    else:
        _device, why = test_queue.waiting_for(session, datetime.now(timezone.utc), trial.device)
        state, says = "waiting", trial.note or cannot or why or "The next test starts within a few minutes."
    found, loads = _middles(session, trial)
    return StaggerTrialView(state=state, says=says, cannot=cannot, devices=_able(), trial=trial, pairs_planned=trial.rounds * len(trial.profiles),
                            names=profile_names.names_for(session, trial.profiles) if trial.profiles else {},
                            sites=_sites(found), profiles=_against_off(found, trial), loads=loads)


__all__ = ["NAME", "CannotStart", "due", "failed", "start", "stop", "tests", "view"]
