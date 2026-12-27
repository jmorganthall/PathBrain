"""Which profiles are known good, and so are tested at any hour (`allday`) instead of at night.

A profile is **known good** when it hasn't clearly lost or trailed on a PC, and either

- it has at least `TRIED_PAIRS` back-to-back PC pairs, which is what the nightly race gives a
  profile it hasn't tried, or
- it is one of the `OLD_BEST` best of the old head-to-head race, so there is something to start on.

That means "worth more testing", not "a winner": only `lab.decide` names winners, and
`TRIED_PAIRS` are too few for one. Losing on a PC takes a profile off the list again. SQM off is
never on it.

A profile also stays in the night when switching to it writes a setting that isn't known to leave
the connection alone (`quiet_fields`).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import duel, pc_order
from .domain.lab import Matchups
from .models import FirewallWrite
from .settings_profile import is_sqm_off_profile
from .shaper_fields import WRITABLE_FIELDS

TRIED_PAIRS = pc_order.BEHIND_PAIRS
OLD_BEST = 10

#: Timed on this firewall without an outage (`shaper_fields`, the note on ``flows``). The other
#: writable settings have to show it in the write ledger first.
MEASURED_QUIET = frozenset({"quantum", "limit"})
#: The ledger's proof, per setting: this many watched writes, looking at the newest ``LOOK_BACK``.
PROOF_WRITES = 3
LOOK_BACK = 10
#: An outage a person would notice. One in the newest writes may be the line's own.
OUTAGE_MS = 1000.0
EXCUSED = 1


def _timed_writes(session: Session) -> Mapping[str, list[bool]]:
    """Per setting, whether each of its newest timed writes interrupted the connection."""
    seen: dict[str, list[bool]] = defaultdict(list)
    for fields, outcome, gap_ms in session.execute(
            select(FirewallWrite.field, FirewallWrite.outcome, FirewallWrite.gap_ms)
            .where(FirewallWrite.field.is_not(None), FirewallWrite.outcome != "refused",
                   FirewallWrite.gap_ms.is_not(None) | (FirewallWrite.outcome == "failed"))
            .order_by(FirewallWrite.id.desc()).limit(500)):
        for name in fields.split(","):
            if len(seen[name]) < LOOK_BACK:
                seen[name].append(outcome == "failed" or gap_ms >= OUTAGE_MS)
    return seen


def quiet_fields(session: Session) -> frozenset[str]:
    """The settings that can be switched while people use the network: their recent writes, as
    timed by `link_watch`, didn't interrupt it. ``flows`` is never written at all."""
    seen = _timed_writes(session)
    return frozenset(f for f in WRITABLE_FIELDS if sum(seen[f]) <= EXCUSED
                     and (f in MEASURED_QUIET or len(seen[f]) >= PROOF_WRITES))


def loud_fields(session: Session) -> frozenset[str]:
    """The settings whose recent writes did interrupt the connection, more than once."""
    seen = _timed_writes(session)
    return frozenset(f for f in WRITABLE_FIELDS if sum(seen[f]) > EXCUSED)


def switched(here: list[dict], there: list[dict]) -> set[str]:
    """The settings a switch between two stored profiles writes."""
    now = {p["label"]: p for p in here if "label" in p}
    return {k for p in there if "label" in p and p["label"] in now for k in WRITABLE_FIELDS
            if k in p and p[k] is not None and (k not in now[p["label"]] or p[k] != now[p["label"]][k])}


def best_first(session: Session, found: Matchups, defender: str) -> list[str]:
    """The known good profiles in the order to test them against ``defender``: unfinished PC
    matches nearest to an answer, then the old race's best, then matches already answered."""
    said = pc_order.results(session, found, defender)
    out = {fp for fp, s in said.items() if s.result in ("lost", "behind")}
    tried = sorted((fp for fp, s in said.items() if s.pairs >= TRIED_PAIRS), key=lambda fp: (-said[fp].pairs, fp))
    old = duel.ring_order(session)[:OLD_BEST]
    order = [*(fp for fp in tried if said[fp].result == "open"),
             *(fp for fp in old if fp not in said or said[fp].result == "open"),
             *(fp for fp in (*tried, *old) if fp in said)]
    return [fp for fp in dict.fromkeys(order) if fp != defender and fp not in out and not is_sqm_off_profile(fp)]


def night_order(line: list, known: Collection[str]) -> list:
    """The nightly race's line-up with the profiles the PC hasn't tried ahead of the known good
    ones, which are tested at any hour. Those asked for by name keep their place, and the known
    good stay at the back so a night with nothing new still has someone to race."""
    def turn(c) -> int:
        if c.tier == pc_order.FIRST:
            return 0
        return 2 if c.fingerprint in known else 1 if c.tier in (pc_order.UNSETTLED, pc_order.NEW) else 3

    return sorted(line, key=turn)
