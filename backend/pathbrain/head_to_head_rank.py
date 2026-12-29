"""Rank profiles by any measure, from the back-to-back pairs already stored.

A grading rule is only a way of reading the record. The PC's page loads are stored raw and so is
which tests were run as a pair (`lab_pairs`), so ranking by FCP today and by
LCP x FCP tomorrow needs no new test and changes nothing stored.

One pair gives one gap per measure: how much slower one side was on each site, then the median over
the sites. Several measures are multiplied, so the rule's gap is the mean of its measures' gaps (the
root of the product), which keeps its size readable. A matchup's gap is the median of its pairs.

:func:`scale` puts every profile on one scale: if A is 5% faster than B and B 3% faster than C, A is
about 8% faster than C. Every pair counts, light tests too. A pair's two halves ran minutes apart, so
a profile tested mostly in slow hours isn't pushed back for it. A profile is trusted more the more
pairs it has (`PULL`), and no pair pulls harder than `MOST` allows, so one lucky test doesn't win. **Whoever is in front is the winner**, by any
margin (`verdict`), and the table and the charts show the same places (`Placed.at`), so they can't
disagree. A person looking at another rule here moves nothing (`grade_rule`).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime
from math import exp, log, sqrt
from statistics import mean, median

from sqlalchemy.orm import Session

from . import grade_rule, lab, lab_pairs, profile_names
from .domain.head_to_head_rank import (MULTIPLIED, Behind, MetPair, PairAlone, PairRead, PlacedPairs, Ranking, RankMeasure,
                                      RankOption, RankRow, RuleMatch, SiteValues)
from .domain.lab import SLOW_PAINTS, WindowReading
from .domain.night import Placed
from .lab_loads import _UNITS
from .settings_profile import SQM_OFF_FINGERPRINT

#: Short names. Any other measure goes by the lab's own words for it (`lab.METRIC_WORDS`).
_SHORT: dict[RankMeasure, str] = {
    "first_paint": "FCP", "largest_paint": "LCP", "first_paint_slowest": "Slowest FCP",
    "largest_paint_slowest": "Slowest LCP"}
DEFAULT_RULE: tuple[RankMeasure, ...] = ("first_paint", "largest_paint")
#: Every profile is placed as if it also had this many pairs that put it in the middle. With few pairs
#: of its own it stays near the middle; with many, its own results decide.
PULL = 16.0
#: What a light test's pair weighs against a head-to-head's. A light test is compared with the one before
#: it and the one after, so at a half each test counts once.
LIGHT_WEIGHT = 0.5
#: No pair pulls harder than this many times the usual gap. Every pair counts, but one page that stalled
#: for seconds can't carry a profile past the others by itself.
MOST = 4.0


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
    return out if all(v > 0 for m, v in out.items() if m in MULTIPLIED) else None  # no real load takes 0 ms


def _gap(m: RankMeasure, a: float, b: float) -> float:
    """How much slower b was, in percent. For times, 100 x the log of the ratio, so gaps add up along a
    chain of profiles and a product's gap is the mean of its measures' gaps."""
    return 100 * log(b / a) if m in MULTIPLIED else lab._gap_pct(a, b)


def rule_match(pairs: list[tuple[WindowReading, WindowReading]], rule: Sequence[RankMeasure]) -> RuleMatch:
    out = RuleMatch()
    for wa, wb in pairs:
        both = [(va, vb) for site in set(wa.sites) & set(wb.sites)
                if (va := _values(wa, site, rule)) is not None and (vb := _values(wb, site, rule)) is not None]
        if not both:
            continue
        slower = {m: lab._over_sites([_gap(m, va[m], vb[m]) for va, vb in both]) or 0.0 for m in rule}
        out.met.append(MetPair(runs=(wa.window_id, wb.window_id), slower=slower, apart={
            m: lab._over_sites([vb[m] - va[m] for va, vb in both]) or 0.0 for m in rule}))
    return out


def _solve(links: Sequence[Mapping[int, float]], own: Sequence[float], want: Sequence[float]) -> list[float]:
    """The numbers x with ``own[i] * x[i] - sum(links[i][j] * x[j]) == want[i]``, by conjugate gradients.
    `PULL` keeps every ``own`` well above its links, so a few dozen rounds are enough for any field."""
    x = [0.0] * len(own)
    left = list(want)
    step = [r / d for r, d in zip(left, own)]
    size = first = sum(r * s for r, s in zip(left, step))
    for _ in range(10 * len(own)):
        if size <= first * 1e-24:
            break
        moved = [d * s - sum(w * step[j] for j, w in near.items()) for d, s, near in zip(own, step, links)]
        far = size / sum(s * m for s, m in zip(step, moved))
        x = [v + far * s for v, s in zip(x, step)]
        left = [r - far * m for r, m in zip(left, moved)]
        near_by = [r / d for r, d in zip(left, own)]
        before, size = size, sum(r * n for r, n in zip(left, near_by))
        step = [n + size / before * s for n, s in zip(near_by, step)]
    return x


class _System:
    """Every pair as one weighted least-squares problem, each profile also pulled to the middle."""

    def __init__(self, pairs: Sequence[tuple[str, str, float, MetPair]]):
        self.pairs = pairs
        self.at = {fp: i for i, fp in enumerate(sorted({fp for a, b, _w, _p in pairs for fp in (a, b)}))}
        self.links: list[dict[int, float]] = [defaultdict(float) for _ in self.at]
        self.own = [PULL] * len(self.at)
        for a, b, weight, _pair in pairs:
            i, j = self.at[a], self.at[b]
            self.links[i][j] += weight
            self.links[j][i] += weight
            self.own[i] += weight
            self.own[j] += weight

    def places(self, gap: Callable[[MetPair], float]) -> Mapping[str, float]:
        """Per profile (below 0: better than the middle), the numbers that fit the pairs' gaps best."""
        want = [0.0] * len(self.at)
        gaps = [gap(pair) for _a, _b, _w, pair in self.pairs]
        most = MOST * median([abs(g) for g in gaps if g] or [0.0])
        for (a, b, weight, _pair), g in zip(self.pairs, gaps):
            pull = weight * max(-most, min(most, g))
            want[self.at[a]] -= pull
            want[self.at[b]] += pull
        found = _solve(self.links, self.own, want)
        return {fp: found[i] for fp, i in self.at.items()}

    def unsure(self, score: Mapping[str, float], who: Collection[str]) -> Mapping[str, float]:
        """For ``who``, the standard error of its place, from how far pairs land from the scale."""
        noise = sqrt(sum(w * (p.gap - score[b] + score[a]) ** 2 for a, b, w, p in self.pairs) / len(self.pairs))
        return {fp: noise * sqrt(_solve(self.links, self.own, [float(j == i) for j in range(len(self.at))])[i])
                for fp in who for i in (self.at[fp],)}


def _read_pair(x: WindowReading, y: WindowReading, rule: Sequence[RankMeasure]) -> PairRead:
    a, b = (x, y) if x.fingerprint < y.fingerprint else (y, x)
    met = rule_match([(a, b)], rule).met
    return PairRead((a.fingerprint, b.fingerprint), x.condition, met[0] if met else None, {
        w.window_id: {site: found for site in w.sites if (found := _values(w, site, rule)) is not None} for w in (a, b)})


def _usual(tests: Sequence[SiteValues], rule: Sequence[RankMeasure]) -> Mapping[RankMeasure, float]:
    """What a page load usually takes: each site's median, averaged over the sites most tests loaded."""
    seen: dict[RankMeasure, dict[str, list[float]]] = {m: defaultdict(list) for m in rule}
    for by_site in tests:
        for site, values in by_site.items():
            for m in rule:
                seen[m][site].append(values[m])
    return {m: mean(median(v) for v in by_site.values() if 2 * len(v) >= max(map(len, by_site.values())))
            for m, by_site in seen.items()}


def _read(session: Session, rule: Sequence[RankMeasure], days: int | None, condition: str | None, now: datetime | None,
          ) -> tuple[dict[tuple[str, str], RuleMatch], list[tuple[str, str, float, MetPair]], list[SiteValues]]:
    """The head-to-heads, every pair with its weight, and the tests behind them."""
    days = grade_rule.look_back(session) if days is None else days
    duels: dict[tuple[str, str], RuleMatch] = {}
    pairs: list[tuple[str, str, float, MetPair]] = []
    tests: dict[int, SiteValues] = {}
    for why, weight in ((lab_pairs.JUDGED_WHY, 1.0), (("first_look",), LIGHT_WEIGHT)):
        matches: dict[tuple[str, str], list[PairRead]] = defaultdict(list)
        for one in lab_pairs.from_each(session, tuple(rule), lambda x, y: _read_pair(x, y, rule), days=days, why=why, now=now):
            if one.condition == condition:
                matches[one.match].append(one)
        for key, met_in in sorted(matches.items()):
            found = RuleMatch(met=[one.met for one in met_in if one.met is not None])
            if not found.met:
                continue
            if weight == 1.0:
                duels[key] = found
            pairs += [(*key, weight, p) for p in found.met]
            for one in met_in:
                tests |= one.tests
    return duels, pairs, list(tests.values())


def scale(session: Session, measures: Sequence[RankMeasure] = (), *, days: int | None = None,
          condition: str | None = lab.CROWN_CONDITION, now: datetime | None = None,
          ) -> tuple[Mapping[tuple[str, str], RuleMatch], list[Placed]]:
    """The head-to-heads under a rule, and every profile's place from all pairs of the last ``days``
    (0: ever; None: the look-back in force), the one in front first. No ``measures``: the standard rule."""
    rule = tuple(measures) or DEFAULT_RULE
    duels, pairs, tests = _read(session, rule, days, condition, now)
    return duels, _placed(_System(pairs), rule, _usual(tests, rule), duels) if pairs else []


def _placed(system: _System, rule: Sequence[RankMeasure], usual: Mapping[RankMeasure, float],
            duels: Mapping[tuple[str, str], RuleMatch]) -> list[Placed]:
    pct = {m: system.places(lambda p, m=m: p.slower[m]) for m in rule}
    behind = {m: {fp: usual[m] * (exp(v / 100) - 1) for fp, v in pct[m].items()} if m in MULTIPLIED
              else system.places(lambda p, m=m: p.apart[m]) for m in rule}
    pairs: Counter[str] = Counter(fp for a, b, _w, _p in system.pairs for fp in (a, b))
    played: Counter[str] = Counter()
    for (a, b), match in duels.items():
        played.update({a: len(match.met), b: len(match.met)})
    return sorted((Placed(fingerprint=fp, behind_pct=mean(pct[m][fp] for m in rule), pct={m: pct[m][fp] for m in rule},
                          pairs=pairs[fp], duels=played[fp], behind={m: behind[m][fp] for m in rule},
                          at={m: usual[m] + behind[m][fp] for m in rule}) for fp in system.at),
                  key=lambda p: (p.behind_pct, p.fingerprint))


def each_pair(session: Session, measures: Sequence[RankMeasure] = (), *, days: int | None = None,
              condition: str | None = lab.CROWN_CONDITION, now: datetime | None = None, first: int | None = None) -> list[PlacedPairs]:
    """`scale`'s profiles (the ``first`` few of them, or all), each with how sure its place is and where every one of its pairs alone would
    put it: the other profile's place plus the gap measured. This is how much its tests vary, with the
    hour they ran in taken out."""
    rule = tuple(measures) or DEFAULT_RULE
    duels, pairs, tests = _read(session, rule, days, condition, now)
    if not pairs:
        return []
    system, usual = _System(pairs), _usual(tests, rule)
    placed = _placed(system, rule, usual, duels)
    by = {p.fingerprint: p for p in placed}
    unsure = system.unsure({fp: p.behind_pct for fp, p in by.items()}, [p.fingerprint for p in placed[:first]])
    alone: dict[str, list[PairAlone]] = defaultdict(list)
    for a, b, weight, pair in pairs:
        for i, (fp, other, sign) in enumerate(((a, b, -1), (b, a, 1))):
            pct = {m: by[other].pct[m] + sign * pair.slower[m] for m in rule}
            alone[fp].append(PairAlone(run_id=pair.runs[i], against=other, light=weight != 1.0, behind_pct=mean(pct.values()), at={
                m: usual[m] * exp(pct[m] / 100) if m in MULTIPLIED else by[other].at[m] + sign * pair.apart[m] for m in rule}))
    return [PlacedPairs(place=i, profile=p, unsure_pct=unsure[p.fingerprint], pairs=alone[p.fingerprint])
            for i, p in enumerate(placed[:first], 1)]


def percent(gap: float, rule: Sequence[RankMeasure]) -> float:
    """A distance on the scale, as an ordinary percentage."""
    return 100 * (exp(gap / 100) - 1) if rule[0] in MULTIPLIED else gap


def ranking(session: Session, measures: Collection[RankMeasure] = DEFAULT_RULE, *, days: int | None = None,
            condition: str | None = lab.CROWN_CONDITION, now: datetime | None = None) -> Ranking:
    """Every profile a PC compared in the last ``days`` (0: ever; None: the look-back
    in force) under one load ``condition``, in the order of `scale` by ``measures`` (several: multiplied)."""
    rule = checked(measures)
    in_force = grade_rule.in_force(session)
    days = in_force.days if days is None else days
    matches, placed = scale(session, rule, days=days, condition=condition, now=now)
    names = profile_names.names_for(session, {p.fingerprint for p in placed}) if placed else {}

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
    for i, p in enumerate(placed):
        best, fp = placed[0], p.fingerprint
        key = (min(fp, best.fingerprint), max(fp, best.fingerprint))
        own = matches[key] if key in matches else None
        ahead = 0.0 if own is None else own.gap if key[0] == fp else -own.gap
        rows.append(RankRow(
            fingerprint=fp, name=name(fp), sqm_off=fp == SQM_OFF_FINGERPRINT, place=i + 1, pairs=p.pairs, duels=p.duels,
            behind_pct=round(percent(p.behind_pct - best.behind_pct, rule), 2),
            behind=[Behind(measure=m, gap=round(p.behind[m] - best.behind[m], 3)) for m in rule],
            against_best=None if own is None else "wins" if ahead > 0 else "loses" if ahead < 0 else "even",
            against_best_pairs=len(own.met) if own is not None else 0,
            beat=sorted(beat[fp]), lost_to=sorted(lost[fp])))
    return Ranking(
        measures=rule, label=label(rule), decides_by=in_force.measures, decides_days=in_force.days, days=days, condition=condition,
        options=[RankOption(measure=m, label=_name(m), unit=_UNITS[m] if m in _UNITS else "ms",
                            combines=m in MULTIPLIED) for m in offered()],
        pairs=sum(len(m.met) for m in matches.values()), rows=rows)


__all__ = ["DEFAULT_RULE", "LIGHT_WEIGHT", "MOST", "PULL", "RuleRefused", "each_pair", "offered", "percent", "ranking", "scale"]
