"""Smoothness read from what was on screen: pure functions over the recorded visual fill.

The fill (``domain.lab.VisualFill``) is a step curve: at each time, the share of the final view
already in its final place. Everything here is a candidate measure, checked against blind
ratings (``calibration.blind_compare``); none of them is in the crown. Lower is smoother.
"""
from __future__ import annotations

from ..domain.lab import Readings, VisualFill


def fill_measures(fill: VisualFill | None, load_event_ms: float | None) -> Readings:
    """The visual measures of one load, or ``{}`` when it can't be judged: no fill recorded, or
    the watching stopped (a click, a scroll, leaving) before the page had finished loading, so
    the last sample isn't the finished view."""
    if fill is None or load_event_ms is None or not fill.samples or fill.end_ms < load_event_ms:
        return {}
    curve = fill.samples
    steps = [(t, share, following[0]) for (t, share), following in zip(curve, curve[1:])]
    missing = [(1.0 - share) * (until - t) for t, share, until in steps]
    out = {"visual_index": round(curve[0][0] + sum(missing), 1)}
    first = next((i for i, (_t, share) in enumerate(curve) if share > 0), None)
    if first is None:
        return out
    # From the first visible content on: how it filled, apart from how soon it began.
    out["visual_wait_after_first"] = round(sum(missing[first:]), 1)
    after = curve[first:]
    changes = [after[0][0]] + [t for (_, was), (t, now) in zip(after, after[1:]) if now != was]
    out["visual_longest_pause"] = round(max((b - a for a, b in zip(changes, changes[1:])), default=0.0), 1)
    out["visual_biggest_jump"] = round(
        max((now - was for (_, was), (_, now) in zip(after, after[1:])), default=0.0), 4)
    return out
