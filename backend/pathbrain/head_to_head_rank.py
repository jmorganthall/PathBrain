"""Rank profiles by any measure, from the back-to-back pairs already stored.

A grading rule is only a way of reading the record. The PC's page loads are stored raw and the
pairs are rebuilt from them on every read (`lab.window_readings`), so ranking by FCP today and by
LCP x FCP tomorrow needs no new test and changes nothing stored.

One pair gives one gap: per site, how much slower one side was, then the median over the sites.
Several measures are multiplied, so the gap is that of the product, given per measure (the root
of the product), which keeps its size readable. A matchup's gap is the median of its pairs.

Profiles that never met are placed through the ones both met (`_places`): if A is 5% faster than
B and B 3% faster than C, A is about 8% faster than C. That sets the order only. Whether one
profile really beats another is said only for two that met, by the lab's own test (`lab._clear`).

It judges the measure asked for and nothing else, and it decides nothing: the crown is the
Verdict's (`verdict.current`), and looking at another ranking never reaches the firewall. Only a
person's press makes a rule decide the crown (`grade_rule`).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timezone
from itertools import combinations
from math import exp, log
from statistics import mean, median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import grade_rule, lab, profile_names
from .config_store import get_config
from .domain.head_to_head_rank import (MULTIPLIED, Behind, Ranking, RankMeasure, RankOption, RankRow, RuleMatch)
from .domain.lab import SLOW_PAINTS, WindowReading
from .lab_loads import _UNITS
from .models import LabSample, Run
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


def _places(gaps: Mapping[tuple[str, str], tuple[float, int]], among: Sequence[str]) -> Mapping[str, float]:
    """One number per profile (lower is better) that fits the matchups' gaps best, each weighted
    by its pairs: weighted least squares, solved by elimination. ``among`` must be connected by
    ``gaps``; its first profile is the zero."""
    free = {fp: i for i, fp in enumerate(among[1:])}
    n = len(free)
    rows = [[0.0] * (n + 1) for _ in range(n)]
    for (a, b), (gap, weight) in gaps.items():
        for fp, other, sign in ((a, b, -1), (b, a, 1)):
            if fp in free:
                row = rows[free[fp]]
                row[free[fp]] += weight
                row[n] += sign * weight * gap
                if other in free:
                    row[free[other]] -= weight
    for i in range(n):
        top = max(range(i, n), key=lambda r: abs(rows[r][i]))
        rows[i], rows[top] = rows[top], rows[i]
        for r in range(n):
            if r != i and rows[r][i]:
                share = rows[r][i] / rows[i][i]
                rows[r] = [x - share * y for x, y in zip(rows[r], rows[i])]
    return {among[0]: 0.0, **{fp: rows[i][n] / rows[i][i] for fp, i in free.items()}}


def _groups(edges: Collection[tuple[str, str]]) -> list[set[str]]:
    """Profiles linked by matchups, directly or through others."""
    out: list[set[str]] = []
    for a, b in edges:
        touching = [g for g in out if a in g or b in g]
        out = [g for g in out if g not in touching] + [set().union({a, b}, *touching)]
    return out


def _ranked(matches: Mapping[tuple[str, str], RuleMatch], enough: int) -> list[str]:
    """The profiles that can be ranked together: each with ``enough`` pairs against the others.
    Dropping one can leave another short, so repeat until it settles. Profiles in separate groups
    can't be ordered against each other: the group with the most pairs is ranked."""
    keep = {fp for key in matches for fp in key}
    while keep:
        held = {k: m for k, m in matches.items() if k[0] in keep and k[1] in keep}
        pairs: Counter[str] = Counter()
        for (a, b), m in held.items():
            pairs[a] += len(m.gaps)
            pairs[b] += len(m.gaps)
        still = {fp for fp in keep if pairs[fp] >= enough}
        if still == keep:
            return sorted(max(_groups(held), key=lambda g: (sum(pairs[fp] for fp in g), sorted(g))))
        keep = still
    return []


#: The last readings and what they were read from, so trying another measure doesn't parse every
#: page load again. One entry: the page asks for one period at a time.
_kept: tuple[tuple, list[WindowReading]] | None = None


def _readings(session: Session, days: int, now: datetime | None) -> list[WindowReading]:
    """`lab.window_readings`, kept until a load arrives, a test finishes or the sites change. A
    load leaving the period is noticed with the next of those, or within the hour."""
    global _kept
    at = now or datetime.now(timezone.utc)
    done, last = session.execute(select(func.count(Run.id), func.max(Run.finished_at))
                                 .where(Run.status.in_(lab.JUDGED))).one()
    key = (session.scalar(select(func.max(LabSample.id))), done, last, days, at.strftime("%Y%m%d%H"),
           tuple(lab.lab_config(get_config(session)).sites))
    kept = _kept
    if kept is None or kept[0] != key:
        kept = (key, lab.window_readings(session, None, days=days, now=at))
        _kept = kept
    return kept[1]


def ranking(session: Session, measures: Collection[RankMeasure] = DEFAULT_RULE, *, days: int = 30,
            condition: str | None = lab.CROWN_CONDITION, now: datetime | None = None) -> Ranking:
    """Every profile with back-to-back PC pairs in the last ``days`` under one load ``condition``,
    ranked by ``measures`` (several: multiplied)."""
    rule = checked(measures)
    readings = [r for r in _readings(session, days, now) if r.condition == condition]
    fps = sorted({r.fingerprint for r in readings})
    matches: dict[tuple[str, str], RuleMatch] = {}
    for a, b in combinations(fps, 2):
        found = rule_match(lab._pair_up(readings, a, b), rule)
        if found.gaps:
            matches[a, b] = found

    enough = lab._enough_pairs(1)
    pairs: Counter[str] = Counter()
    for (a, b), m in matches.items():
        pairs[a] += len(m.gaps)
        pairs[b] += len(m.gaps)
    names = profile_names.names_for(session, set(pairs)) if pairs else {}

    def name(fp: str) -> str:
        if fp == SQM_OFF_FINGERPRINT:
            return "SQM off"
        return names[fp] if fp in names else fp[:8]

    beat: dict[str, list[str]] = defaultdict(list)
    lost: dict[str, list[str]] = defaultdict(list)
    calls: dict[frozenset[str], str | None] = {}  # who won, None while unsettled
    for (a, b), m in matches.items():
        call = lab._clear(m.gaps, 1)
        won = {"a": a, "b": b, "unclear": None}[call]
        calls[frozenset((a, b))] = won
        if won is not None:
            loser = b if won == a else a
            beat[won].append(name(loser))
            lost[loser].append(name(won))

    ranked = _ranked(matches, enough)
    held = {k: m for k, m in matches.items() if k[0] in ranked and k[1] in ranked}
    place = _places({k: (m.gap, len(m.gaps)) for k, m in held.items()}, ranked) if ranked else {}
    order = sorted(ranked, key=lambda fp: (place[fp], fp))
    apart = {m: _places({k: (median(x.apart[m]), len(x.gaps)) for k, x in held.items()}, ranked)
             for m in rule} if ranked else {}
    timed = rule[0] in MULTIPLIED

    rows: list[RankRow] = []
    for i, fp in enumerate(order):
        best = order[0]
        met = frozenset((fp, best))
        behind = place[fp] - place[best]
        rows.append(RankRow(
            fingerprint=fp, name=name(fp), sqm_off=fp == SQM_OFF_FINGERPRINT, place=i + 1, pairs=pairs[fp],
            behind_pct=round(100 * (exp(behind / 100) - 1) if timed else behind, 1),
            behind=[Behind(measure=m, gap=round(apart[m][fp] - apart[m][best], 3)) for m in rule],
            against_best=None if fp == best or met not in calls else
            "unsettled" if calls[met] is None else "wins" if calls[met] == fp else "loses",
            against_best_pairs=len(matches[min(met), max(met)].gaps) if len(met) == 2 and met in calls else 0,
            beat=sorted(beat[fp]), lost_to=sorted(lost[fp])))
    for fp in sorted(set(pairs) - set(ranked), key=lambda fp: (-pairs[fp], name(fp))):
        short = pairs[fp] < enough
        rows.append(RankRow(
            fingerprint=fp, name=name(fp), sqm_off=fp == SQM_OFF_FINGERPRINT, pairs=pairs[fp],
            beat=sorted(beat[fp]), lost_to=sorted(lost[fp]), waiting="few_pairs" if short else "never_met",
            pairs_needed=enough - pairs[fp] if short else 0))
    return Ranking(
        measures=rule, label=label(rule), decides_by=list(grade_rule.current(session)), days=days, condition=condition,
        options=[RankOption(measure=m, label=_name(m), unit=_UNITS[m] if m in _UNITS else "ms",
                            combines=m in MULTIPLIED) for m in offered()],
        pairs=sum(len(m.gaps) for m in matches.values()), pairs_to_rank=enough, rows=rows)


__all__ = ["DEFAULT_RULE", "RuleRefused", "offered", "ranking"]
