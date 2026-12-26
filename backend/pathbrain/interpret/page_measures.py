"""Every candidate measure of one real page load, from the extension's record.

One list, so the check against blind ratings tries the same measures everywhere. The delivery
measures are the ones already used on the NAS browser (``smoothness.smoothness_metrics``), fed
from the record; the visual ones come from the recorded fill. All of them: lower is better.
"""
from __future__ import annotations

from ..domain.lab import LabRecord, Readings
from .smoothness import PERCEIVED_DEFAULTS, smoothness_metrics
from .visual_fill import fill_measures

#: key -> (label, family).
MEASURES: dict[str, tuple[str, str]] = {
    "visual_index": ("Average wait for the view", "visual"),
    "visual_wait_after_first": ("Wait after first content", "visual"),
    "visual_longest_pause": ("Longest visible pause", "visual"),
    "visual_biggest_jump": ("Biggest visible jump", "visual"),
    "cadence_cov": ("Delivery cadence", "delivery"),
    "delivery_gini": ("Delivery evenness", "delivery"),
    "jank_fraction": ("Share of load stalled", "delivery"),
    "worst_void_fraction": ("Worst gap, share of load", "delivery"),
    "longest_stall_ms": ("Longest gap", "delivery"),
    "total_stall_ms": ("Gaps beyond usual pace", "delivery"),
    "stall_time_ms": ("Time in long gaps", "delivery"),
    "stall_energy_ms": ("Gap energy", "delivery"),
    "network_stall_all_ms": ("Network gaps", "delivery"),
    "byte_earliness_ms": ("Average wait for bytes", "delivery"),
    "perceived_time_ms": ("Perceived time", "delivery"),
    "fcp_ms": ("First paint (FCP)", "speed"),
    "lcp_ms": ("Largest paint (LCP)", "speed"),
    "cls": ("Layout shift", "stability"),
    "blocking_ms": ("Blocking time", "stability"),
}


def page_measures(rec: LabRecord, *, stall_weight: float = PERCEIVED_DEFAULTS["w_unoccupied"]) -> Readings:
    """What this load says on each measure. One it can't say is absent, never 0."""
    found: dict[str, float | None] = {"fcp_ms": rec.fcp_ms, "lcp_ms": rec.lcp_ms, "cls": rec.cls}
    if rec.long_tasks is not None:
        found["blocking_ms"] = rec.long_tasks.blocking_ms
    found.update(fill_measures(rec.fill, rec.load_event_ms))
    # A cut-short resource list has gaps the page didn't, and without the load event there is
    # no telling the load from what trickled in after it.
    if rec.resources is not None and not rec.resources.dropped and rec.load_event_ms is not None:
        found.update(smoothness_metrics(
            {"responseStart": rec.ttfb_ms, "responseEnd": rec.response_end_ms, "loadEventEnd": rec.load_event_ms},
            [{"responseEnd": end, "transferSize": size} for end, size in rec.resources.items],
            {"fcp": rec.fcp_ms, "lcp": rec.lcp_ms},
            {"source": "longtask" if rec.task_times is not None else None,
             "entries": [{"startTime": s, "duration": d} for s, d in rec.task_times or []]},
            perceived_params={"w_unoccupied": stall_weight},
        ))
    return {k: float(v) for k, v in found.items() if k in MEASURES and v is not None}
