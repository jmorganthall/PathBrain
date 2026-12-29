"""The head-to-head record (`lab_pairs`): written once per pair, rebuilt from past sessions, read by
the judging instead of guessing, with every page load stamped, stored once and never changed."""
from __future__ import annotations

import random
import re
from datetime import timedelta
from itertools import combinations
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from pathbrain import desktop, grade_rule, head_to_head_rank, lab, lab_pairs, verdict
from pathbrain.config_store import save_config
from pathbrain.database import Base, _migrate, session_scope
from pathbrain.domain.head_to_head_rank import GradeRule
from pathbrain.domain.lab import PAIR_GAP_MINUTES, LabBatch, LabTurn
from pathbrain.models import AppConfig, Duel, FirstLookPass, FirstLookTurn, LabPair, LabSample, Run, RunStatus

from tests.test_lab import AUTH, NOW, _race, _rec, _window, token  # noqa: F401 — the fixture

EDGE = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0")
SITES = ("wikipedia.org", "news.google.com", "reddit.com")


@pytest.fixture(autouse=True)
def _own_the_data():
    def clear():
        with session_scope() as s:
            s.query(LabPair).delete()
            s.query(LabSample).delete()
            s.query(AppConfig).filter(AppConfig.key.in_((lab.SITES_BEFORE_STAMPS, grade_rule.KEY))).delete()
            s.query(FirstLookTurn).delete()
            s.query(FirstLookPass).delete()
            s.query(Duel).delete()
        lab._read.clear()
        desktop.reset()

    clear()
    yield
    clear()


def _test(s, fp, minute, paint=400.0, *, status=RunStatus.PC_ONLY, device="pc", flags=(), notes=None, **stamp) -> int:
    """One finished test on a PC, ``minute`` minutes into the period, with one load per site."""
    start = NOW - timedelta(days=5) + timedelta(minutes=minute)
    run = Run(label="p", status=status, settings_fingerprint=fp, started_at=start, notes=notes,
              finished_at=start + timedelta(minutes=2))
    s.add(run)
    s.flush()
    for i, host in enumerate(SITES):
        rec = {**_rec(host=host, fcp=paint / 2 + i, lcp=paint + i, at=start + timedelta(seconds=10 + i)), "flags": list(flags)}
        s.add(LabSample(run_id=run.id, device=device, seq=i, record=rec, **stamp))
    s.flush()
    return run.id


def _on_record(s) -> list[tuple[int, int, str]]:
    return [(p.first_run_id, p.second_run_id, p.why) for p in s.query(LabPair).order_by(LabPair.id)]


# ── Writing ─────────────────────────────────────────────────────────────────────────────


def test_a_pair_is_written_once_in_the_order_it_ran():
    with session_scope() as s:
        x, y = _test(s, "p-b", 0), _test(s, "p-a", 3, 500)
        assert lab_pairs.record(s, x, y, "all_day") and lab_pairs.record(s, x, y, "all_day")
        assert _on_record(s) == [(x, y, "all_day")]
        [(first, second)] = lab_pairs.stored(s)
        assert (first.fingerprint, second.fingerprint) == ("p-b", "p-a")
        [(a, b)] = lab_pairs.matches(s)["p-a", "p-b"]  # by name here, whoever ran first
        assert (a.window_id, b.window_id) == (y, x)


def test_two_tests_that_are_no_pair_are_not_written():
    with session_scope() as s:
        x = _test(s, "p-a", 0)
        no = {"same profile": _test(s, "p-a", 3), "another PC": _test(s, "p-b", 3, device="laptop"),
              "too late": _test(s, "p-b", PAIR_GAP_MINUTES + 1), "not finished": _test(s, "p-b", 4, status=RunStatus.FAILED),
              "forced": _test(s, "p-b", 5, status=RunStatus.FORCED)}
        assert {why: lab_pairs.record(s, x, y, "race") for why, y in no.items()} == dict.fromkeys(no, False)
        assert not lab_pairs.record(s, no["another PC"], x, "race") and _on_record(s) == []


def test_halves_measured_by_different_versions_are_kept_but_not_compared():
    """Known to differ is what counts: a load from before the stamps has none, and still pairs."""
    kept = {"extension_version": "0.8.2", "browser": "Edge 143", "sites": list(SITES)}
    with session_scope() as s:
        for i, (one, other, fair) in enumerate((
                (kept, kept, True), (kept, {**kept, "browser": "Edge 144"}, False),
                (kept, {**kept, "extension_version": "0.8.3"}, False), (kept, {**kept, "sites": ["reddit.com"]}, False),
                ({}, {}, True), ({}, kept, True))):
            x, y = _test(s, f"v{i}-a", 10 * i, **one), _test(s, f"v{i}-b", 10 * i + 3, **other)
            assert lab_pairs.record(s, x, y, "race") is fair
            assert len(_on_record(s)) == i + 1  # the fact is kept either way
            assert ((f"v{i}-a", f"v{i}-b") in lab_pairs.matches(s)) is fair


# ── The judging reads the record, and names the same winners as before it ───────────────


def _guessed(readings, a, b):
    """`lab._pair_up` as it was: pairs re-guessed from timestamps on every read."""
    mine = [r for r in readings if r.fingerprint in (a, b)]
    pairs, i = [], 0
    while i < len(mine) - 1:
        x, y = lab._matched(mine[i], mine[i + 1])
        if (x.fingerprint != y.fingerprint and (x.device, x.link, x.way) == (y.device, y.link, y.way)
                and set(x.sites) & set(y.sites) and y.started_at - x.started_at <= timedelta(minutes=PAIR_GAP_MINUTES)):
            pairs.append((x, y) if x.fingerprint == a else (y, x))
            i += 2
        else:
            i += 1
    return pairs


def _night(s, seed: int) -> list[int]:
    """A race of one defender against four challengers, two at a time, with tests that fail, tests
    where no page load counts, and a pause now and then."""
    rng, minute, ran = random.Random(seed), 0, []
    speed = {"n-belt": 500, "n-1": 430, "n-2": 505, "n-3": 560, "n-4": 495}
    for cycle in range(16):
        pair = [f"n-{(cycle + k) % 4 + 1}" for k in range(2)]
        for fp in ("n-belt", *pair):
            minute += 2 if rng.random() > 0.03 else 45
            luck = rng.random()
            ran.append(_test(s, fp, minute, rng.gauss(speed[fp], 25),
                             status=RunStatus.FAILED if luck < 0.05 else RunStatus.PC_ONLY,
                             flags=("busy_pc",) if 0.05 <= luck < 0.12 else ()))
    return ran


@pytest.mark.parametrize("seed", range(4))
def test_a_race_on_record_is_the_race_as_it_was_guessed(seed):
    with session_scope() as s:
        ran = _night(s, seed)
        s.add(Duel(run_ids=ran))
        s.flush()
        for i in range(1, len(ran) + 1):  # as the race writes it, test by test
            lab_pairs.record_race(s, ran[:i])
        readings = lab.window_readings(s, None)
        fps = sorted({r.fingerprint for r in readings})
        guessed = {(a, b): found for a, b in combinations(fps, 2) if (found := _guessed(readings, a, b))}
        assert lab_pairs.matches(s) == guessed and len(guessed) == 10
        assert sum(map(len, guessed.values())) > 50
        # Filled in afterwards, the same pairs come back.
        live = set(_on_record(s))
        s.query(LabPair).delete()
        assert lab_pairs.fill_from_past(s) == len(live) and set(_on_record(s)) == live


def test_tests_of_two_sessions_that_ran_near_each_other_are_no_pair():
    """The one difference from guessing: nobody ran these against each other."""
    with session_scope() as s:
        first = [_test(s, "c-a", 0), _test(s, "c-b", 3)]
        second = [_test(s, "c-c", 6, notes="All-day pair 7, on pc"), _test(s, "c-d", 9, notes="All-day pair 7, on pc")]
        s.add(Duel(run_ids=first))
        s.flush()
        lab_pairs.fill_from_past(s)
        assert set(lab_pairs.matches(s)) == {("c-a", "c-b"), ("c-c", "c-d")}
        assert _guessed(lab.window_readings(s, None), "c-b", "c-c")  # it used to count
        assert {w for *_ids, w in _on_record(s)} == {"race", "all_day"} and len(second) == 2


def test_the_first_look_is_filled_in_as_a_chain_and_never_picks_a_winner():
    with session_scope() as s:
        look = FirstLookPass()
        s.add(look)
        s.flush()
        ran = [_test(s, f"l-{i % 2}", 3 * i, 900 if i % 2 else 300, status=RunStatus.FIRST_LOOK) for i in range(30)]
        s.add_all(FirstLookTurn(pass_id=look.id, place=i, fingerprint=f"l-{i % 2}", run_id=rid) for i, rid in enumerate(ran))
        s.flush()
        assert lab_pairs.fill_from_past(s) == 29  # each with the one before and the one after
        assert len(lab_pairs.stored(s, why=("first_look",))) == 29
        assert not lab_pairs.matches(s) and not lab.crown_matchups(s).matchups


def test_filling_in_leaves_sessions_already_on_record_alone():
    with session_scope() as s:
        ran = [_test(s, "f-a", 0), _test(s, "f-b", 3), _test(s, "f-a", 6), _test(s, "f-b", 9)]
        s.add(Duel(run_ids=ran))
        s.flush()
        lab_pairs.record(s, ran[0], ran[1], "race")
        assert lab_pairs.fill_from_past(s) == 0 and len(_on_record(s)) == 1


# ── One look-back, in the rule ──────────────────────────────────────────────────────────


def test_every_pair_counts_however_old_until_the_rule_says_otherwise():
    with session_scope() as s:
        for i in range(10):
            days = 24 * 60 * 200 if i < 6 else 0  # six of them are over half a year old
            x, y = _test(s, "o-a", 10 * i - days, 400 + i), _test(s, "o-b", 10 * i + 3 - days, 600 + i)
            assert lab_pairs.record(s, x, y, "race")
        [h] = lab.crown_matchups(s).matchups
        assert (h.days, h.pairs, h.winner) == (0, 10, "a")
        s.add(AppConfig(key=grade_rule.KEY, value=GradeRule(days=30).model_dump()))
        s.flush()
        [h] = lab.crown_matchups(s).matchups
        assert (h.days, h.pairs, h.outcome) == (30, 4, "too_few_pairs")
        assert lab.head_to_head(s, "o-b", "o-a").pairs == 4  # every view of it reads the same pairs
        assert head_to_head_rank.scale(s)[1][0].duels == 4, "and so does the winner"


def test_choosing_a_look_back_is_shown_first_and_then_pressed(client):
    with session_scope() as s:
        save_config(s, {"lab": {"decides_crown": True}})
        for i in range(10):
            lab_pairs.record(s, _test(s, "g-a", 10 * i, 400 + i), _test(s, "g-b", 10 * i + 3, 600 + i), "race")
    try:
        seen = client.get("/api/lab/grade-rule?days=30").json()
        assert (seen["days"], seen["in_use"], seen["winner"]["fingerprint"]) == (30, False, "g-a")
        used = client.post("/api/lab/grade-rule", json={"measures": [], "days": 30, "winner": "g-a"}).json()
        assert used["in_use"] and client.get("/api/lab/ranking").json()["decides_days"] == 30
        with session_scope() as s:
            assert grade_rule.look_back(s) == 30 and verdict.under_grade(s, [], 0).fingerprint == "g-a"
    finally:
        with session_scope() as s:
            save_config(s, {"lab": {"decides_crown": False}})


# ── What a load says about itself, and what protects it ─────────────────────────────────


def _post(client, rid, records, **headers):
    return client.post("/api/lab/samples", json={"window_id": rid, "device": "pc", "records": records},
                       headers={**AUTH, "User-Agent": EDGE, **headers})


def _running(s) -> int:
    run = Run(label="p", status=RunStatus.RUNNING, settings_fingerprint="s-a", started_at=NOW)
    s.add(run)
    s.flush()
    return run.id


def test_each_load_is_stamped_without_the_extension_sending_anything_new(client, token):  # noqa: F811
    with session_scope() as s:
        rid = _running(s)
    desktop.check_in(device="pc", idle="idle", measuring=None, version="0.8.1", clock=None)
    desktop._turn = LabTurn(run_id=rid, device="pc", sites=["reddit.com"])
    desktop.check_in(device="pc", idle="idle", measuring=rid, version="0.8.2", clock=None)
    assert _post(client, rid, [_rec(host="www.reddit.com")]).json()["stored"] == 1
    with session_scope() as s:
        row = s.query(LabSample).filter_by(run_id=rid).one()
        assert (row.extension_version, row.browser, row.sites) == ("0.8.2", "Edge 143", ["reddit.com"])
    assert lab.browser_of(EDGE.split(" Edg/")[0]) == "Chrome 143" and lab.browser_of("curl/8") is None


def test_a_round_sent_again_is_stored_once(client, token):  # noqa: F811
    with session_scope() as s:
        rid = _running(s)
    desktop._turn = LabTurn(run_id=rid, device="pc")
    records = [_rec(host=h, at=NOW + timedelta(seconds=i)) for i, h in enumerate(SITES)]
    assert _post(client, rid, records).json()["stored"] == 3
    half = desktop._half
    again = _post(client, rid, records)
    assert (again.status_code, again.json()["stored"]) == (200, 0)  # 200, or the PC would send it forever
    assert desktop._half == half  # and it doesn't look like the pair's other half
    with session_scope() as s:
        assert s.query(LabSample).filter_by(run_id=rid).count() == 3


def test_loads_stored_twice_in_the_past_count_once():
    with session_scope() as s:
        rid = _test(s, "t-a", 0)
        try:
            s.execute(text("INSERT INTO lab_samples (received_at, run_id, device, any_time, trial, seq, record) "
                           "SELECT received_at, run_id, device, any_time, trial, seq, record FROM lab_samples WHERE run_id = :r"),
                      {"r": rid})
            [w] = lab.window_readings(s, None)
            assert {len(m["largest_paint"]) for m in w.passes.values()} == {1}
            assert [r.loads for r in lab.summary(s).rows if r.fingerprint == "t-a"] == [3]
        finally:
            s.rollback()


def test_editing_the_site_list_does_not_regroup_the_past():
    with session_scope() as s:
        save_config(s, {"lab": {"sites": ["google.com"]}})
        old = _test(s, "e-a", 0)  # from before the stamps
        lab_pairs.fill_from_past(s)
        new = _test(s, "e-a", 5, sites=["news.google.com"])
        save_config(s, {"lab": {"sites": ["reddit.com"]}})
    try:
        with session_scope() as s:
            got = {w.window_id: set(w.sites) for w in lab.window_readings(s, None)}
        assert "google.com" in got[old] and "news.google.com" in got[new]
    finally:
        with session_scope() as s:
            save_config(s, {"lab": {"sites": lab.LabConfig().sites}})


def _table(conn, name):
    return conn.execute(text(f"SELECT * FROM {name} ORDER BY id")).mappings().all()


def test_the_update_keeps_every_load_and_then_refuses_changes(tmp_path):
    """The tables as the running version has them, with loads in them: nothing is lost or altered,
    and from then on nothing can be edited or deleted."""
    eng = create_engine(f"sqlite:///{tmp_path}/old.db")
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("DROP TABLE lab_pairs"))
        for column in ("extension_version", "browser", "sites"):
            c.execute(text(f"ALTER TABLE lab_samples DROP COLUMN {column}"))
        c.execute(text("INSERT INTO runs (id, status, created_at, iterations, iterations_completed) VALUES "
                       "(1, 'PC_ONLY', '2026-12-27', 1, 0), (2, 'PC_ONLY', '2026-12-27', 1, 0)"))
        for seq in (0, 0, 1):  # one of them stored twice, which must not stop the update
            c.execute(text("INSERT INTO lab_samples (received_at, run_id, device, any_time, trial, seq, record) "
                           "VALUES ('2026-12-27', 1, 'pc', 0, 0, :s, '{\"v\": 2}')"), {"s": seq})
        before = _table(c, "lab_samples")
    Base.metadata.create_all(eng)
    _migrate(eng)
    _migrate(eng)
    with eng.begin() as c:
        c.execute(text("INSERT INTO lab_pairs (at, first_run_id, second_run_id, why) VALUES ('2026-12-27', 1, 2, 'race')"))
        after = _table(c, "lab_samples")
        assert [{k: row[k] for k in before[0]} for row in after] == before
        assert all(row["browser"] is None and row["sites"] is None for row in after)
    for sql in ("UPDATE lab_samples SET seq = 9", "DELETE FROM lab_samples", "UPDATE lab_pairs SET why = 'x'",
                "DELETE FROM lab_pairs"):
        with pytest.raises(DBAPIError, match="append-only"), eng.begin() as c:
            c.execute(text(sql))
    # The version before this one, started on the updated database, can still store its loads.
    with eng.begin() as c:
        for _ in range(2):
            c.execute(text("INSERT INTO lab_samples (received_at, run_id, device, any_time, trial, seq, record) "
                           "VALUES ('2026-12-28', 1, 'pc', 0, 0, 1, '{\"v\": 2}')"))


def test_only_one_file_reads_the_pairs_and_none_guesses_them():
    """A second reader would soon pair the same tests differently, as working them out from when
    tests ran did. Only `record_race` may look at how close two tests of one race were."""
    code = {f.name: f.read_text(encoding="utf-8") for f in Path(lab_pairs.__file__).parent.rglob("*.py")}
    assert {name for name, text in code.items() if re.search(r"\bLabPair\b", text)} == {"lab_pairs.py", "models.py"}
    assert {name for name, text in code.items()
            if re.search(r"started_at - \w+\.started_at", text)} == {"lab_pairs.py"}


def test_the_kept_readings_never_mix_the_device_on_trial_with_the_pc():
    with session_scope() as s:
        rid = _test(s, "m-a", 0, paint=400)
        for i, host in enumerate(SITES):
            s.add(LabSample(run_id=rid, device="nas", trial=True, seq=i,
                            record=_rec(host=host, fcp=900, lcp=1800, at=NOW - timedelta(days=5) + timedelta(seconds=30 + i))))
        s.flush()

        def paints(trial: bool) -> set[float]:
            [w] = lab.window_readings(s, None, trial=trial)
            return {m["largest_paint"] for m in w.sites.values()}

        for _ in range(2):  # the second round is answered from what was kept
            assert max(paints(False)) < 500 and paints(True) == {1800}


def test_a_kept_answer_is_asked_again_only_when_a_test_of_its_pair_changes():
    """Profile standings took about 28 s: six parts of the page each read every pair ever run again."""
    from pathbrain import head_to_head_rank

    a = _window("kept-a", NOW - timedelta(hours=60), fcp=200, lcp=400)
    b = _window("kept-b", NOW - timedelta(hours=60) + timedelta(minutes=5), fcp=220, lcp=440)
    asked = []

    def ask(x, y):
        asked.append((x.window_id, y.window_id))
        return x.sites["wikipedia.org"]["first_paint"], y.sites["wikipedia.org"]["first_paint"]

    def answers():
        with session_scope() as s:
            return lab_pairs.from_each(s, "kept-test", ask)

    assert (200, 220) in answers() and (a, b) in asked
    asked.clear()
    assert (200, 220) in answers() and asked == []
    with session_scope() as s:
        before = head_to_head_rank.scale(s)
        extra = lab.LabRecord.model_validate(_rec(fcp=260, lcp=500, at=NOW - timedelta(hours=60) + timedelta(minutes=6)))
        for rid, fcp in ((a, 200), (b, 260)):
            at = NOW - timedelta(hours=60) + timedelta(minutes=1 if rid == a else 6)
            s.add(LabSample(run_id=rid, seq=7, record=extra.model_copy(update={"recorded_at": at.isoformat(), "fcp_ms": fcp})))
        s.commit()
    assert (200, 240) in answers() and asked == [(a, b)]  # b's median of 220 and 260
    with session_scope() as s:
        lab_pairs._answers.clear()
        lab._read.clear()
        afresh = head_to_head_rank.scale(s)
    assert afresh != before
    with session_scope() as s:
        assert head_to_head_rank.scale(s) == afresh  # kept answers and new ones are the same
        s.get(Run, b).status = RunStatus.FAILED
        s.commit()
    assert all(pair != (200, 240) for pair in answers())


def test_one_profiles_matchups_are_the_same_as_in_the_whole_list():
    _race("only-a", "only-b", 2, {"fcp": 200, "lcp": 400}, {"fcp": 220, "lcp": 430}, hours_ago=70)
    with session_scope() as s:
        whole = lab.matchups(s).matchups
        mine = lab.matchups(s, against="only-b").matchups
    assert mine and mine == [h for h in whole if "only-b" in (h.a, h.b)]
