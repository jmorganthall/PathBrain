"""The first look (`first_look`): a shuffled chain of one test each, with no crown in it, and the
live settings back on the firewall whatever happens on the way."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import pairwise

import pytest

from pathbrain import coordinator, desktop, first_look, job_queue, known_good, lab, lab_pairs, link_watch, matchmaking, scheduler, test_queue, update_gate
from pathbrain import session_runtime as rt
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabRecord
from pathbrain.models import AlldayPair, FirewallWrite, FirstLookPass, FirstLookTurn, LabPair, LabSample, Run, RunStatus
from pathbrain.providers import mock as mock_mod
from pathbrain.settings_profile import SQM_OFF_FINGERPRINT, fingerprint, normalize

from tests.test_allday import BASE, _quantum, _until, rig  # noqa: F401 — the fixture

QUANTA = (3000, 4000, 5000)


@pytest.fixture()
def looks(rig, monkeypatch):  # noqa: F811
    """Three more stored profiles that differ in quantum, ranked best first by the old scores."""
    rig.pings = []
    monkeypatch.setattr(link_watch, "start", lambda: rig.pings.append("start"))
    monkeypatch.setattr(link_watch, "stop", lambda: rig.pings.append("stop"))
    monkeypatch.setattr(first_look, "PICK_UP_WITHIN", timedelta(hours=1))
    monkeypatch.setattr(rt, "FIREWALL_BACKOFF_S", (0.0, 0.0))
    base = normalize(rig.discover())
    rig.baseline, rig.fps = base, []
    with session_scope() as s:
        s.query(LabPair).delete()  # a run another file deleted leaves its number to be used again
        s.query(FirstLookTurn).delete()
        s.query(FirstLookPass).delete()
        s.query(Run).filter(Run.status.in_((RunStatus.FIRST_LOOK, RunStatus.PC_ONLY))).update({"status": RunStatus.FAILED})
        save_config(s, {"allday": {"enabled": False}})
        for q in QUANTA:
            settings = [{**p, "quantum": q} if i == 0 else p for i, p in enumerate(base)]
            rig.fps.append(fingerprint(settings))
            s.add(Run(label="seed", status=RunStatus.COMPLETE, settings=settings, settings_fingerprint=rig.fps[-1]))
    monkeypatch.setattr(first_look, "_field", lambda session: {})
    monkeypatch.setattr(first_look, "_ranked", lambda session, field: [
        (fp, f"#{i} on old LCP") for i, fp in enumerate([rig.home, *rig.fps], 1)])
    rig.speed = dict(zip([rig.home, *rig.fps, SQM_OFF_FINGERPRINT], (500, 520, 480, 540, 600)))

    def turn(run_id, cfg, *, stopped, beat, **_kw):
        with session_scope() as s:
            fp = s.get(Run, run_id).settings_fingerprint
        off = any(not p["enabled"] for p in mock_mod.MockProvider.pipe_states(rig))
        rig.legs.append((fp, "off" if off else _quantum()))
        got = rig.on_leg(len(rig.legs))
        if got == "wait":
            _until(stopped)
            return "stopped"
        if got == "measured":
            with session_scope() as s:
                s.add(LabSample(run_id=run_id, device="PC", seq=0, record=LabRecord(
                    v=2, host="wikipedia.org", recorded_at=datetime.now(timezone.utc).isoformat(),
                    fcp_ms=rig.speed[fp], lcp_ms=900)))
        return got

    monkeypatch.setattr(desktop, "give_turn", turn)
    yield rig
    test_queue.halt(first_look.NAME, "test over")
    _until(lambda: not test_queue.active())
    for p in mock_mod.MockProvider.pipe_states(rig):
        if not p["enabled"]:
            mock_mod.MockProvider.set_pipe_enabled(rig, p["uuid"], True)
    with session_scope() as s:
        s.query(FirstLookTurn).delete()
        s.query(FirstLookPass).delete()
        s.query(Run).filter(Run.status == RunStatus.FIRST_LOOK).update({"status": RunStatus.FAILED})
        s.query(FirewallWrite).delete()
        save_config(s, {"duel": {"enabled": False}})


def _start(client, **ask) -> dict:
    got = client.post("/api/first-look", json=ask)
    assert got.status_code == 200, got.text
    return got.json()


def _go() -> bool:
    """One scheduler tick, followed to its end."""
    test_queue._not_before = 0.0
    if not test_queue.step():
        return False
    _until(lambda: not test_queue.active())
    return True


def _is_home(rig) -> bool:  # noqa: F811
    rig.dark(0)
    return normalize(rig.discover()) == rig.baseline


def _look() -> FirstLookPass:
    with session_scope() as s:
        row = s.query(FirstLookPass).order_by(FirstLookPass.id.desc()).first()
        s.expunge(row)
        return row


def _owed() -> int:
    with session_scope() as s:
        return s.query(AlldayPair).filter(AlldayPair.finished_at.is_(None)).count()


def _tonight(client, minutes=60):
    """Booked, and the race's hours are on."""
    with session_scope() as s:
        save_config(s, {"duel": {"enabled": True, "continuous": False, "hour": 23, "minute": 0,
                                 "duration_minutes": 360, "timezone": "America/Chicago"}})
    _start(client, tonight=True)
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        look = s.query(FirstLookPass).one()
        look.starts_at, look.ends_at = now - timedelta(minutes=1), now + timedelta(minutes=minutes)


# ── The chain ───────────────────────────────────────────────────────────────────────────


def test_each_profile_is_tested_once_against_the_next_and_the_settings_go_back(client, looks):
    assert _start(client)["state"] == "waiting"
    assert _go()
    order = [fp for fp, _q in looks.legs]
    assert sorted(order) == sorted([looks.home, *looks.fps])
    assert [q for _fp, q in looks.legs] == [dict(zip([looks.home, *looks.fps], (BASE, *QUANTA)))[fp] for fp in order]
    # One switch between neighbors and one home, none for the live profile's own first place.
    assert looks.reconfigures == 4 - (order[0] == looks.home) + (order[-1] != looks.home)
    assert _is_home(looks) and _owed() == 0 and coordinator.owner() is None
    got = client.get("/api/first-look").json()
    assert (got["state"], got["done"], got["total"], got["skipped"]) == ("done", 4, 4, [])
    met = {(r["profile"]["fingerprint"], n["profile"]["fingerprint"]) for r in got["rows"] for n in r["neighbors"]}
    assert met == {p for a, b in pairwise(order) for p in ((a, b), (b, a))}
    row = next(r for r in got["rows"] if r["profile"]["fingerprint"] == order[1])
    assert (row["tests"], row["loads"]) == (1, 1)
    assert [n["first_paint_ms"] for n in row["neighbors"]] == [
        looks.speed[order[0]] - looks.speed[order[1]], looks.speed[order[2]] - looks.speed[order[1]]]
    assert looks.pings == ["start", "stop"]
    assert not _go()  # once


def test_a_test_is_one_load_per_site_unless_two_are_asked_for(client, looks, monkeypatch):
    asked, measured = [], desktop.give_turn
    monkeypatch.setattr(desktop, "give_turn", lambda run_id, cfg, **kw: asked.append(cfg.loads_per_site) or measured(run_id, cfg, **kw))
    _start(client)
    assert _go()
    _start(client, loads=2)
    assert _go()
    assert asked == [1] * 4 + [2] * 4 and _is_home(looks)
    assert client.post("/api/first-look", json={"loads": 3}).status_code == 422


def test_every_old_profile_can_be_asked_for_and_the_time_follows_the_loads(client, looks, monkeypatch):
    monkeypatch.setattr(first_look, "_ranked", lambda session, field: [
        (fp, "x") for fp in ["gone", looks.home, *looks.fps]])
    plan = client.get("/api/first-look/plan?top=1000").json()
    assert len(plan["choices"]) == 4 and plan["never"] == 1  # one this firewall can't take isn't in the count
    once, twice = plan["turn_seconds"]
    with session_scope() as s:
        sites = len(lab.lab_config(first_look.get_config(s)).sites)
        page = first_look.device_times.times(s, "PC", forced=False).page_s
    assert twice - once == pytest.approx(sites * page)


def test_another_press_gives_new_neighbors():
    ten = [str(i) for i in range(10)]
    first = first_look.shuffled(ten, set())
    met = {frozenset(p) for p in pairwise(first)}
    again = [frozenset(p) for p in pairwise(first_look.shuffled(ten, met, first[-1]))]
    assert len(met & set(again)) <= 1


def test_it_can_never_pass_for_a_head_to_head(client, looks):
    """However one-sided and however often: the head-to-heads have no such run in them."""
    with session_scope() as s:
        now, before = datetime.now(timezone.utc), None
        for i in range(40):
            at = now - timedelta(minutes=5 * (40 - i))
            fp = looks.fps[i % 2]
            run = Run(label="x", status=RunStatus.FIRST_LOOK, settings_fingerprint=fp, started_at=at,
                      finished_at=at + timedelta(minutes=2))
            s.add(run)
            s.flush()
            s.add(LabSample(run_id=run.id, device="PC", seq=0, received_at=at, record=LabRecord(
                v=2, host="wikipedia.org", recorded_at=(at + timedelta(minutes=1)).isoformat(),
                fcp_ms=300 if i % 2 else 900, lcp_ms=300 if i % 2 else 900)))
            s.flush()
            assert before is None or lab_pairs.record(s, before, run.id, "first_look")
            before = run.id
        assert not lab.crown_matchups(s).matchups
        assert not any(p.duels for p in matchmaking.standings(s)), "so any profile that played one goes before it"
        assert first_look.leaders(s) == [looks.fps[1]]  # it does say where to look
        # Its loads still count for the profile.
        assert {r.fingerprint for r in lab.summary(s).rows} >= {looks.fps[0], looks.fps[1]}


# ── The settings always go back ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("night", [False, True])
def test_stopping_mid_chain_puts_the_settings_back(client, looks, night):
    looks.on_leg = lambda n: "wait" if n == 3 else "measured"
    _tonight(client) if night else _start(client)
    assert test_queue.step()
    _until(lambda: len(looks.legs) == 3)
    assert client.get("/api/first-look").json()["state"] == "testing"
    client.post("/api/first-look/stop")
    _until(lambda: not test_queue.active())
    assert _is_home(looks) and _owed() == 0
    assert _look().note == "You stopped it." and not _go()


@pytest.mark.parametrize("why", ["job", "session", "update"])
def test_it_gives_way_and_then_carries_on_where_it_was(client, looks, monkeypatch, why):
    def leg(n):
        if n == 2:
            {"job": lambda: monkeypatch.setattr(job_queue, "pending", lambda: [{"ticket_id": 1}]),
             "session": lambda: monkeypatch.setattr(coordinator, "waiting", lambda: 1),
             "update": lambda: monkeypatch.setattr(update_gate, "waiting", lambda: True)}[why]()
        return "measured"

    looks.on_leg = leg
    _start(client)
    assert _go()
    assert len(looks.legs) == 2 and _is_home(looks) and _owed() == 0 and coordinator.owner() is None
    assert not _go()
    monkeypatch.setattr(job_queue, "pending", lambda: [])
    monkeypatch.setattr(coordinator, "waiting", lambda: 0)
    monkeypatch.setattr(update_gate, "waiting", lambda: False)
    assert _go()
    assert sorted(fp for fp, _q in looks.legs) == sorted([looks.home, *looks.fps]) and _is_home(looks)


def test_a_pc_that_leaves_puts_the_settings_back_and_its_test_is_made_again(client, looks):
    looks.on_leg = lambda n: "stopped" if n == 2 else "measured"
    _start(client)
    assert _go()
    assert len(looks.legs) == 2 and _is_home(looks) and _owed() == 0
    looks.on_leg = lambda n: "measured"
    assert _go()
    assert looks.legs[2][0] == looks.legs[1][0] and _is_home(looks)
    assert client.get("/api/first-look").json()["done"] == 4


@pytest.mark.parametrize("sure", [False, True])
@pytest.mark.parametrize("live", ["the step's own", "the one before", "SQM off"])
def test_a_restart_mid_chain_puts_the_settings_back(client, looks, live, sure):
    """Killed at any point: the open row is the step's, and the firewall may hold the step's own
    profile, still the one before it, or be off."""
    if sure and live == "the one before":
        pytest.skip("a step is only sure once its own profile was read back")
    with session_scope() as s:
        rival = SQM_OFF_FINGERPRINT if live == "SQM off" else looks.fps[1]
        s.add(AlldayPair(device="PC", home_fingerprint=looks.home, rival_fingerprint=rival,
                         baseline=looks.baseline, unsure=not sure))
    if live == "SQM off":
        mock_mod.MockProvider.set_pipe_enabled(looks, looks.pipe_states()[0]["uuid"], False)
    mock_mod._OVERRIDES["quantum"] = {"the step's own": 4000, "the one before": 3000, "SQM off": 5000 if not sure else BASE}[live]
    test_queue.reset()
    test_queue.keep_promises()
    assert _is_home(looks) and _owed() == 0


@pytest.mark.parametrize("night", [False, True])
@pytest.mark.parametrize("lands", [False, True])
def test_a_switch_that_times_out_is_never_reissued(client, looks, lands, night):
    writes = lambda: [c for c in looks.calls if c in ("apply_many", "set_pipe_enabled")]
    at_fault = []

    def leg(n):
        if n == 2:
            at_fault.append(len(writes()))
            looks.fail_next("timeout", land=lands)
        if n == 4:
            test_queue._stop = "enough"
        return "measured"

    looks.on_leg = leg
    _tonight(client) if night else _start(client)
    assert _go()
    assert _is_home(looks) and _owed() == 0
    if lands:  # read back, found, and the chain goes on
        assert len(looks.legs) == 4
        return
    # The switch that failed, then at most the way home: SQM back on for each pipe, then the settings.
    assert len(looks.legs) == 2 and len(writes()) - at_fault[0] <= (4 if night else 2)
    assert (_look().finished_at is None) is night  # a night carries on, a day doesn't
    if night:
        looks.on_leg = lambda n: "measured" if n < 6 else "stopped"
        assert _go() and _is_home(looks) and _owed() == 0 and len(looks.legs) == 6


def test_a_firewall_that_reboots_gets_the_settings_when_it_returns(client, looks):
    looks.on_leg = lambda n: looks.dark(500) or "measured" if n == 3 else "measured"
    _start(client)
    assert _go()
    assert _owed() == 1 and not test_queue._may_start()
    test_queue._owes = None
    test_queue.keep_promises()  # still dark
    assert _owed() == 1
    looks.dark(0)
    test_queue._retry_at = 0.0
    test_queue.keep_promises()
    assert _is_home(looks) and _owed() == 0


def test_settings_changed_by_hand_are_left_alone(client, looks):
    def leg(n):
        if n == 3:
            mock_mod._OVERRIDES["quantum"] = 4242
        return "measured"

    looks.on_leg = leg
    _start(client)
    assert _go()
    assert _quantum() == 4242 and _owed() == 0


# ── Tonight, instead of the race ────────────────────────────────────────────────────────


def test_a_booked_night_goes_round_with_sqm_off_until_its_end(client, looks):
    _tonight(client)

    def leg(n):
        if n == 12:
            with session_scope() as s:
                s.query(FirstLookPass).one().ends_at = datetime.now(timezone.utc)
        return "measured"

    looks.on_leg = leg
    assert _go()
    five = sorted([looks.home, *looks.fps, SQM_OFF_FINGERPRINT])
    order = [fp for fp, _q in looks.legs]
    assert len(order) == 12 and sorted(order[:5]) == five and sorted(order[5:10]) == five
    assert all(a != b for a, b in pairwise(order))
    assert {q for fp, q in looks.legs if fp == SQM_OFF_FINGERPRINT} == {"off"}
    assert "off" not in {q for fp, q in looks.legs if fp != SQM_OFF_FINGERPRINT}
    assert _is_home(looks) and _owed() == 0 and _look().finished_at is not None and not _go()


def test_the_race_sits_out_only_the_night_that_is_booked(client, looks, monkeypatch):
    from pathbrain import duel

    raced = []
    monkeypatch.setattr(duel, "start", lambda *a, **k: raced.append(1))
    monkeypatch.setattr(scheduler, "_schedule_due", lambda *a: True)
    monkeypatch.setitem(scheduler._state, "duel_last_date", None)
    _tonight(client)
    assert not scheduler._maybe_run_duel() and not raced
    client.post("/api/first-look/stop")
    assert not scheduler._maybe_run_duel()  # not late, either
    scheduler._state["duel_last_date"] = None  # the next night
    assert scheduler._maybe_run_duel() and raced
    scheduler._state["duel_last_date"] = None
    client.post("/api/first-look", json={})  # an ordinary one doesn't take the night
    assert scheduler._maybe_run_duel()


def test_the_booking_is_the_races_own_hours(client, looks):
    """In the race's time zone, whatever the hour it is booked at."""
    from zoneinfo import ZoneInfo

    there = datetime.now(ZoneInfo("America/Chicago"))
    for ahead, state in ((2, "booked"), (-2, "waiting")):
        start = (there + timedelta(hours=ahead)).replace(minute=0, second=0, microsecond=0)
        with session_scope() as s:
            s.query(FirstLookTurn).delete()
            s.query(FirstLookPass).delete()
            save_config(s, {"duel": {"enabled": True, "continuous": False, "hour": start.hour, "minute": 0,
                                     "duration_minutes": 360, "timezone": "America/Chicago"}})
        assert _start(client, tonight=True)["state"] == state
        look = _look()
        assert lab.as_utc(look.ends_at) == start + timedelta(hours=6)
        if ahead > 0:
            assert lab.as_utc(look.starts_at) == start and not test_queue.step() and not first_look.has_tonight()
        else:
            assert first_look.has_tonight()


def test_nothing_starts_before_the_booked_time(client, looks):
    _tonight(client)
    with session_scope() as s:
        s.query(FirstLookPass).one().starts_at = datetime.now(timezone.utc) + timedelta(hours=1)
    assert not test_queue.step() and not first_look.has_tonight()
    assert client.get("/api/first-look").json()["state"] == "booked"


# ── Which settings may be switched ──────────────────────────────────────────────────────


def test_untimed_settings_need_a_yes_and_one_that_interrupts_is_passed_over(client, looks, monkeypatch):
    monkeypatch.setattr(known_good, "MEASURED_QUIET", frozenset({"limit"}))
    plan = client.get("/api/first-look/plan").json()
    assert [c["can"] for c in plan["choices"]] == ["any_time", "untimed", "untimed", "untimed"]
    assert [c["settings"] for c in plan["choices"]] == [[], ["Quantum"], ["Quantum"], ["Quantum"]]
    assert client.post("/api/first-look", json={}).status_code == 422  # only the live one is left
    _start(client, untimed=True)

    def leg(n):
        if n == 1:
            with session_scope() as s:
                for _ in range(2):
                    s.add(FirewallWrite(op="apply_many", owner="duel#1", outcome="ok", field="quantum", gap_ms=30000,
                                        reconfigures=1, at=datetime.now(timezone.utc) - timedelta(days=1)))
        return "measured"

    looks.on_leg = leg
    assert _go()
    got = client.get("/api/first-look").json()
    assert got["skipped"] and all("Switching its Quantum interrupted the connection" in s for s in got["skipped"])
    assert _is_home(looks) and _owed() == 0


def test_profiles_the_pc_has_raced_are_left_out(client, looks):
    with session_scope() as s:
        run = Run(label="x", status=RunStatus.PC_ONLY, settings_fingerprint=looks.fps[0])
        s.add(run)
        s.flush()
        s.add(LabSample(run_id=run.id, device="PC", seq=0, record=LabRecord(
            v=2, host="wikipedia.org", recorded_at=datetime.now(timezone.utc).isoformat())))
    plan = client.get("/api/first-look/plan").json()
    assert looks.fps[0] not in [c["profile"]["fingerprint"] for c in plan["choices"]] and plan["already"] == 1


def test_a_night_booked_before_the_update_carries_on_after_it(client, looks):
    """a737d09's tables, with a booking in them: the new column is added, and the booking still
    has the race's hours, at one load per site."""
    from sqlalchemy import text

    from pathbrain.database import engine, init_db

    _tonight(client)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE first_look_passes DROP COLUMN loads"))
    init_db()
    test_queue.reset()
    test_queue.keep_promises()  # as at every start
    assert first_look.has_tonight() and _look().loads == 1
    looks.on_leg = lambda n: "measured" if n < 7 else client.post("/api/first-look/stop") and "stopped"
    assert _go()
    assert len(looks.legs) == 7 and _is_home(looks) and _owed() == 0
