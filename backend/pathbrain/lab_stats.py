"""The statistics that say when back-to-back pairs show a real difference.

Each function takes the per-pair gaps between two profiles, positive where the first was
better. The signed-rank test counts how many pairs favour a side and how large they are next
to the others, so one wild page load can't decide a match. Its limits are fixed here, for the
lab alone: the old race keeps its own in the methodology and shares only the arithmetic
(`signed_rank_p`), so it can be retired without touching how the lab judges.
"""
from __future__ import annotations

import math
from typing import Literal

#: How often two equal profiles may be called different, over a whole match.
ALPHA = 0.05
#: Pairs before the test can say anything. Below it no result could be clear at any sane limit.
MIN_PAIRS = 4
#: Up to this many pairs without equal gaps the chance is counted exactly, above it approximated.
EXACT_MAX_PAIRS = 25


def _rank_sum_counts(n: int) -> list[int]:
    """How many ways each rank sum can come about with ``n`` pairs, when neither side is better."""
    total = n * (n + 1) // 2
    counts = [0] * (total + 1)
    counts[0] = 1
    for rank in range(1, n + 1):
        for w in range(total, rank - 1, -1):
            counts[w] += counts[w - rank]
    return counts


def signed_rank_p(gaps: list[float], direction: int = 1, *, min_pairs: int = MIN_PAIRS,
                  exact_max_pairs: int = EXACT_MAX_PAIRS) -> float:
    """The chance of gaps this far towards ``direction`` (+1: the first side is better) if the two
    were equal. Pairs with no gap are left out. Under ``min_pairs`` it is 1.0, which means the test
    can't speak yet, not that there is no difference."""
    d = [x * direction for x in gaps if x != 0]
    n = len(d)
    if n < min_pairs:
        return 1.0
    order = sorted(range(n), key=lambda i: abs(d[i]))
    ranks = [0.0] * n
    i = 0
    while i < n:  # equal gaps share the average of their ranks
        j = i
        while j + 1 < n and abs(d[order[j + 1]]) == abs(d[order[i]]):
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    w_pos = sum(r for r, x in zip(ranks, d) if x > 0)

    if n <= exact_max_pairs and all(r.is_integer() for r in ranks):
        counts = _rank_sum_counts(n)
        return sum(c for w, c in enumerate(counts) if w >= w_pos) / sum(counts)

    mean = n * (n + 1) / 4
    var = n * (n + 1) * (2 * n + 1) / 24
    return 0.5 * math.erfc((w_pos - mean - 0.5) / math.sqrt(var) / math.sqrt(2))


def peek_penalty(looks: int) -> float:
    """What the limit is divided by when a match is looked at after every pair: looking often finds
    a "clear" result by luck. Fitted by simulation for 6 to 36 looks at two equal sides."""
    return max(2.0, 3.32 * math.log(max(looks, 2)) - 2.97)


def clear_side(gaps: list[float], questions: int) -> Literal["a", "b", "unclear"]:
    """Who is clearly better over these pairs.

    `ALPHA` is shared between the looks taken so far, the ``questions`` asked of the same pairs and
    the two sides either could favour. Simulated on equal profiles, looked at after every pair up
    to 40, three questions name a false winner about 1 time in 20."""
    limit = ALPHA / peek_penalty(max(1, len(gaps) - MIN_PAIRS)) / (2 * questions)
    if signed_rank_p(gaps, 1) <= limit:
        return "a"
    return "b" if signed_rank_p(gaps, -1) <= limit else "unclear"


def enough_pairs(questions: int) -> int:
    """The fewest pairs that could settle anything: a clean sweep of this many is clear."""
    return next(n for n in range(1, 100) if clear_side([float(i + 1) for i in range(n)], questions) == "a")


__all__ = ["clear_side", "enough_pairs", "peek_penalty", "signed_rank_p"]
