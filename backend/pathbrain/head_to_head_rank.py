"""Rank profiles by any measure, from the back-to-back pairs already stored.

A grading rule is only a way of reading the record. The PC's page loads are stored raw and so is
which tests were run as a pair (`lab_pairs`), so ranking by FCP today and by
LCP x FCP tomorrow needs no new test and changes nothing stored.

One pair gives one gap: per site, how much slower one side was, then the median over the sites.
Several measures are multiplied, so the gap is that of the product, given per measure (the root
of the product), which keeps its size readable. A matchup's gap is the median of its pairs.

:func:`scale` puts all profiles on one scale (`_places`): if A is 5% faster than B and B 3% faster
than C, A is about 8% faster than C. Every pair takes part, light tests too, each matchup weighted
by its pairs. **Whoever is in front on that scale is the winner**, by any margin (`verdict`), under the
rule in force; a person looking at another rule here moves nothing (`grade_rule`).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from math import exp, log
from statistics import mean, median

from sqlalchemy.orm import Session

from . import grade_rule, lab, lab_pairs, profile_names
from .domain.head_to_head_rank import (MULTIPLIED, Behind, Ranking, RankMeasure, RankOption, RankRow, RuleMatch)
from .domain.lab import SLOW_PAINTS, WindowReading
from .domain.night import Placed
from .lab_loads import _UNITS
from .settings_profile import SQM_OFF_FINGERPRINT

#: Short names. Any other measure goes by the lab's own words for it (`lab.METRIC_WORDS`).
_SHORT: dict[RankMeasure, str] = {
    "first_paint": "FCP", "largest_paint": "LCP", "first_paint_slowest": "Slowest FCP",
    "largest_paint_slowest": "Slowest LCP"}
DEFAULT_RULE: tuple[RankMeasure, ...] = ("first_paint", "largest_paint")


class RuleRefused(ValueError):
    """These measures can't make one ranking."""


def offered() -> list[RankMeasure]:
    """Every measure profiles can be ranked by, the paints first. A new lab measure joins by itself."""
    return [*_SHORT, *(m for m in lab._FROM_RECORD if m not in _SHORT)]


def _name(m: RankMeasure) -> str:
    return _SHORT[m] if m in _SHORT else lab.METRIC_WORDS[m].capitalize()


def checked(asked: Collection[RankMeasure]) -> list[RankMeasure]:
    unknown = sorted(set(asked) - set(offered()))
    if unknown:
        raise RuleRefused(f"the lab has no measure called {unknown[0]!r}")
    rule = [m for m in offered() if m in asked]
    if not rule:
        raise RuleRefused("choose at least one measure")
    zero = [_name(m) for m in rule if m not in MULTIPLIED]
    if len(rule) > 1 and zero:
        raise RuleRefused(f"{zero[0]} can be 0, so it can only rank profiles by itself")
    return rule


def label(rule: Sequence[RankMeasure]) -> str:
    return " × ".join(_name(m) for m in rule)


def _values(w: WindowReading, site: str, rule: Sequence[RankMeasure]) -> Mapping[RankMeasure, float] | None:
    """What one side measured on one site, or None unless it measured the whole rule."""
    out: dict[RankMeasure, float] = {}
    for m in rule:
        by_site = w.slowest if m in SLOW_PAINTS else w.sites
        if site not in by_site or m not in by_site[site]:
            return None
        out[m] = by_site[site][m]
    return out


def _site_gap(a: Mapping[RankMeasure, float], b: Mapping[RankMeasure, float]) -> float | None:
    """How much slower b was, in percent. For times, 100 x the log of the ratio, so gaps add up
    along a chain of profiles and a product's gap is the mean of its measures' gaps. None for a
    time of 0, which no real page load has."""
    if len(a) == 1 and next(iter(a)) not in MULTIPLIED:
        m = next(iter(a))
        return lab._gap_pct(a[m], b[m])
    if min(*a.values(), *b.values()) <= 0:
        return None
    return 100 * mean(log(b[m] / a[m]) for m in a)


def rule_match(pairs: list[tuple[WindowReading, WindowReading]], rule: Sequence[RankMeasure]) -> RuleMatch:
    out = RuleMatch()
    for wa, wb in pairs:
        gaps: list[float] = []
        apart: dict[RankMeasure, list[float]] = defaultdict(list)
        for site in set(wa.sites) & set(wb.sites):
            va, vb = _values(wa, site, rule), _values(wb, site, rule)
            gap = _site_gap(va, vb) if va is not None and vb is not None else None
            if gap is None or va is None or vb is None:
                continue
            gaps.append(gap)
            for m in rule:
                apart[m].append(vb[m] - va[m])
        whole = lab._over_sites(gaps)
        if whole is None:
            continue
        out.gaps.append(whole)
        for m, v in apart.items():
            out.apart[m].append(lab._over_sites(v) or 0.0)
    return out


def _places(gaps: Mapping[tuple[str, str], tuple[Sequence[float], int]], among: Sequence[str]) -> Mapping[str, list[float]]:
    """Numbers per profile (lower is better) that fit the matchups' gaps best, each weighted by its
    pairs: weighted least squares, solved by elimination. A matchup may carry several gaps (the
    rule's, then each measure's), each solved by itself. ``among`` must be connected by ``gaps``; its
    first profile is the zero."""
    free = {fp: i for i, fp in enumerate(among[1:])}
    n = len(free)
    kinds = len(next(iter(gaps.values()))[0])
    rows = [[0.0] * (n + kinds) for _ in range(n)]
    for (a, b), (sizes, weight) in gaps.items():
        for fp, other, sign in ((a, b, -1), (b, a, 1)):
            if fp in free:
                row = rows[free[fp]]
                row[free[fp]] += weight
                for k, size in enumerate(sizes):
                    row[n + k] += sign * weight * size
                if other in free:
                    row[free[other]] -= weight
    for i in range(n):
        top = max(range(i, n), key=lambda r: abs(rows[r][i]))
        rows[i], rows[top] = rows[top], rows[i]
        for r in range(n):
            if r != i and rows[r][i]:
                share = rows[r][i] / rows[i][i]
                rows[r] = [x - share * y for x, y in zip(rows[r], rows[i])]
    return {among[0]: [0.0] * kinds, **{fp: [v / rows[i][i] for v in rows[i][n:]] for fp, i in free.items()}}


def _groups(edges: Collection[tuple[str, str]]) -> list[set[str]]:
    """Profiles linked by matchups, directly or through others."""
    out: list[set[str]] = []
    for a, b in edges:
        touching = [g for g in out if a in g or b in g]
        out = [g for g in out if g not in touching] + [set().union({a, b}, *touching)]
    return out


def scale(session: Session, measures: Sequence[RankMeasure] = (), *, days: int | None = None,
          condition: str | None = lab.CROWN_CONDITION, now: datetime | None = None,
          ) -> tuple[Mapping[tuple[str, str], RuleMatch], list[list[Placed]]]:
    """The head-to-heads under a rule, and every profile's place from all pairs of the last ``days``
    (0: ever; None: the look-back in force). No ``measures``: the standard rule. Profiles that no
    chain of pairs links can't be compared, so each linked group is placed around its own middle: the
    group with the most pairs first, and in each the one in front first."""
    rule = tuple(measures) or DEFAULT_RULE
    days = grade_rule.look_back(session) if days is None else days
    duels: dict[tuple[str, str], RuleMatch] = {}
    both: dict[tuple[str, str], RuleMatch] = {}
    for why, into in ((lab_pairs.JUDGED_WHY, duels), (("first_look",), None)):
        for key, met_in in lab_pairs.matches(session, days=days, condition=condition, why=why, now=now).items():
            found = rule_match(met_in, rule)
            if not found.gaps:
                continue
            if into is not None:
                into[key] = found
            seen = both.setdefault(key, RuleMatch())
            seen.gaps += found.gaps
            for m in rule:
                seen.apart[m] += found.apart[m]
    pairs, played = _counted(both), _counted(duels)
    groups = [_place(sorted(group), both, rule, pairs, played) for group in _groups(both)]
    return duels, sorted(groups, key=lambda g: (-sum(p.pairs for p in g), g[0].fingerprint))


def _counted(matches: Mapping[tuple[str, str], RuleMatch]) -> Counter[str]:
    out: Counter[str] = Counter()
    for key, m in matches.items():
        for fp in key:
            out[fp] += len(m.gaps)
    return out


def _place(group: Sequence[str], matches: Mapping[tuple[str, str], RuleMatch], rule: Sequence[RankMeasure],
           pairs: Counter[str], played: Counter[str]) -> list[Placed]:
    at = _places({k: ([m.gap, *(median(m.apart[x]) for x in rule)], len(m.gaps))
                  for k, m in matches.items() if k[0] in group}, group)
    middle = [median(kind) for kind in zip(*at.values())]
    placed = [Placed(fingerprint=fp, behind_pct=v[0] - middle[0], pairs=pairs[fp], duels=played[fp],
                     behind={m: v[i] - middle[i] for i, m in enumerate(rule, 1)}) for fp, v in at.items()]
    return sorted(placed, key=lambda p: (p.behind_pct, p.fingerprint))


def percent(gap: float, rule: Sequence[RankMeasure]) -> float:
    """A distance on the scale, as an ordinary percentage."""
    return 100 * (exp(gap / 100) - 1) if rule[0] in MULTIPLIED else gap


def ranking(session: Session, measures: Collection[RankMeasure] = DEFAULT_RULE, *, days: int | None = None,
            condition: str | None = lab.CROWN_CONDITION, now: datetime | None = None) -> Ranking:
    """Every profile with head-to-heads on a PC in the last ``days`` (0: ever; None: the look-back
    in force) under one load ``condition``, in the order of `scale` by ``measures`` (several: multiplied)."""
    rule = checked(measures)
    in_force = grade_rule.in_force(session)
    days = in_force.days if days is None else days
    matches, groups = scale(session, rule, days=days, condition=condition, now=now)
    linked = [ps for group in groups if (ps := [p for p in group if p.duels])]
    names = profile_names.names_for(session, {p.fingerprint for g in linked for p in g}) if linked else {}

    def name(fp: str) -> str:
        if fp == SQM_OFF_FINGERPRINT:
            return "SQM off"
        return names[fp] if fp in names else fp[:8]

    beat: dict[str, list[str]] = defaultdict(list)
    lost: dict[str, list[str]] = defaultdict(list)
    for (a, b), m in matches.items():
        if m.gap:
            won, loser = (a, b) if m.gap > 0 else (b, a)
            beat[won].append(name(loser))
            lost[loser].append(name(won))

    rows: list[RankRow] = []
    for i, p in enumerate(linked[0] if linked else []):
        best, fp = linked[0][0], p.fingerprint
        key = (min(fp, best.fingerprint), max(fp, best.fingerprint))
        own = matches[key] if key in matches else None
        ahead = 0.0 if own is None else own.gap if key[0] == fp else -own.gap
        rows.append(RankRow(
            fingerprint=fp, name=name(fp), sqm_off=fp == SQM_OFF_FINGERPRINT, place=i + 1, pairs=p.duels,
            behind_pct=round(percent(p.behind_pct - best.behind_pct, rule), 1),
            behind=[Behind(measure=m, gap=round(p.behind[m] - best.behind[m], 3)) for m in rule],
            against_best=None if own is None else "wins" if ahead > 0 else "loses" if ahead < 0 else "even",
            against_best_pairs=len(own.gaps) if own is not None else 0,
            beat=sorted(beat[fp]), lost_to=sorted(lost[fp])))
    for p in sorted((p for g in linked[1:] for p in g), key=lambda p: (-p.duels, name(p.fingerprint))):
        fp = p.fingerprint
        rows.append(RankRow(fingerprint=fp, name=name(fp), sqm_off=fp == SQM_OFF_FINGERPRINT, pairs=p.duels,
                            beat=sorted(beat[fp]), lost_to=sorted(lost[fp])))
    return Ranking(
        measures=rule, label=label(rule), decides_by=in_force.measures, decides_days=in_force.days, days=days, condition=condition,
        options=[RankOption(measure=m, label=_name(m), unit=_UNITS[m] if m in _UNITS else "ms",
                            combines=m in MULTIPLIED) for m in offered()],
        pairs=sum(len(m.gaps) for m in matches.values()), rows=rows)


__all__ = ["DEFAULT_RULE", "RuleRefused", "offered", "percent", "ranking", "scale"]
