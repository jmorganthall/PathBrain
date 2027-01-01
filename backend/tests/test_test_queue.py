"""The test queue (`test_queue`): who goes first, and the same care for every source's tests."""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from pathbrain import allday, coordinator, desktop, extension_package, first_look, line_up, nas_trial, night, off_match, stagger_trial, test_queue
from pathbrain.database import session_scope
from pathbrain.domain.lab import LabConfig
from pathbrain.domain.test_queue import Ask, Want
from pathbrain.models import AlldayPair, Run, RunStatus
from pathbrain.providers import mock as mock_mod
from pathbrain.settings_profile import normalize

from tests.test_allday import BASE, _last, _quantum, _until, rig  # noqa: F401 — the fixture


class Asked:
    """A source that wants the given profiles in turn, and remembers what it was told."""

    NAME = "A made-up source"

    def __init__(self, *wants: Want, ask: Ask | None = None):
        self.wants, self.ask, self.told, self.errors = list(wants), ask or Ask(), [], []

    def due(self, session, now):
        return self.ask if self.wants else None

    def tests(self, home, device):
        while self.wants:
            self.told.append((yield self.wants[0]))
            self.wants.pop(0)

    def failed(self, why):
        self.errors.append(why)


@pytest.fixture()
def wants(rig):  # noqa: F811
    def want(fp: str, **kw) -> Want:
        quantum = BASE if fp == rig.home else 3000
        settings = [{**p, "quantum": quantum} if i == 0 else p for i, p in enumerate(normalize(rig.discover()))]
        return Want(fingerprint=fp, settings=settings, label="x", notes="x", kept_as=RunStatus.FIRST_LOOK, **kw)

    return want


def _serve(monkeypatch, *sources) -> bool:
    monkeypatch.setattr(test_queue, "_sources", lambda: sources)
    test_queue.hurry()
    began = test_queue.step()
    _until(lambda: not test_queue.active())
    return began


def test_what_a_person_asked_for_goes_first_and_all_day_testing_last():
    assert [s.NAME for s in test_queue._sources()] == [
        first_look.NAME, nas_trial.NAME, stagger_trial.NAME, off_match.NAME, line_up.NAME, night.NAME, allday.NAME]


def test_a_source_that_can_be_served_is_not_held_up_by_one_that_cannot(rig, wants, monkeypatch):  # noqa: F811
    away, here = Asked(wants(rig.rival), ask=Ask(device="A PC that is off")), Asked(wants(rig.rival))
    assert _serve(monkeypatch, away, here)
    assert not away.told and len(here.told) == 1


def test_a_source_gives_way_to_an_earlier_one_but_finishes_its_pair(rig, wants, monkeypatch):  # noqa: F811
    first = Asked()
    first.NAME = "An earlier source"
    later = Asked(wants(rig.home, partner=rig.rival), wants(rig.rival, completes=True), wants(rig.rival, partner=rig.home))

    def leg(n):
        if n == 1:
            first.wants.append(wants(rig.rival))
        return "measured"

    rig.on_leg = leg
    assert _serve(monkeypatch, first, later)
    assert len(later.told) == 2 and not first.told and _last().measured
    assert (_quantum(), _last().finished_at is not None) == (BASE, True)
    assert _serve(monkeypatch, first, later) and len(first.told) == 1


def test_a_test_on_a_named_pc_gets_that_pc(rig, wants, monkeypatch):  # noqa: F811
    asked = []
    turn = desktop.give_turn
    monkeypatch.setattr(desktop, "give_turn", lambda run_id, cfg, **kw: asked.append(cfg.device) or turn(run_id, cfg, **kw))
    source = Asked(wants(rig.rival, device="NAS"), wants(rig.home))
    _serve(monkeypatch, source)
    assert asked == ["NAS", "PC"]


def test_a_source_hears_why_its_test_was_not_measured(rig, wants, monkeypatch):  # noqa: F811
    rig.on_leg = lambda n: "timed_out"
    source = Asked(wants(rig.rival))
    _serve(monkeypatch, source)
    assert [(o.run_id, o.why, o.refused) for o in source.told] == [(None, "The PC took too long.", False)]
    assert _quantum() == BASE and not test_queue.step()  # not at once again


def test_a_source_that_breaks_still_gets_the_settings_put_back(rig, wants, monkeypatch):  # noqa: F811
    class Broken(Asked):
        def tests(self, home, device):
            yield self.wants[0]
            raise ValueError("a bug in the source")

    source = Broken(wants(rig.rival))
    _serve(monkeypatch, source)
    assert _quantum() == BASE and _last().finished_at is not None
    assert len(source.errors) == 1


def test_settings_left_by_the_version_before_are_put_back(rig):  # noqa: F811
    """An update can land while all-day testing, under its old name on the ledger, is on a rival."""
    from pathbrain.models import FirewallWrite

    with session_scope() as s:
        s.add(AlldayPair(device="PC", home_fingerprint=rig.home, rival_fingerprint=rig.rival,
                         baseline=normalize(rig.discover())))
        s.flush()
        s.add(FirewallWrite(op="apply_many", owner="allday", outcome="ok", reconfigures=1))
    mock_mod._OVERRIDES["quantum"] = 3000
    test_queue.reset()
    test_queue.keep_promises()
    assert _quantum() == BASE and _last().finished_at is not None


def test_a_run_is_kept_as_what_its_source_said(rig, wants, monkeypatch):  # noqa: F811
    source = Asked(wants(rig.rival))
    _serve(monkeypatch, source)
    with session_scope() as s:
        assert s.get_one(Run, source.told[0].run_id).status == RunStatus.FIRST_LOOK


def test_nobody_else_hands_a_pc_a_test():
    """The night race still does (`runner`, `pc_leg`). Anything new is a source of the queue."""
    code = Path(test_queue.__file__).parent
    users = {p.stem for p in code.rglob("*.py") if re.search(r"\bgive_turn\(", p.read_text(encoding="utf-8"))}
    assert users == {"desktop", "test_queue", "runner", "pc_leg"}


def test_a_forced_test_never_writes_and_shares_the_queue(rig, monkeypatch):  # noqa: F811
    from pathbrain import coordinator, forced_test, lab
    from pathbrain.config_store import get_config

    seen = []
    rig.on_leg = lambda n: seen.append((test_queue.serving(), coordinator.owner())) or "measured"
    with session_scope() as s:
        cfg = lab.lab_config(get_config(s))
    forced_test.reset()
    forced_test.ask("PC", cfg)
    _until(lambda: not forced_test.active())
    assert seen == [(forced_test.NAME, test_queue.OWNER)] and rig.legs == [(rig.home, BASE)]
    assert rig.reconfigures == 0 and forced_test.current().state == "done" and not test_queue.active()
    forced_test.reset()


@pytest.mark.parametrize("stopped", [False, True])
def test_a_forced_test_never_waits_forever_for_one_that_hangs(rig, wants, monkeypatch, stopped):  # noqa: F811
    monkeypatch.setattr(test_queue, "LEAVE_S", 60 if stopped else 0.1)
    monkeypatch.setattr(test_queue, "_running", "One that hangs")
    asked = Asked(wants(rig.home, forced=True))
    pressed = iter([False])  # Stop is pressed once the pipeline is its own
    go = lambda: test_queue.run(asked, "PC", LabConfig(), abort=lambda: stopped and next(pressed, True))  # noqa: E731
    if stopped:
        with pytest.raises(coordinator.CoordinatorAborted):
            go()
    else:
        go()
    assert not asked.told and len(asked.errors) == (0 if stopped else 1)
    assert test_queue.serving() == "One that hangs" and coordinator.owner() is None
    test_queue._release()


@pytest.mark.parametrize("can_wait", [True, False])
def test_a_pc_that_can_gets_ready_during_the_pause_after_a_switch(rig, wants, monkeypatch, can_wait):  # noqa: F811
    """It is given its turn at once with the pause still to run. An older extension would load its
    first page then, so its turn starts after the pause. No switch, no pause."""
    began: list[tuple[float, float]] = []  # the turn's start, and the moment pages may load
    turn = desktop.give_turn

    def give_turn(run_id, cfg, *, ready_at, **kw):
        began.append((time.monotonic(), ready_at))
        return turn(run_id, cfg, **kw)

    monkeypatch.setattr(desktop, "give_turn", give_turn)
    monkeypatch.setattr(test_queue, "SETTLE_S", 1.0)
    desktop.check_in(device="PC", idle="idle", measuring=None, version="1", clock=None, can_force=True, can_wait=can_wait)
    assert _serve(monkeypatch, Asked(wants(rig.home), wants(rig.rival)))
    home, switched = began
    assert home[1] <= home[0]
    left = switched[1] - switched[0]
    assert 0.5 < left <= 1.0 if can_wait else left <= 0


def _pc(version: str, updates="on") -> None:
    desktop.check_in(device="PC", idle="idle", measuring=None, version=version, clock=None, can_force=True, updates=updates)


def test_testing_makes_room_for_a_pc_to_update_its_extension(rig, wants, monkeypatch):  # noqa: F811
    """JM-HPDT stayed on the old version for an hour: tests followed each other and none may run."""
    monkeypatch.setattr(extension_package, "newer_than", {"1": "2"}.get)
    source = Asked(wants(rig.home, partner=rig.rival), wants(rig.rival, completes=True), wants(rig.rival, partner=rig.home))

    def leg(n):
        if n == 1:
            _pc("1")
        return "measured"

    rig.on_leg = leg
    assert _serve(monkeypatch, source)
    assert len(source.told) == 2 and _quantum() == BASE, "the pair is finished first"
    assert not _serve(monkeypatch, source) and coordinator.owner() is None
    _pc("2")
    assert _serve(monkeypatch, source) and len(source.told) == 3


def test_an_update_that_does_not_come_holds_testing_up_once(rig, wants, monkeypatch):  # noqa: F811
    monkeypatch.setattr(extension_package, "newer_than", {"1": "2"}.get)
    source = Asked(wants(rig.home), wants(rig.home))
    _pc("1")
    assert not _serve(monkeypatch, source)
    monkeypatch.setattr(test_queue, "UPDATE_WAIT_S", 0.0)
    assert _serve(monkeypatch, source) and len(source.told) == 2


def test_no_room_is_made_where_updates_are_off(rig, wants, monkeypatch):  # noqa: F811
    monkeypatch.setattr(extension_package, "newer_than", {"1": "2"}.get)
    _pc("1", updates="none")
    assert _serve(monkeypatch, Asked(wants(rig.home)))


def test_the_hourly_check_does_not_take_the_time_an_update_needs(rig, wants, monkeypatch):  # noqa: F811
    from pathbrain.config_store import save_config

    monkeypatch.setattr(extension_package, "newer_than", {"1": "2"}.get)
    monkeypatch.setattr(test_queue, "_sources", lambda: (Asked(wants(rig.home)),))
    _pc("1")
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
        try:
            assert test_queue.goes_first(s)
            _pc("2")
            monkeypatch.setattr(test_queue, "_sources", lambda: ())
            assert not test_queue.goes_first(s)
        finally:
            save_config(s, {"lab": {"decides_crown": False}})


@pytest.mark.parametrize("bad, ran", [
    ([], "abba"), ([0], "abbaab"), ([1], "abbaba"), ([0, 1, 2, 3], "abbaabba")], ids=["fine", "first", "second", "always"])
def test_a_pair_in_which_a_page_failed_runs_again_once(monkeypatch, bad, ran):
    counts = iter(range(9))
    monkeypatch.setattr(test_queue.lab_pairs, "record", lambda *_a: next(counts) not in bad)
    tests = test_queue.there_and_back("a", "b", {"a": [], "b": []}, {"a": "A", "b": "B"}, why="night", label="Night", device="PC")
    seen, want = "", next(tests)
    try:
        while True:
            seen += want.fingerprint
            want = tests.send(test_queue.Outcome(run_id=len(seen)))
    except StopIteration:
        pass
    assert seen == ran


@pytest.mark.parametrize("bad, tests_run, switches", [
    ([], 4, 2), ([0], 6, 4), ([1], 6, 4), ([0, 1, 2, 3], 8, 4)], ids=["fine", "first", "second", "always"])
def test_running_a_failed_pair_again_costs_two_switches_at_most(rig, monkeypatch, bad, tests_run, switches):  # noqa: F811
    counts = iter(range(9))
    monkeypatch.setattr(test_queue.lab_pairs, "record", lambda *_a: next(counts) not in bad)
    settings = {rig.home: normalize(rig.discover())}
    settings[rig.rival] = [{**p, "quantum": 3000} if i == 0 else p for i, p in enumerate(settings[rig.home])]

    class Meeting(Asked):
        def due(self, session, now):
            return self.ask

        def tests(self, home, device):
            yield from test_queue.there_and_back(rig.home, rig.rival, settings, {fp: fp for fp in settings}, why="night",
                                                 label="Night", device=device)

    _serve(monkeypatch, Meeting())
    assert (len(rig.legs), rig.reconfigures, _quantum()) == (tests_run, switches, BASE)
