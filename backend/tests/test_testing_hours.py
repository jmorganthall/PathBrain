"""Testing hours per PC (`testing_hours`): when PathBrain may measure on it by itself, and whether
it must be idle. With none set, everything is as it was."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from pathbrain import desktop, lab, testing_hours
from pathbrain.config import get_settings
from pathbrain.config_store import save_config
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabConfig, LabTurn
from pathbrain.domain.testing_hours import TestingHours, TestingWindow
from pathbrain.models import LabSample, Run, RunStatus, TestingHoursSetting

TOKEN = "hours-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ON = LabConfig(enabled=True)
#: A Wednesday, 10:00 in Chicago.
WED = datetime(2026, 12, 23, 16, 0, tzinfo=timezone.utc)
WORK = {"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(get_settings(), "field_ingest_token", SecretStr(TOKEN))

    def clean():
        desktop.reset()
        with session_scope() as s:
            s.query(TestingHoursSetting).delete()
            s.query(Run).filter(Run.status == RunStatus.RUNNING).update({"status": RunStatus.FAILED})
            save_config(s, {"lab": {"enabled": False}})

    clean()
    yield
    clean()


def _hours(*windows, zone="America/Chicago") -> TestingHours:
    return TestingHours(windows=[TestingWindow(**w) for w in windows], timezone=zone)


def _ask(idle, at=WED, device="PC", can_force=True):
    desktop.check_in(device=device, idle=idle, measuring=None, version="0.8.0", clock=None, can_force=can_force, now=at)


@pytest.mark.parametrize("window, at, opened", [
    (WORK, WED, True),
    (WORK, WED - timedelta(hours=1), True),  # 9:00 sharp
    (WORK, WED + timedelta(hours=7), False),  # 17:00 sharp
    (WORK, WED + timedelta(days=3), False),  # Saturday
    ({"days": [1], "start": "22:00", "end": "11:00"}, WED, True),  # Tuesday's night, still on
    ({"days": [2], "start": "22:00", "end": "11:00"}, WED, False),
    ({"days": [6], "start": "20:00", "end": "08:00"}, WED - timedelta(days=2, hours=4), True),  # over the week's end
    ({"days": [2], "start": "00:00", "end": "00:00"}, WED, True),  # a whole day
])
def test_a_window_is_open_in_its_own_time_zone(window, at, opened):
    assert (testing_hours.open_window(_hours(window), at) is not None) is opened


def test_a_window_can_be_asked_to_stay_open_a_while():
    assert testing_hours.open_window(_hours(WORK), WED + timedelta(hours=6, minutes=50), for_minutes=8)
    assert not testing_hours.open_window(_hours(WORK), WED + timedelta(hours=6, minutes=55), for_minutes=8)
    assert testing_hours.next_open(_hours(WORK), WED + timedelta(hours=8)) == WED + timedelta(hours=23)


def test_no_hours_is_as_before_and_hours_decide_who_may_measure():
    def up():
        return desktop.next_up(now=WED) is not None

    _ask("idle")
    assert up()
    _ask("active")
    assert not up()

    desktop.set_hours({"PC": _hours(WORK)})  # idle only
    assert not up()
    _ask("idle")
    assert up()
    desktop.set_hours({"PC": _hours({**WORK, "end": "10:00"})})
    assert not up() and desktop.connected(WED)[0][1] == "off_hours"
    _ask("run_now")
    assert up()  # its owner pressed Run now

    desktop.set_hours({"PC": _hours({**WORK, "needs_idle": False})})
    _ask("active")
    assert up() and desktop.connected(WED)[0][1] == "ready"
    _ask("active", can_force=False)  # an extension that would refuse while in use
    assert not up()


def test_loads_from_hours_that_allow_use_are_marked_offered_as_forced_and_judged_apart(client):
    now = datetime.now(timezone.utc)
    always = {"days": list(range(7)), "start": "00:00", "end": "00:00", "needs_idle": False}
    with session_scope() as s:
        save_config(s, {"lab": {"enabled": True}})
        testing_hours.choose(s, "PC", _hours(always))
        run = Run(label="x", status=RunStatus.RUNNING, settings_fingerprint="fp-hours", started_at=now)
        s.add(run)
        s.flush()
        run_id = run.id
    _ask("active", at=now)

    seen = {}

    def measure() -> bool:
        if not seen:
            seen["window"] = client.get("/api/lab/window", params={"device": "PC", "idle": "active", "can_force": True},
                                        headers=AUTH).json()
            rec = {"v": 2, "host": "wikipedia.org", "recorded_at": datetime.now(timezone.utc).isoformat(), "fcp_ms": 500, "lcp_ms": 800}
            seen["post"] = client.post("/api/lab/samples", headers=AUTH, json={"window_id": run_id, "device": "PC", "records": [rec]})
        return False

    assert desktop.give_turn(run_id, ON, stopped=measure, poll_s=0.01) == "measured"
    assert seen["window"]["open"] and seen["window"]["forced"]
    assert seen["post"].status_code == 200
    with session_scope() as s:
        run = s.get(Run, run_id)
        run.status, run.finished_at = RunStatus.PC_ONLY, datetime.now(timezone.utc)
        s.commit()
        assert [x.any_time for x in s.query(LabSample).filter(LabSample.run_id == run_id)] == [True]
        [w] = lab.window_readings(s, {"fp-hours"})
        assert w.condition == lab.IN_USE != lab.CROWN_CONDITION


def test_closing_the_test_tab_ends_a_turn_beside_someones_work():
    desktop._turn = LabTurn(run_id=1, device="PC")
    desktop.stop_any_time()
    assert not desktop._turn.abandoned  # an idle turn is ended by the extension itself
    desktop._turn = LabTurn(run_id=1, device="PC", any_time=True)
    desktop.stop_any_time()
    assert desktop._turn.abandoned


def test_the_page_sets_reads_and_clears_hours_and_overlaps_are_refused(client):
    _ask("idle", at=datetime.now(timezone.utc))

    def put(windows, zone="America/Chicago"):
        return client.put("/api/devices/hours", json={"device": "PC", "hours": {"windows": windows, "timezone": zone}})

    def shown():
        return next(d for d in client.get("/api/devices").json()["devices"] if d["name"] == "PC")

    assert shown()["hours"] is None
    assert put([WORK]).status_code == 204
    assert shown()["hours"]["windows"] == [{**WORK, "needs_idle": True}]
    assert put([WORK, {**WORK, "start": "17:00", "end": "22:00"}]).status_code == 204  # touching is fine
    r = put([WORK, {"days": [1], "start": "22:00", "end": "09:30"}])
    assert r.status_code == 422 and "overlap" in r.json()["detail"]
    assert put([WORK], zone="Mars/Base").status_code == 422
    assert put([{**WORK, "start": "9:00"}]).status_code == 422
    assert put([]).status_code == 204
    assert shown()["hours"] is None
