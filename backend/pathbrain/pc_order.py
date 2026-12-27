"""Who the PC tests next: the old scores choose the order, and nothing else.

When the PC's page loads decide the crown (``lab.decides_crown``), every score measured on the
NAS is retired: it stays readable, but it is another instrument's opinion and never evidence
here. What it is still good for is a guess at where to look first, as a prior methodology's
standings are after a publish (`refresh.seed_field_from_prior`).

That guess is weak: much of the old ranking followed the day a profile ran on, not the profile.
So :func:`starters` does not walk one list. It takes turns between the old head-to-head rating,
the fastest first paint, the fastest largest paint, the old Overall, and the profile least like
those already chosen, so one wrong old ranking cannot bury a good profile.

Once the PC has tested a profile, only the PC's own pairs place it (:func:`standing`). Unsettled
matches are finished first, clear losers and profiles trailing early step aside, and nobody is
ever excluded. Read-only; nothing here moves the crown (`lab.decide` does).
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from .domain.lab import PAINTS, HeadToHead, Matchups, NextTest, PcStanding
from .lab import describe
from .models import Duel, RingRoundMs
from .settings_profile import SQM_OFF_FINGERPRINT
from .shaper_fields import WRITABLE_FIELDS, rate_bits
from .shaper_fields import field as shaper_field

#: Pairs before a profile can be set aside for trailing, and the share of them it must lose on
#: BOTH paints. Simulated, two equal profiles get there about 1 time in 40; it only costs them
#: their place in the line.
BEHIND_PAIRS = 6
BEHIND_SHARE = 0.8
#: Pairs without a winner after which a match is too close to go on with for now.
CLOSE_PAIRS = 24
#: Fewest old ring rounds before a profile's old paint times say anything about its order.
MIN_OLD_ROUNDS = 5
#: Recent duel sessions read for what the PC already settled, once its pairs are past the look-back
#: in force (`grade_rule.look_back`).
REMEMBERED_SESSIONS = 60

FIRST, UNSETTLED, NEW, SET_ASIDE, CLOSE, BEATEN = range(6)
TIER_NAMES = {FIRST: "asked for", UNSETTLED: "unfinished match", NEW: "not tested on the PC yet",
              SET_ASIDE: "behind so far", CLOSE: "too close to call", BEATEN: "already settled"}
_TIER_OF = {"open": UNSETTLED, "behind": SET_ASIDE, "close": CLOSE, "lost": BEATEN, "won": BEATEN}


def standing(h: HeadToHead, challenger: str) -> PcStanding:
    """Where ``challenger`` stands in this PC matchup."""
    mine = "a" if h.a == challenger else "b"
    said = f"{describe(h, challenger)} over {h.pairs} PC pair{'' if h.pairs == 1 else 's'}"
    if h.winner:
        won = h.winner == mine
        return PcStanding(result="won" if won else "lost", pairs=h.pairs, detail=said, grade=h.grade, days=h.days)
    # Under a chosen grading rule that rule is all that is judged, so trailing means on it.
    judged = h.judged_on if h.grade else PAINTS
    paints = [m for m in h.metrics if m.metric in judged and m.pairs >= BEHIND_PAIRS]
    if len(paints) == len(judged) and all(
            (m.b_wins if mine == "a" else m.a_wins) >= BEHIND_SHARE * m.pairs for m in paints):
        return PcStanding(result="behind", pairs=h.pairs, detail=said, grade=h.grade, days=h.days)
    if h.outcome == "trade_off" or h.pairs >= CLOSE_PAIRS:
        return PcStanding(result="close", pairs=h.pairs, detail=said, grade=h.grade, days=h.days)
    return PcStanding(result="open", pairs=h.pairs, detail=said, grade=h.grade, days=h.days)


def against(found: Matchups, defender: str) -> Mapping[str, PcStanding]:
    """Every profile that met ``defender`` back to back on the PC, and where it stands."""
    out: dict[str, PcStanding] = {}
    for h in found.matchups:
        if defender in (h.a, h.b):
            fp = h.b if h.a == defender else h.a
            out[fp] = standing(h, fp)
    return out


def _remembered(session: Session, grade: list[str], days: int) -> Mapping[str, PcStanding]:
    """What the PC settled in recent duel sessions, newest first, for profiles whose page loads
    are older than the lab still judges. What another grading rule or look-back settled is not remembered:
    under this one the profile is untested, not beaten."""
    out: dict[str, PcStanding] = {}
    for matchups in session.scalars(select(Duel.matchups).order_by(Duel.id.desc()).limit(REMEMBERED_SESSIONS)):
        for m in reversed(matchups or []):
            if "pc" in m and m["challenger"] not in out:
                was = PcStanding.model_validate(m["pc"])
                if was.grade == grade and was.days == days:
                    out[m["challenger"]] = was
    return out


def results(session: Session, found: Matchups, defender: str) -> Mapping[str, PcStanding]:
    """Where every profile the PC has tested stands: against ``defender`` if they met, else a
    clear loss to anyone, else what an earlier session recorded."""
    lost = {}
    for h in found.matchups:
        if h.winner:
            loser = h.b if h.winner == "a" else h.a
            lost[loser] = standing(h, loser)
    return {**_remembered(session, found.grade, found.days), **lost, **against(found, defender)}


# ── The old scores, as an order ───────────────────────────────────────────────────────


def _old_paint_gaps(session: Session) -> Mapping[str, dict[str, float]]:
    """Per metric, how much faster (percent) each profile painted than the profile it met back
    to back in the old ring: the median over its rounds, so the day it ran on cancels out."""
    gaps: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for metric, inc, cha, inc_ms, cha_ms in session.execute(select(
            RingRoundMs.metric, RingRoundMs.incumbent, RingRoundMs.challenger,
            RingRoundMs.incumbent_ms, RingRoundMs.challenger_ms)):
        if inc_ms + cha_ms > 0:
            gap = 200 * (inc_ms - cha_ms) / (inc_ms + cha_ms)
            gaps[metric][cha].append(gap)
            gaps[metric][inc].append(-gap)
    return {m: {fp: median(v) for fp, v in by_fp.items() if len(v) >= MIN_OLD_ROUNDS}
            for m, by_fp in gaps.items()}


def _best_first(scores: Mapping[str, float], among: Collection[str]) -> list[str]:
    return sorted((fp for fp in scores if fp in among), key=lambda fp: (-scores[fp], fp))


def _number(key: str, value) -> float | None:
    fld = shaper_field(key)
    if fld is not None and fld.sweep_unit:
        return rate_bits(value, like=f"1{fld.sweep_unit}")
    found = re.match(r"\s*(-?\d+(?:\.\d+)?)", str(value))
    return float(found.group(1)) if found and not isinstance(value, bool) else None


class _Settings:
    """How far apart two profiles' settings are: per writable field, the step as a share of the
    range the field was run over (a field with no number counts whole when it differs)."""

    def __init__(self, settings: Mapping[str, list[dict]]) -> None:
        self.rows = {fp: {(str(pipe["label"]), k): pipe[k] for pipe in pipes for k in WRITABLE_FIELDS
                          if "label" in pipe and k in pipe and pipe[k] is not None}
                     for fp, pipes in settings.items()}
        seen: dict[tuple[str, str], list[float]] = defaultdict(list)
        for row in self.rows.values():
            for key, v in row.items():
                n = _number(key[1], v)
                if n is not None:
                    seen[key].append(n)
        self.span = {key: max(v) - min(v) for key, v in seen.items()}

    def apart(self, a: str, b: str) -> float:
        ra, rb, total = self.rows[a], self.rows[b], 0.0
        for key in set(ra) | set(rb):
            if key not in ra or key not in rb:
                total += 1
            elif ra[key] != rb[key]:
                na, nb = _number(key[1], ra[key]), _number(key[1], rb[key])
                total += 1 if na is None or nb is None else abs(na - nb) / self.span[key] if self.span[key] else 0
        return total


def starters(old: Mapping[str, list[str]], settings: Mapping[str, list[dict]],
             chosen: Collection[str] = ()) -> list[tuple[str, str]]:
    """Every profile in ``settings``, as ``(fingerprint, why)``, in the order to test them.

    Takes turns between the ``old`` lists (what each one says -> its profiles, best first) and
    the profile least like those already picked or ``chosen``. A profile no list names still
    gets its turn by being different."""
    space = _Settings(settings)
    near = {fp: min((space.apart(fp, c) for c in chosen if c in space.rows), default=float("inf"))
            for fp in settings if fp not in chosen}
    lists = {why: iter([(i, fp) for i, fp in enumerate(fps, 1) if fp in near]) for why, fps in old.items()}
    out: list[tuple[str, str]] = []

    def take(fp: str, why: str) -> None:
        out.append((fp, why))
        del near[fp]
        for other in near:
            near[other] = min(near[other], space.apart(other, fp))

    while near:
        for why, ranked in lists.items():
            got = next(((i, fp) for i, fp in ranked if fp in near), None)
            if got is not None:
                take(got[1], f"#{got[0]} {why}")
        if near:
            take(max(near, key=lambda fp: (near[fp], fp)), "its settings differ most from the ones before it")
    return out


def old_lists(session: Session, field: Mapping[str, dict], ratings: Mapping[str, dict]) -> Mapping[str, list[str]]:
    """What each old ranking says -> its profiles, best first."""
    paint = _old_paint_gaps(session)
    overall = {fp: p[k] for fp, p in field.items() for k in ("prior_overall", "overall")
               if k in p and p[k] is not None}
    return {
        "in the old head-to-head results": _best_first(
            {fp: r["rating"] for fp, r in ratings.items() if r["rating"] is not None}, field),
        # Every paint the old ring timed in milliseconds gets its own list.
        **{f"on old {metric.upper()}": _best_first(gaps, field) for metric, gaps in sorted(paint.items())},
        "on the old Overall": _best_first(overall, field),
    }


def line_up(session: Session, found: Matchups, defender: str, field: Mapping[str, dict],
            ratings: Mapping[str, dict], nominated: Mapping[str, str], live: str | None = None,
            looked: Sequence[str] = ()) -> list[NextTest]:
    """Everyone who could face ``defender``, in the order the PC should test them.

    ``field`` is each candidate's profile by fingerprint; ``nominated`` maps the profiles put
    forward for the ring (SQM off on its nights) to the reason; ``live`` is the profile on the
    firewall now; ``looked`` did better than their neighbors in the first look, best first."""
    said = results(session, found, defender)
    candidates = {fp: p for fp, p in field.items() if fp != defender}
    first = {fp: why for fp, why in nominated.items() if fp in candidates}
    if SQM_OFF_FINGERPRINT in candidates and SQM_OFF_FINGERPRINT not in said:
        first.setdefault(SQM_OFF_FINGERPRINT, "SQM off, so shaping itself is tested on the PC")
    if live in candidates and live not in said:
        first.setdefault(live, "it is on the firewall now")

    tested = [defender, *(fp for fp in field if fp in said or fp in first)]
    new = starters(old_lists(session, field, ratings), {fp: p["settings"] for fp, p in field.items() if p["settings"]}, tested)
    untested = {fp for fp, _why in new}
    ahead = [fp for fp in looked if fp in untested]
    new = [*((fp, "it beat its neighbors in the first look") for fp in ahead), *(n for n in new if n[0] not in ahead)]

    out = [NextTest(fingerprint=fp, tier=FIRST, tier_name=TIER_NAMES[FIRST], why=why,
                    result=said[fp].result if fp in said else None) for fp, why in first.items()]
    out += [NextTest(fingerprint=fp, tier=NEW, tier_name=TIER_NAMES[NEW], why=why) for fp, why in new]
    # Most pairs first among unfinished matches: the nearest to an answer.
    for fp, s in sorted(said.items(), key=lambda kv: (-kv[1].pairs, kv[0])):
        if fp in candidates and fp not in first:
            tier = _TIER_OF[s.result]
            out.append(NextTest(fingerprint=fp, tier=tier, tier_name=TIER_NAMES[tier], why=f"{TIER_NAMES[tier]}: {s.detail}",
                                result=s.result))
    return sorted(out, key=lambda t: t.tier)
