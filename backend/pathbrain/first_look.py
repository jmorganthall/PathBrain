"""The first look: one quick PC test each, one load per site, for as many of the old profiles as a
person asks for, best of the old rankings first, in a chain.

It answers "where should testing look?" while the PC has data on only a few profiles. There is no
crown in it: the profiles are shuffled and tested one after another, and each is compared only with
the one tested right before it and the one right after. Every pass is shuffled anew, so another
press gives each profile new neighbors.

**It never picks a winner.** Its runs are ``RunStatus.FIRST_LOOK``, which the head-to-heads the
crown is decided from never read (`lab.JUDGED`). What it does is order later testing: untried
profiles that beat their neighbors go first in the nightly race (`leaders`).

A person starts each pass, in one of two ways:

- **Now**: once through the list, whenever a PC is free in its hours. It gives way to anything
  else that waits and carries on after. Only settings known not to interrupt the connection are
  switched (`known_good.quiet_fields`), unless the person says yes to the rest. Those are timed
  during the pass (`link_watch`), and one that interrupts the connection isn't switched again.
- **Tonight**: in the nightly race's hours, instead of the race, over and over until they end,
  with SQM off in the list.

The switching, the record of what is owed to the firewall, and putting the settings back are
all-day testing's (`allday`), including after an error, a stop or a restart.
"""
from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from statistics import mean, median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import allday, coordinator, desktop, device_times, duel, known_good, lab, lab_pairs, link_watch, pc_order, profile_names
from .blind_ab import _settings_of
from .config_store import get_config
from .database import session_scope
from .domain.allday import AlldayProfile
from .domain.first_look import (FirstLookAsk, FirstLookChoice, FirstLookNeighbor, FirstLookPlan, FirstLookRow,
                                FirstLookView)
from .domain.lab import PAIR_GAP_MINUTES, LabConfig, WindowReading
from .firewall_write import reshape, unshape
from .logging_config import get_logger
from .models import FirstLookPass, FirstLookTurn, LabSample, Run, RunStatus
from .providers import get_provider
from .schedule import next_daily
from .session_runtime import describe_failure
from .settings_overrides import effective_fingerprint
from .settings_profile import (SQM_OFF_FINGERPRINT, fingerprint, is_sqm_off_profile, normalize, plan_apply,
                               unreachable_fields)
from .shaper_fields import FIELD_LABELS

log = get_logger("first_look")

#: Tests older than this no longer show, and no longer order anything.
DAYS = 30
#: A profile whose test fails this often is passed over, so it can't hold up the rest.
TRIES = 3
#: Switching and settling, on top of the PC's own turn.
SWITCH_S = 15.0
#: Shuffles tried to find one that puts nobody next to an earlier neighbor.
SHUFFLES = 200
#: A night pass booked while the race's hours are on needs this much of them left.
NIGHT_LEFT = timedelta(minutes=30)
#: A chain picks up where it stopped only this soon after its last test; later, that profile is
#: tested once more so the next one has a neighbor.
PICK_UP_WITHIN = timedelta(minutes=PAIR_GAP_MINUTES - 10)


#: Settings of the profiles offered last, by fingerprint. Looking one up reads the run history.
_known: dict[str, list[dict]] = {}


class CannotLook(ValueError):
    """It can't start; the message says why."""


# ── Who ─────────────────────────────────────────────────────────────────────────────────


def _raced(session: Session) -> set[str]:
    """The profiles a PC has tested in head-to-heads."""
    return set(session.scalars(select(effective_fingerprint()).where(
        Run.status.in_(lab.JUDGED), select(LabSample.id).where(LabSample.run_id == Run.id).exists()).distinct()))


def _ranked(session: Session, field: Mapping[str, dict]) -> list[tuple[str, str]]:
    """``(profile, its place)``: the old rankings taking turns, best first, then the profiles in none."""
    lists = pc_order.old_lists(session, field, duel.ledger_ratings(session))
    out: dict[str, str] = {}
    for i in range(max(map(len, lists.values()), default=0)):
        for why, fps in lists.items():
            if i < len(fps):
                out.setdefault(fps[i], f"#{i + 1} {why}")
    return [*out.items(), *((fp, "in no old ranking") for fp in field if fp not in out)]


def _field(session: Session) -> Mapping[str, dict]:
    from .api.routes_settings import compute_profiles

    seeded = duel._seeded_field(session, compute_profiles(session, include_weather=False))
    return {p["fingerprint"]: p for p in seeded["profiles"]}


def _switches(fp: str, target: list[dict] | None, live, home: str) -> set[str] | None:
    """The settings a switch from the live ones to ``target`` writes. None: this firewall can't be
    put on it."""
    if fp == home:
        return set()
    if not target or is_sqm_off_profile(fp, target) or unreachable_fields(target, live):
        return None
    return {c["param"] for c in plan_apply(target, live)[0]} or None


def _window(session: Session) -> tuple[datetime, datetime] | None:
    """The nightly race's hours: tonight's, also while they are on. None: no race is scheduled."""
    race = get_config(session)["duel"]
    start = next_daily(race["hour"], race["minute"], race) if race["enabled"] and not race["continuous"] else None
    if start is None:
        return None
    start = start.astimezone(timezone.utc)  # stored without a zone, and read back as UTC
    lasts, now = timedelta(minutes=race["duration_minutes"]), allday._now()
    under_way = start - timedelta(days=1) + lasts
    return (now, under_way) if under_way - now > NIGHT_LEFT else (start, start + lasts)


def plan(session: Session, top: int) -> FirstLookPlan:
    live = allday._read_live()
    home = fingerprint(normalize(live))
    quiet, raced = known_good.quiet_fields(session), _raced(session)
    field = _field(session)
    ranked = [(fp, why) for fp, why in _ranked(session, field) if not is_sqm_off_profile(fp)]
    picked, never = [], 0
    for fp, why in ranked:
        if fp in raced:
            continue
        if len(picked) == top:
            break
        settings = field[fp]["settings"] if fp in field else _settings_of(fp)
        writes = _switches(fp, settings, live, home)
        if writes is None:
            never += 1
            continue
        _known[fp] = settings or []
        picked.append((fp, why, writes))
    names = profile_names.names_for(session, [fp for fp, _, _ in picked])
    choices = []
    for fp, why, writes in picked:
        can = "any_time" if writes <= quiet else "untimed"
        choices.append(FirstLookChoice(profile=AlldayProfile(fingerprint=fp, name=names[fp]), why=why, can=can,
                                       settings=sorted(FIELD_LABELS[f] for f in writes - quiet)))
    night = _window(session)
    return FirstLookPlan(
        choices=choices, already=len(raced & {fp for fp, _ in ranked}), never=never,
        turn_seconds=[_turn_s(session, None, loads) for loads in (1, 2)],
        night_from=night[0] if night else None, night_to=night[1] if night else None)


def _turn_s(session: Session, device: str | None, loads: int) -> float:
    cfg = lab.lab_config(get_config(session)).model_copy(update={"loads_per_site": loads})
    up = desktop.next_up(cfg.device)
    device = device or cfg.device or (up.device if up is not None else None)
    return device_times.times(session, device, forced=False).round_s(device_times.pages(cfg)) + SWITCH_S


def shuffled(profiles: list[str], met: set[frozenset[str]], after: str | None = None) -> list[str]:
    """A new order with as few neighbors as possible that met before. ``after`` was tested last."""
    def again(order: list[str]) -> int:
        chain = order if after is None else [after, *order]
        return sum(a == b or frozenset((a, b)) in met for a, b in pairwise(chain))

    return min((random.sample(profiles, len(profiles)) for _ in range(SHUFFLES)), key=again)


# ── Starting and stopping ───────────────────────────────────────────────────────────────


def _open(session: Session) -> FirstLookPass | None:
    return session.scalars(select(FirstLookPass).where(FirstLookPass.finished_at.is_(None))
                           .order_by(FirstLookPass.id.desc()).limit(1)).first()


def start(session: Session, ask: FirstLookAsk) -> None:
    if _open(session) is not None:
        raise CannotLook("A first look is already under way.")
    night = _window(session) if ask.tonight else None
    if ask.tonight and night is None:
        raise CannotLook("No nightly race is scheduled, so there are no hours to run it in.")
    may = {"any_time", "untimed"} if ask.untimed or ask.tonight else {"any_time"}
    chosen = [c.profile.fingerprint for c in plan(session, ask.top).choices if c.can in may]
    if ask.tonight:
        chosen.append(SQM_OFF_FINGERPRINT)
    if len(chosen) < 2:
        raise CannotLook("Fewer than two of these profiles can be tested, so there is nothing to compare.")
    look = FirstLookPass(untimed=ask.untimed or ask.tonight, loads=ask.loads, starts_at=night[0] if night else None,
                         ends_at=night[1] if night else None)
    session.add(look)
    session.flush()
    _add_round(session, look, chosen)
    session.commit()
    if not ask.tonight:
        allday._not_before = 0.0
    log.info("First look %s: %d profiles, %s", look.id, len(chosen), "tonight" if ask.tonight else "now")


def stop(session: Session) -> None:
    """No more tests. The one under way ends now and the settings go back."""
    look = _open(session)
    if look is not None:
        _finish(session, look, "You stopped it.")
        session.commit()
    allday.halt("The first look was stopped.", look=True)


def _finish(session: Session, look: FirstLookPass, note: str | None = None) -> None:
    look.finished_at, look.note = allday._now(), note
    log.info("First look %s ended%s", look.id, f": {note}" if note else "")


def has_tonight() -> bool:
    """Does a first look have tonight's race hours? Asked when the race is due."""
    with session_scope() as session:
        look, now = _open(session), allday._now()
        return (look is not None and look.starts_at is not None and look.ends_at is not None
                and lab.as_utc(look.starts_at) <= now + timedelta(minutes=5) and now < lab.as_utc(look.ends_at))


# ── The chain ───────────────────────────────────────────────────────────────────────────


def _turns(session: Session, look: FirstLookPass) -> list[FirstLookTurn]:
    return list(session.scalars(select(FirstLookTurn).where(FirstLookTurn.pass_id == look.id)
                                .order_by(FirstLookTurn.place, FirstLookTurn.id)))


def _add_round(session: Session, look: FirstLookPass, profiles: list[str], after: str | None = None) -> None:
    met = {frozenset((x.fingerprint, y.fingerprint)) for x, y in _neighbors(session)}
    first = session.scalar(select(func.count(FirstLookTurn.id)).where(FirstLookTurn.pass_id == look.id)) or 0
    for i, fp in enumerate(shuffled(profiles, met, after)):
        session.add(FirstLookTurn(pass_id=look.id, place=first + i, fingerprint=fp))
    session.flush()


def _next(look_id: int, *, picking_up: bool) -> tuple[int, str] | None:
    """The next test, as ``(turn, profile)``. None: this pass is over, and closed. ``picking_up``:
    the chain was broken off, so its last profile may need another test first."""
    with session_scope() as session:
        look = session.get_one(FirstLookPass, look_id)
        if look.finished_at is not None:
            return None
        now, turns = allday._now(), _turns(session, look)
        if look.ends_at is not None and now >= lab.as_utc(look.ends_at):
            _finish(session, look)
            return None
        due = [t for t in turns if t.run_id is None and t.skipped is None]
        tested = [t for t in turns if t.run_id is not None]
        if not due and look.ends_at is not None and tested:
            _add_round(session, look, sorted({t.fingerprint for t in tested}), tested[-1].fingerprint)
            due = [t for t in _turns(session, look) if t.run_id is None and t.skipped is None]
        if not due:
            _finish(session, look)
            return None
        if picking_up and tested and due[0].place > tested[-1].place:
            ended = session.get_one(Run, tested[-1].run_id).started_at
            if now - lab.as_utc(ended) > PICK_UP_WITHIN:
                again = FirstLookTurn(pass_id=look_id, place=tested[-1].place, fingerprint=tested[-1].fingerprint)
                session.add(again)
                session.flush()
                return again.id, again.fingerprint
        return due[0].id, due[0].fingerprint


def step(*, hold: bool = False) -> bool:
    """Scheduler tick: carry on with a first look, if a PC is free for it. True when it did."""
    if hold or not allday._may_start():
        return False
    now = allday._now()
    with session_scope() as session:
        look = _open(session)
        if look is None:
            return False
        if look.ends_at is not None and now >= lab.as_utc(look.ends_at):
            _finish(session, look)
            return False
        if look.starts_at is not None and now < lab.as_utc(look.starts_at):
            return False
        device, _why = allday._waiting_for(session, now, look.device)
        if device is None:
            return False
        look.device = device
        look_id = look.id
        cfg = lab.lab_config(get_config(session)).model_copy(update={"device": device, "loads_per_site": look.loads})
    allday._launch(_drive, look_id, device, cfg, look=True)
    return True


def _drive(look_id: int, device: str, cfg: LabConfig) -> None:
    watching = link_watch.status()["running"]
    try:
        with coordinator.try_hold(allday.OWNER) as lease:
            if not watching:
                link_watch.start()  # pings only: what each switch does to the connection
            _chain(look_id, device, cfg, lease)
    except coordinator.CoordinatorBusy:
        pass  # something else got there first
    except coordinator.LeaseRevoked as exc:
        log.error("The first look lost the pipeline; the settings go back when it is free: %s", exc)
    except Exception as exc:  # noqa: BLE001 — recorded, never crash the thread
        log.exception("First look %s: an error on the firewall", look_id)
        if _at_night(look_id):  # like the race, a night doesn't end on one bad switch
            allday._wait(allday.RETRY_MINUTES)
        else:
            _close(look_id, describe_failure(exc))
            allday._give_up_today(describe_failure(exc))
    finally:
        if not watching and not link_watch.config()["enabled"]:
            link_watch.stop()
        allday._landed()


def _close(look_id: int, note: str | None = None) -> None:
    with session_scope() as session:
        look = session.get_one(FirstLookPass, look_id)
        if look.finished_at is None:
            _finish(session, look, note)


def _at_night(look_id: int) -> bool:
    with session_scope() as session:
        return session.get_one(FirstLookPass, look_id).ends_at is not None


def _mark(turn_id: int, **fields) -> None:
    with session_scope() as session:
        turn = session.get_one(FirstLookTurn, turn_id)
        for name, value in fields.items():
            setattr(turn, name, value)


def _failed_once_more(turn_id: int, why: str) -> None:
    with session_scope() as session:
        turn = session.get_one(FirstLookTurn, turn_id)
        turn.tries += 1
        if turn.tries >= TRIES:
            turn.skipped = why


def _may_go_on(device: str) -> bool:
    with session_scope() as session:
        return allday._stop is None and allday._waiting_for(session, allday._now(), device)[0] == device


def _chain(look_id: int, device: str, cfg: LabConfig, lease: coordinator.Lease) -> None:
    """One profile after another until the list is done or something else waits, then the live
    settings back."""
    provider = get_provider()
    live = allday._at_home = provider.discover()
    baseline = normalize(live)
    home = on = fingerprint(baseline)
    if is_sqm_off_profile(home, baseline):
        _close(look_id, "SQM is off on your firewall, so there was nothing to go back to.")
        return
    owed: int | None = None  # the open record of what the firewall is owed
    failed: Exception | None = None
    note: str | None = None
    turn_id, tested = None, 0
    before = _last_test(look_id)
    try:
        while (tested == 0 or _may_go_on(device)) and (due := _next(look_id, picking_up=tested == 0)) is not None:
            turn_id, fp = due
            allday._check(lease)
            if fingerprint(normalize(provider.discover())) != on:
                raise allday._ChangedByHand("The firewall settings were changed.")
            if fp != on:
                target, wont = _settings_to_reach(fp, live, home, baseline)
                if wont:
                    _mark(turn_id, skipped=wont)
                    continue
                owed = allday._open_pair(device, home, fp, baseline, look=True)
                try:
                    _put_on(provider, owed, fp, target, baseline, was_off=on == SQM_OFF_FINGERPRINT)
                except allday._NotTaken as exc:
                    log.warning("First look %s: %s", look_id, exc)
                    _mark(turn_id, skipped="The firewall read back as another profile.")
                    on = fingerprint(normalize(provider.discover()))
                    continue
                on = fp
                allday._settle(lease)
            run_id = allday._measure(
                provider, fp, device, cfg, lease, label=f"First look · {_name(fp)}",
                notes=f"First look {look_id}, on {device}", kept_as=RunStatus.FIRST_LOOK)
            _mark(turn_id, run_id=run_id)
            if before is not None:
                with session_scope() as session:
                    lab_pairs.record(session, before, run_id, "first_look")
            before = run_id
            tested += 1
    except coordinator.LeaseRevoked:
        raise  # `allday.keep_promises` puts the settings right once the pipeline is free
    except (allday._Halted, allday._ChangedByHand) as exc:
        note = str(exc)
        if allday._stop is None:
            allday._wait(allday.RETRY_MINUTES)
            if turn_id is not None:
                _failed_once_more(turn_id, note)
    except Exception as exc:  # noqa: BLE001 — told after the settings are back
        failed, note = exc, describe_failure(exc)
        if turn_id is not None:
            _failed_once_more(turn_id, note)
    lease.check()
    if owed is not None:
        allday._restoring = True
        allday._put_back(provider, owed, note)
    if failed is not None:
        raise failed
    log.info("First look %s: %d tested, then your settings back. %s", look_id, tested, note or "")


def _last_test(look_id: int) -> int | None:
    """The pass's latest test, which the next one is compared with. None: it has none yet."""
    with session_scope() as session:
        return session.scalar(select(func.max(FirstLookTurn.run_id)).where(FirstLookTurn.pass_id == look_id))


def _name(fp: str) -> str:
    with session_scope() as session:
        return profile_names.names_for(session, [fp])[fp]


def _settings_to_reach(fp: str, live, home: str, baseline: list[dict]) -> tuple[list[dict], str | None]:
    """``(its settings, why it is passed over)``. SQM off has none of its own."""
    if fp == SQM_OFF_FINGERPRINT:
        return baseline, None
    if fp == home:
        return baseline, None
    target = _known[fp] if fp in _known else _settings_of(fp)
    writes = _switches(fp, target, live, home)
    if writes is None or target is None:
        return [], "This firewall can't be put on it any more."
    with session_scope() as session:
        loud = writes & known_good.loud_fields(session)
    if loud:
        return [], f"Switching its {', '.join(sorted(FIELD_LABELS[f] for f in loud))} interrupted the connection."
    return target, None


def _put_on(provider, owed: int, fp: str, target: list[dict], baseline: list[dict], *, was_off: bool) -> None:
    if fp == SQM_OFF_FINGERPRINT:
        unshape(provider)
        if fingerprint(normalize(provider.discover())) != SQM_OFF_FINGERPRINT:
            raise allday._NotTaken("The firewall did not turn SQM off.")
        allday._edit(owed, unsure=False)
        return
    if was_off:
        reshape(provider, baseline)
        if fingerprint(normalize(provider.discover())) == SQM_OFF_FINGERPRINT:
            raise RuntimeError("The firewall did not turn SQM back on.")
    allday._switch(provider, owed, target, fp)


# ── What it found ───────────────────────────────────────────────────────────────────────


def _readings(session: Session) -> list[WindowReading]:
    return lab.window_readings(session, None, days=DAYS, statuses=(RunStatus.FIRST_LOOK,))


def _neighbors(session: Session) -> list[tuple[WindowReading, WindowReading]]:
    """Every two tests that ran one right after the other, from the record: each profile with the one
    before it and the one after it."""
    return lab_pairs.stored(session, days=DAYS, why=("first_look",))


def _gap(mine: WindowReading, other: WindowReading, metric: str) -> tuple[float, float] | None:
    """``(ms, percent)`` this test was faster by, at the typical shared site."""
    both = [(mine.sites[s][metric], other.sites[s][metric]) for s in mine.sites
            if s in other.sites and metric in mine.sites[s] and metric in other.sites[s]]
    return (median(b - a for a, b in both), median(lab._gap_pct(a, b) for a, b in both)) if both else None


def _loads(reading: WindowReading) -> int:
    return sum(len(set().union(*by_metric.values())) for by_metric in reading.passes.values())


def _rows(session: Session) -> list[FirstLookRow]:
    readings = _readings(session)
    names = profile_names.names_for(session, [r.fingerprint for r in readings])
    named = {fp: AlldayProfile(fingerprint=fp, name=name) for fp, name in names.items()}
    tests: dict[str, list[WindowReading]] = defaultdict(list)
    for r in readings:
        tests[r.fingerprint].append(r)
    met: dict[str, list[FirstLookNeighbor]] = defaultdict(list)
    ahead: dict[str, list[float]] = defaultdict(list)
    for x, y in _neighbors(session):
        for mine, other in ((x, y), (y, x)):
            gaps = {m: _gap(mine, other, m) for m in lab.PAINTS}
            met[mine.fingerprint].append(FirstLookNeighbor(
                profile=named[other.fingerprint],
                first_paint_ms=gaps["first_paint"][0] if gaps["first_paint"] else None,
                largest_paint_ms=gaps["largest_paint"][0] if gaps["largest_paint"] else None))
            found = [g[1] for g in gaps.values() if g]
            if found:
                ahead[mine.fingerprint].append(mean(found))

    def typical(fp: str, metric: str) -> float | None:
        seen = [median(v) for r in tests[fp] if (v := [site[metric] for site in r.sites.values() if metric in site])]
        return median(seen) if seen else None

    rows = [FirstLookRow(
        profile=named[fp], tests=len(rs), loads=sum(_loads(r) for r in rs), first_paint_ms=typical(fp, "first_paint"),
        largest_paint_ms=typical(fp, "largest_paint"), neighbors=met[fp],
        ahead_pct=round(mean(ahead[fp]), 1) if fp in ahead else None) for fp, rs in tests.items()]
    return sorted(rows, key=lambda r: (r.ahead_pct is None, -(r.ahead_pct or 0.0)))


def leaders(session: Session) -> list[str]:
    """The profiles that beat their neighbors, furthest ahead first: who the race tries first."""
    return [r.profile.fingerprint for r in _rows(session) if r.ahead_pct is not None and r.ahead_pct > 0]


def view(session: Session) -> FirstLookView:
    look = session.scalars(select(FirstLookPass).order_by(FirstLookPass.id.desc()).limit(1)).first()
    rows = _rows(session)
    if look is None:
        return FirstLookView(state="none", says="", done=0, total=0, rows=rows, skipped=[])
    turns, now = _turns(session, look), allday._now()
    done, over = sum(t.run_id is not None for t in turns), [t for t in turns if t.skipped is not None]
    names = profile_names.names_for(session, [t.fingerprint for t in over])
    left = sum(t.run_id is None and t.skipped is None for t in turns)

    def say(state, says: str, seconds: float | None = None) -> FirstLookView:
        return FirstLookView(state=state, says=says, done=done, total=len(turns) - len(over), rows=rows,
                             skipped=[f"{names[t.fingerprint]}: {t.skipped}" for t in over], seconds_left=seconds)

    if allday._looking and (allday._restoring or allday._stop is not None):
        return say("restoring", "Putting your settings back.")
    if allday._owes and not allday._running:
        return say("restoring", "Your settings are not back yet: the firewall didn't take them. Trying again every 2 minutes.")
    if look.finished_at is not None:
        return say("stopped", look.note) if look.note else say("done", "Done.")
    if look.starts_at is not None and now < lab.as_utc(look.starts_at):
        return say("booked", "Booked for tonight, instead of the race.")
    seconds = left * _turn_s(session, look.device, look.loads) if look.ends_at is None else None
    if allday._looking:
        return say("testing", "Testing now.", seconds)
    _device, why = allday._waiting_for(session, now, look.device)
    return say("waiting", why or "The next test starts within a few minutes.", seconds)


__all__ = ["CannotLook", "has_tonight", "leaders", "plan", "start", "step", "stop", "view"]
