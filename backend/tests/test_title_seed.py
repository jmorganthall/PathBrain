"""The title follows the sitting crown (Dec 1).

The belt used to be replayed from the first decided match in the ledger's window, so the
title the ring named could be a chain the crown never held: on Nov 30 an October bout
between two non-crowns seeded it. Under a methodology that crowns by the ring the replay
now starts at the crown and moves on any decided win against it — "a win is a win"
(Josh, Nov 26) — with a draw keeping it.
"""

from __future__ import annotations

from pathbrain import duel as duel_mod


def _mu(inc, cha, verdict, *, wins_inc=6, wins_cha=4, delta=-2.0):
    return {
        "incumbent": inc, "challenger": cha, "incumbent_label": inc, "challenger_label": cha,
        "pairs": wins_inc + wins_cha, "wins_incumbent": wins_inc, "wins_challenger": wins_cha,
        "median_delta": delta, "verdict": verdict, "reason": "test",
    }


def _session(sid, finished_at, *matchups):
    return {"id": sid, "status": "complete" if finished_at else "running",
            "matchups": list(matchups), "champion_fingerprint": None, "finished_at": finished_at}


def _ledger(*sessions):
    """Newest-first, like `_ledger_sessions`."""
    return list(reversed(sessions))


OCT = "2026-10-30T09:00:00"
NOV = "2026-11-29T09:00:00"
SINCE = "2026-11-29T12:00:00+00:00"
DEC = "2026-11-30T09:00:00"


def test_the_replay_starts_at_the_crown_not_at_an_old_bout():
    ledger = _ledger(
        _session(1, OCT, _mu("cactus", "meerkat", "challenger", wins_inc=6, wins_cha=4, delta=0.1)),
        _session(2, NOV, _mu("teal", "x", "incumbent")),
    )
    # Unseeded: the October bout seeds the belt with meerkat, a profile the crown never met.
    assert duel_mod.lineal_belt(ledger)["fingerprint"] == "meerkat"
    seeded = duel_mod.lineal_belt(ledger, ("teal", SINCE))
    assert seeded["fingerprint"] == "teal"
    assert seeded["changes"] == 0 and seeded["title_bouts"] == 0, "bouts before the crown was decided don't replay"


def test_any_decided_win_against_the_crown_takes_it():
    ledger = _ledger(
        # Before the crown was decided, teal beat salamander soundly.
        _session(1, NOV, _mu("teal", "salamander", "incumbent", wins_inc=9, wins_cha=1)),
        # Afterwards salamander wins one narrow match: unseeded, the shared record keeps teal.
        _session(2, DEC, _mu("teal", "salamander", "challenger", wins_inc=5, wins_cha=6, delta=0.02)),
    )
    assert duel_mod.lineal_belt(ledger)["fingerprint"] == "teal"
    seeded = duel_mod.lineal_belt(ledger, ("teal", SINCE))
    assert seeded["fingerprint"] == "salamander"
    assert seeded["took_it_from"] == "teal" and seeded["changes"] == 1 and seeded["since_session"] == 2


def test_a_draw_keeps_the_crown_and_bouts_without_the_holder_cannot_move_it():
    ledger = _ledger(_session(
        2, DEC,
        _mu("teal", "meerkat", "draw", wins_inc=5, wins_cha=5, delta=0.0),
        _mu("cactus", "meerkat", "challenger"),
    ))
    belt = duel_mod.lineal_belt(ledger, ("teal", SINCE))
    assert belt["fingerprint"] == "teal"
    assert (belt["drawn_defences"], belt["title_bouts"], belt["changes"]) == (1, 1, 0)


def test_a_running_session_always_replays():
    ledger = _ledger(_session(3, None, _mu("teal", "meerkat", "challenger")))
    assert duel_mod.lineal_belt(ledger, ("teal", SINCE))["fingerprint"] == "meerkat"


def test_the_chain_follows_each_win_in_order():
    ledger = _ledger(_session(
        2, DEC,
        _mu("teal", "meerkat", "challenger"),
        _mu("meerkat", "cactus", "incumbent"),
        _mu("meerkat", "salamander", "challenger"),
    ))
    belt = duel_mod.lineal_belt(ledger, ("teal", SINCE))
    assert belt["fingerprint"] == "salamander" and belt["took_it_from"] == "meerkat"
    assert belt["changes"] == 2


def test_the_champion_and_defender_read_the_seed():
    ledger = _ledger(
        _session(1, OCT, _mu("cactus", "meerkat", "challenger")),
        _session(2, DEC, _mu("teal", "cactus", "incumbent")),
    )
    seed = ("teal", SINCE)
    fp, belt, _ = duel_mod.belt_holder(ledger, {}, duel_mod.LINEAL_RULE, 0.0, seed)
    assert fp == "teal" and belt["defences"] == 1
    assert duel_mod.defender_reference(ledger, {}, duel_mod.LINEAL_RULE, 0.0, seed) == "teal"
    # No seed (a legacy methodology or a fresh install): the old replay, unchanged.
    assert duel_mod.belt_holder(ledger, {}, duel_mod.LINEAL_RULE)[0] == "meerkat"


def test_title_seed_reads_the_verdict_only_when_the_ring_crowns(monkeypatch):
    from pathbrain import verdict

    monkeypatch.setattr(duel_mod, "_crowned_by_ring", lambda session: True)
    monkeypatch.setattr(verdict, "crown", lambda session: verdict.CrownRead("teal", "Snowy Teal", SINCE, "verdict"))
    assert duel_mod.title_seed(None) == ("teal", SINCE)
    # The pooled stand-in (no Verdict row yet) is not a ring crown: no seed.
    monkeypatch.setattr(verdict, "crown", lambda session: verdict.CrownRead("p", None, SINCE, "pooled"))
    assert duel_mod.title_seed(None) is None
    monkeypatch.setattr(verdict, "crown", lambda session: verdict.CrownRead("teal", None, SINCE, "verdict"))
    monkeypatch.setattr(duel_mod, "_crowned_by_ring", lambda session: False)
    assert duel_mod.title_seed(None) is None


def test_the_rings_number_one_keeps_its_tier_when_it_is_also_a_fused_rival():
    names = ["crown", "leader", "rival", "other"]
    field = {
        "best_fingerprint": "other",
        "profiles": [
            {"fingerprint": n, "label": n, "overall": 70.0, "confident": True, "settings": [],
             "optimistic": 70.0, "iterations": 40}
            for n in names
        ],
    }
    fused = {"best": "rival", "rivals": [
        {"fingerprint": "leader", "gap": 0.1, "gap_se": 0.3, "z": 0.3, "rounds_to_separate": 4, "tied": True},
    ]}
    order = duel_mod.contender_order(field, {}, "crown", fused=fused, ring_leader_fp="leader")
    assert order[0]["fingerprint"] == "leader" and order[0]["tier"] == duel_mod.RING_LEADER_TIER
    tiers = duel_mod.contender_tiers(field, ["leader", "rival"], {}, "crown", fused=fused, ring_leader_fp="leader")
    assert tiers["leader"] == duel_mod.RING_LEADER_TIER
