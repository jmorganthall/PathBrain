"""Smoothness read from what was on screen: pure functions over the recorded visual fill.

The fill (``domain.lab.VisualFill``) is a step curve: at each time, the share of the final view
already in its final place. Both measures are in ms, lower is smoother, and a load that is slower
throughout scores higher (the delivery cadence, `smoothness`, can't tell).

They start at first paint, so a late start is first paint's to report, and stop once the view is
``FILLED`` complete. Running to the last change instead lets a late trifle decide the number; people
call a page loaded at about 90% (arXiv 2004.04208), and Speed Index matched people's choices far
better with an earlier end (arXiv 1704.01220).
"""
from __future__ import annotations

from typing import Optional

from ..domain.lab import Fill, LabRecord

#: The share of the final view at which a page counts as filled.
FILLED = 0.9
#: Seen less often than this on average, a load's fill isn't read: a freeze could be off by as much.
MOST_BETWEEN_MS = 500.0


def after_first_paint(rec: LabRecord) -> Optional[Fill]:
    """One load's fill, or None when it can't be judged: no fill or first paint was recorded, or
    the watching stopped (a click, a scroll, the 10 s limit) before the page had finished loading,
    so the last sample isn't the finished view, or the page was seen too seldom to tell."""
    fill, start, loaded = rec.fill, rec.fcp_ms, rec.load_event_ms
    if fill is None or start is None or loaded is None or not fill.samples or fill.end_ms < loaded:
        return None
    if fill.end_ms - start > MOST_BETWEEN_MS * fill.taken:
        return None
    share, at, wait, freeze, moved = 0.0, start, 0.0, 0.0, start
    for t, now in fill.samples:
        now = min(1.0, now / FILLED)
        if t > start:
            wait += (1.0 - share) * (t - at)
            at = t
            if now != share:
                freeze, moved = max(freeze, t - moved), t
        share = now
        if share == 1.0:
            break
    return Fill(round(wait, 1), round(freeze, 1))


def wait_after_first_paint(rec: LabRecord) -> Optional[float]:
    got = after_first_paint(rec)
    return None if got is None else got.wait


def longest_freeze(rec: LabRecord) -> Optional[float]:
    got = after_first_paint(rec)
    return None if got is None else got.freeze
