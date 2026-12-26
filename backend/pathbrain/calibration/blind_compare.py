"""Which smoothness measure matches what a person felt?

Each blind rating (``perception_ratings``) says whether the second stretch of browsing felt
better, the same or worse than the first. The extension recorded the page loads in both. So
every candidate measure can be asked the same question: which stretch looks smoother? This
counts how often each one gives the person's answer.

* Only sites loaded in both stretches count, each compared with itself, so a stretch isn't
  called rougher for having visited a heavier site.
* "Felt the same" ratings are reported, not scored: they say nothing about direction.
* With this many candidates one will look good by luck, so the chance of a lopsided score is
  corrected for how many were tried (Holm), and a measure leads only when it clears that bar.
* FCP and LCP are in the list too. If they match the ratings as well as every smoothness
  measure does, smoothness isn't telling us anything they don't.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from math import comb, sqrt
from statistics import mean, median

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.blind import BlindComparison, MeasureAgreement
from ..domain.lab import LabRecord, Readings
from ..interpret.page_measures import MEASURES, page_measures
from ..interpret.smoothness import PERCEIVED_DEFAULTS
from ..logging_config import get_logger
from ..models import FieldRecord, PerceptionRating

log = get_logger("blind_compare")

#: No measure is called a match on fewer comparable pairs than this.
MIN_PAIRS = 20
ALPHA = 0.05

#: One rated pair: did the person prefer the second stretch, and the loads in each.
Pair = tuple[bool, list[LabRecord], list[LabRecord]]


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _coin_flip_p(k: int, n: int) -> float:
    """Two-sided exact chance of a split at least as lopsided as ``k`` of ``n`` by coin flips."""
    tail = sum(comb(n, i) for i in range(max(k, n - k), n + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, mid - half), min(1.0, mid + half)


def _by_host(loads: list[LabRecord], stall_weight: float) -> Mapping[str, Readings]:
    """host -> measure -> median over that host's loads."""
    values: dict[str, dict[str, list[float]]] = {}
    for rec in loads:
        host = values.setdefault(rec.host, {})
        for m, v in page_measures(rec, stall_weight=stall_weight).items():
            host.setdefault(m, []).append(v)
    return {h: {m: median(v) for m, v in ms.items()} for h, ms in values.items()}


def leans(first: list[LabRecord], second: list[LabRecord], *,
          stall_weight: float = PERCEIVED_DEFAULTS["w_unoccupied"]) -> Readings:
    """For each measure, how the second stretch compares: below 0 it reads as smoother, above
    0 as rougher. The average over shared sites of the gap as a share of the site's own level."""
    a, b = _by_host(first, stall_weight), _by_host(second, stall_weight)
    gaps: dict[str, list[float]] = {}
    for host in a.keys() & b.keys():
        for m in a[host].keys() & b[host].keys():
            x, y = a[host][m], b[host][m]
            gaps.setdefault(m, []).append(0.0 if x == y else (y - x) / ((abs(x) + abs(y)) / 2))
    return {m: mean(v) for m, v in gaps.items()}


def compare(pairs: list[Pair], *, felt_the_same: int = 0) -> BlindComparison:
    """Score every measure against the pairs that were rated better or worse."""
    # measure -> pair index -> did it pick the person's side
    right: dict[str, dict[int, bool]] = {m: {} for m in MEASURES}
    level = dict.fromkeys(MEASURES, 0)
    usable = 0
    for i, (second_better, first, second) in enumerate(pairs):
        lean = leans(first, second)
        usable += bool(lean)
        for m, v in lean.items():
            if v == 0:
                level[m] += 1
            else:
                right[m][i] = (v < 0) == second_better
    rows: list[MeasureAgreement] = []
    for m, (label, family) in MEASURES.items():
        n, k = len(right[m]), sum(right[m].values())
        row = MeasureAgreement(measure=m, label=label, family=family, pairs=n, agreed=k, level=level[m])
        if n:
            row.agreement = round(k / n, 4)
            row.low, row.high = (round(x, 4) for x in _wilson(k, n))
        rows.append(row)
    # Holm: the smallest p faces the hardest bar, and corrected values never go back down.
    tested = sorted((r for r in rows if r.pairs), key=lambda r: _coin_flip_p(r.agreed, r.pairs))
    floor = 0.0
    for rank, r in enumerate(tested):
        floor = max(floor, min(1.0, _coin_flip_p(r.agreed, r.pairs) * (len(tested) - rank)))
        r.p_adjusted = round(floor, 4)
    rows.sort(key=lambda r: (r.agreement is not None, r.agreement or 0.0, r.pairs), reverse=True)

    out = BlindComparison(
        ratings=len(pairs) + felt_the_same, felt_the_same=felt_the_same, usable=usable,
        without_recordings=len(pairs) - usable, min_pairs=MIN_PAIRS, status="not_enough_ratings",
        summary="", measures=rows)
    if usable < MIN_PAIRS:
        out.summary = (f"{usable} of {MIN_PAIRS} comparable pairs so far. Keep rating before trusting "
                       "any order below.")
        return out
    passed = [r for r in rows if r.pairs >= MIN_PAIRS and r.agreement is not None and r.agreement > 0.5
              and r.p_adjusted is not None and r.p_adjusted < ALPHA]
    if not passed:
        out.status = "no_measure_matches"
        out.summary = (f"After {usable} comparable pairs, no measure matches the ratings better than "
                       "guessing would.")
        return out
    leader = passed[0]
    out.status, out.leader = "leader", leader.measure
    for r in rows:
        if r.measure == leader.measure or not r.pairs:
            continue
        shared = right[leader.measure].keys() & right[r.measure].keys()
        ahead = sum(right[leader.measure][i] and not right[r.measure][i] for i in shared)
        behind = sum(right[r.measure][i] and not right[leader.measure][i] for i in shared)
        if _coin_flip_p(ahead, ahead + behind) >= ALPHA:
            out.tied_with_leader.append(r.measure)
    out.summary = (f"{leader.label} matches best: it picked the side that felt better in "
                   f"{leader.agreed} of {leader.pairs} pairs.")
    if out.tied_with_leader:
        out.summary += f" {len(out.tied_with_leader)} other measure(s) can't be told apart from it yet."
    return out


def rated_pairs(session: Session) -> tuple[list[Pair], int]:
    """Every better/worse rating with the loads recorded in its two stretches, and how many
    ratings said "the same". A load belongs to the stretch it STARTED in: its record is only
    sent when the page is left, which can be well into the next one."""
    ratings = session.scalars(select(PerceptionRating).order_by(PerceptionRating.id)).all()
    if not ratings:
        return [], 0
    loads: list[tuple[datetime, LabRecord]] = []
    since = min(_utc(r.first_from) for r in ratings)
    until = max(_utc(r.second_to) for r in ratings)
    skipped = 0
    for raw in session.scalars(select(FieldRecord.record).where(FieldRecord.received_at >= since)):
        if "started_at" not in raw or raw["started_at"] is None:
            continue  # recorded by the extension before version 2
        try:
            rec = LabRecord.model_validate(raw)
            at = _utc(datetime.fromisoformat(raw["started_at"].replace("Z", "+00:00")))
        except (ValueError, AttributeError):
            skipped += 1
            continue
        if since <= at <= until and not rec.hidden_before_paint:
            loads.append((at, rec))
    if skipped:
        log.warning("Blind comparison: %d field record(s) could not be read", skipped)

    def within(start: datetime, end: datetime) -> list[LabRecord]:
        return [rec for at, rec in loads if _utc(start) <= at <= _utc(end)]

    pairs = [(r.rating == "better", within(r.first_from, r.first_to), within(r.second_from, r.second_to))
             for r in ratings if r.rating != "same"]
    return pairs, sum(r.rating == "same" for r in ratings)


def comparison(session: Session) -> BlindComparison:
    pairs, same = rated_pairs(session)
    return compare(pairs, felt_the_same=same)


def fit_stall_weight(pairs: list[Pair], ratios: list[float]) -> list[tuple[float, int, int]]:
    """``(ratio, agreed, pairs)`` for each stall weight ``perceived_time_ms`` could use."""
    out = []
    for ratio in ratios:
        calls = [(leans(first, second, stall_weight=ratio), better) for better, first, second in pairs]
        read = [(lean["perceived_time_ms"], better) for lean, better in calls
                if "perceived_time_ms" in lean and lean["perceived_time_ms"] != 0]
        out.append((ratio, sum((v < 0) == better for v, better in read), len(read)))
    return out
