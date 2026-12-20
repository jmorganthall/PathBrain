"""Methodology snapshots — how raw becomes a score, frozen and versioned.

A methodology is the immutable bundle of *derivation* (raw → metric scalars) and
*rubric* (metric scalars → axis scores). This module builds a self-contained
``definition`` from the live registry + effective config and persists it once per
version, so every score can be read/reproduced under the exact interpretation that
was in play (see ``docs/methodology.md``). Methodologies are append-only: a weight,
threshold, or metric change is published as a new version, never an edit.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
import hashlib
import json
from datetime import datetime, timezone
from math import sqrt

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, aliased

from . import metrics as metrics_mod
from .domain import judgement as judgement_shape
from .domain.judgement import Judgement, SpeedBudget
from .config_store import get_config, save_config
from .database import session_scope
from .interpret import DERIVATION_VERSION
from .logging_config import get_logger
from .metrics import COMPLETION, SOPS, has_latest_metrics, latest_metric_keys
from .models import Methodology, Run, Score, ScoreResult

log = get_logger("methodology")

# Display metadata for each score axis (display-only metrics carry axis=None).
AXIS_META: dict[str, dict] = {
    SOPS: {"label": "SOPS", "role": "headline"},
    COMPLETION: {"label": "Completion", "role": "secondary"},
}

# ── Methodology registry ─────────────────────────────────────────────────────
# Published methodology versions, declared explicitly (append-only). A version
# names its axes and assigns each metric an axis + weight + thresholds; metric
# *metadata* (plugin/source_key/unit/label/description) comes from metrics.py, so a
# version is just the rubric, not a re-statement of the catalog. Publishing a new
# weight/threshold/metric = a new entry here. Weights are relative within an axis
# (the engine normalizes them), so each axis can sum to whatever is readable.

SPEED, SMOOTHNESS, STABILITY = "speed", "smoothness", "stability"
# v4 splits the old blended "Speed" into Responsiveness (time-to-first) and a
# redefined Speed (time-to-last + interactive).
RESPONSIVENESS = "responsiveness"

# The version new runs are scored under (the "published now" methodology).
CURRENT_METHODOLOGY = "speed-smoothness-v17"


def corner_score(values: list[float]) -> float | None:
    """0–100 'closeness to the perfect corner' over the present 0–100 values: 100 at
    all-100, 0 at all-0. Normalized by √k so the scale is independent of how many
    dimensions were present (a 2-corner and a 3-corner are comparable). This is an
    *intersection* — one weak dimension pulls the result down and can't be averaged
    away. Returns None for an empty list. The single corner primitive shared by the
    methodology's first-class Overall and the settings/crown layer."""
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    dist = sqrt(sum((100.0 - v) ** 2 for v in vals))
    return round(100.0 - dist / sqrt(len(vals)), 1)


def weighted_score(pairs: list[tuple[float, float]]) -> float | None:
    """0–100 **weighted average** over ``(value, weight)`` pairs (present values only).

    The magnitude-aware alternative to ``corner_score``: unlike the corner (an intersection where
    one weak dimension can't be averaged away), this lets a strong dimension compensate a weaker
    one — "good on balance", weighted by importance. Returns None when nothing is present or all
    weights are 0."""
    present = [(v, w) for v, w in pairs if v is not None and w]
    den = sum(w for _, w in present)
    if not present or den <= 0:
        return None
    # Full precision, deliberately: this is the number the crown is the argmax of, and the
    # gaps between the top profiles on a fast link are 0.1–0.3 points. Rounded to one
    # decimal here, two profiles 0.05 apart read as an exact tie and the crown went to
    # whichever had more iterations — a verdict decided by rounding and by sample size
    # rather than by the measurement. Rounding is for serialization, at the edge.
    return sum(v * w for v, w in present) / den

# Shared axis layout + per-metric rubric for the speed/smoothness family.
_SS_AXES = [
    {"key": SPEED, "label": "Speed", "role": "headline"},
    {"key": SMOOTHNESS, "label": "Smoothness", "role": "headline"},
    {"key": STABILITY, "label": "Stability & Interactivity", "role": "secondary"},
    {"key": COMPLETION, "label": "Completion", "role": "secondary"},
]


def _ss_assignments(perceived_threshold: dict) -> dict:
    return {
        # Speed — when content arrives.
        "ttfb": {"axis": SPEED, "weight": 15, "best": 800.0, "worst": 1800.0},
        "fcp": {"axis": SPEED, "weight": 25, "best": 1800.0, "worst": 3000.0},
        "lcp": {"axis": SPEED, "weight": 20, "best": 2500.0, "worst": 4000.0},
        "byte_earliness": {"axis": SPEED, "weight": 30, "best": 300.0, "worst": 5000.0},
        "render": {"axis": SPEED, "weight": 10, "best": 1000.0, "worst": 8000.0},
        # Smoothness — how steady delivery was (the reason this project exists).
        "longest_stall": {"axis": SMOOTHNESS, "weight": 40, "best": 50.0, "worst": 2000.0,
                          "required": True},
        "perceived_time": {"axis": SMOOTHNESS, "weight": 30, **perceived_threshold},
        "cadence_cov": {"axis": SMOOTHNESS, "weight": 15, "best": 0.5, "worst": 2.5},
        "delivery_gini": {"axis": SMOOTHNESS, "weight": 15, "best": 0.2, "worst": 0.7},
        # Stability & interactivity — kept off the speed/smoothness axes.
        "cls": {"axis": STABILITY, "weight": 50, "best": 0.1, "worst": 0.25},
        "inp": {"axis": STABILITY, "weight": 50, "best": 200.0, "worst": 500.0},
        # Completion — pure infrastructure timing.
        "dns": {"axis": COMPLETION, "weight": 10, "best": 10.0, "worst": 150.0},
        "tcp": {"axis": COMPLETION, "weight": 15, "best": 10.0, "worst": 250.0},
        "tls": {"axis": COMPLETION, "weight": 20, "best": 30.0, "worst": 500.0},
        "jitter": {"axis": COMPLETION, "weight": 5, "best": 1.0, "worst": 30.0},
        "packet_loss": {"axis": COMPLETION, "weight": 5, "best": 0.0, "worst": 2.5},
    }


# speed-smoothness-v3: same axis layout as v2, with thresholds re-anchored so a
# value "comfortably inside good" reads green on home-connection scales — tighter
# "best" anchors on the infra/connection metrics (DNS 1ms, TCP/TLS 5ms, jitter
# 0.5ms), the paint metrics (FCP best 300ms, LCP 800ms, TTFB 50ms, render 500ms),
# and the smoothness metrics (longest-stall best 25ms, perceived-time 300ms,
# cadence 0.20, evenness 0.10), plus CLS best at a pristine 0. Weights unchanged
# from v2. Derivation is unchanged (no formula change), so history re-grades
# straight from raw.
def _ss_v3_assignments() -> dict:
    return {
        # Completion — pure infrastructure timing.
        "dns": {"axis": COMPLETION, "weight": 10, "best": 1.0, "worst": 150.0},
        "tcp": {"axis": COMPLETION, "weight": 15, "best": 5.0, "worst": 250.0},
        "tls": {"axis": COMPLETION, "weight": 20, "best": 5.0, "worst": 500.0},
        "jitter": {"axis": COMPLETION, "weight": 5, "best": 0.5, "worst": 30.0},
        "packet_loss": {"axis": COMPLETION, "weight": 5, "best": 0.0, "worst": 2.5},
        # Speed — when content arrives.
        "ttfb": {"axis": SPEED, "weight": 15, "best": 50.0, "worst": 1800.0},
        "fcp": {"axis": SPEED, "weight": 25, "best": 300.0, "worst": 3000.0},
        "lcp": {"axis": SPEED, "weight": 20, "best": 800.0, "worst": 4000.0},
        "render": {"axis": SPEED, "weight": 10, "best": 500.0, "worst": 8000.0},
        "byte_earliness": {"axis": SPEED, "weight": 30, "best": 200.0, "worst": 5000.0},
        # Stability & interactivity.
        "cls": {"axis": STABILITY, "weight": 50, "best": 0.0, "worst": 0.25},
        "inp": {"axis": STABILITY, "weight": 50, "best": 50.0, "worst": 500.0},
        # Smoothness — how steady delivery was (the reason this project exists).
        "perceived_time": {"axis": SMOOTHNESS, "weight": 30, "best": 300.0, "worst": 8000.0},
        "longest_stall": {"axis": SMOOTHNESS, "weight": 40, "best": 25.0, "worst": 2000.0,
                          "required": True},
        "cadence_cov": {"axis": SMOOTHNESS, "weight": 15, "best": 0.2, "worst": 2.5},
        "delivery_gini": {"axis": SMOOTHNESS, "weight": 15, "best": 0.1, "worst": 0.7},
    }


# speed-smoothness-v4: reframe the headline axes around the three temporal phases
# of a page load. The old "Speed" axis blended time-to-first (TTFB/FCP/byte-
# earliness) with time-to-last (LCP/render); v4 splits those into **Responsiveness**
# (how fast the first content appears) and a redefined **Speed** (overall time to the
# last paint + interaction-ready, so INP moves here from Stability). Smoothness is
# unchanged; Stability becomes CLS-only; Completion is unchanged. Each metric still
# maps to exactly one axis (a clean re-partition — no engine change). Thresholds and
# derivation are carried over from v3 unchanged, so history re-grades straight from
# raw. Weights within an axis are relative (the engine normalizes them).
_SS_V4_AXES = [
    {"key": RESPONSIVENESS, "label": "Responsiveness", "role": "headline"},
    {"key": SMOOTHNESS, "label": "Smoothness", "role": "headline"},
    {"key": SPEED, "label": "Speed", "role": "headline"},
    {"key": STABILITY, "label": "Stability", "role": "secondary"},
    {"key": COMPLETION, "label": "Completion", "role": "secondary"},
]


def _ss_v4_assignments() -> dict:
    return {
        # Completion — pure infrastructure timing (unchanged from v3).
        "dns": {"axis": COMPLETION, "weight": 10, "best": 1.0, "worst": 150.0},
        "tcp": {"axis": COMPLETION, "weight": 15, "best": 5.0, "worst": 250.0},
        "tls": {"axis": COMPLETION, "weight": 20, "best": 5.0, "worst": 500.0},
        "jitter": {"axis": COMPLETION, "weight": 5, "best": 0.5, "worst": 30.0},
        "packet_loss": {"axis": COMPLETION, "weight": 5, "best": 0.0, "worst": 2.5},
        # Responsiveness — how fast the *first* content appears (time-to-first).
        "ttfb": {"axis": RESPONSIVENESS, "weight": 15, "best": 50.0, "worst": 1800.0},
        "fcp": {"axis": RESPONSIVENESS, "weight": 25, "best": 300.0, "worst": 3000.0},
        "byte_earliness": {"axis": RESPONSIVENESS, "weight": 30, "best": 200.0, "worst": 5000.0},
        # Speed — overall time to the *last* paint + interaction-ready.
        "lcp": {"axis": SPEED, "weight": 40, "best": 800.0, "worst": 4000.0},
        "render": {"axis": SPEED, "weight": 20, "best": 500.0, "worst": 8000.0},
        "inp": {"axis": SPEED, "weight": 40, "best": 50.0, "worst": 500.0},
        # Stability — layout stability (CLS only; INP moved to Speed).
        "cls": {"axis": STABILITY, "weight": 50, "best": 0.0, "worst": 0.25},
        # Smoothness — how steady delivery was (the reason this project exists).
        "perceived_time": {"axis": SMOOTHNESS, "weight": 30, "best": 300.0, "worst": 8000.0},
        "longest_stall": {"axis": SMOOTHNESS, "weight": 40, "best": 25.0, "worst": 2000.0,
                          "required": True},
        "cadence_cov": {"axis": SMOOTHNESS, "weight": 15, "best": 0.2, "worst": 2.5},
        "delivery_gini": {"axis": SMOOTHNESS, "weight": 15, "best": 0.1, "worst": 0.7},
    }


def _ss_v5_assignments() -> dict:
    """v4 rubric with the **time-to-content** ``best`` anchors re-anchored to an
    *aspirational floor* rather than "typical good", so a fast connection no longer pins
    FCP/LCP/byte-earliness at 99–100 and there's headroom to *show* a tuning improvement.
    Only the paint/timing ``best`` values move; weights, worsts, and every other metric are
    unchanged from v4. (DNS/CLS/packet-loss are left as-is: 0% loss / 0 CLS / ~1ms DNS are
    genuine physical floors — no threshold can manufacture headroom there, and they're
    secondary axes anyway. ``render`` is left as-is: at ~50 it already shows change.)"""
    a = _ss_v4_assignments()
    a["ttfb"] = {**a["ttfb"], "best": 30.0}            # 50 → 30ms
    a["fcp"] = {**a["fcp"], "best": 150.0}             # 300 → 150ms (a crown metric)
    a["byte_earliness"] = {**a["byte_earliness"], "best": 150.0}  # 200 → 150
    a["lcp"] = {**a["lcp"], "best": 150.0}             # 800 → 150ms (40% of Speed)
    return a


def _ss_v6_assignments() -> dict:
    """v5 rubric, with the crown decomposed into independent metrics. Drops the conflated
    ``perceived_time`` from scoring (kept as a display-only diagnostic), adds ``total_stall``
    (cumulative dead air) to Smoothness, and promotes the built-in ``load_event``
    (loadEventEnd page-load time) to a scored Speed metric. The crown then corners over
    FCP × total_stall × load_event — two built-in standards plus the one bespoke stall
    signal — so stalls pull the Overall down via the corner geometry, not a hidden weight.
    The new thresholds are reasoned defaults (calibratable)."""
    a = _ss_v5_assignments()
    del a["perceived_time"]  # no longer scored — display-only diagnostic
    # Smoothness: cumulative dead air takes the slot perceived_time vacated.
    a["total_stall"] = {"axis": SMOOTHNESS, "weight": 30, "best": 0.0, "worst": 3000.0}
    # Speed: the recognized "page load time" (loadEventEnd) as the honest time-to-done.
    a["load_event"] = {"axis": SPEED, "weight": 20, "best": 800.0, "worst": 8000.0}
    return a


def _ss_v10_assignments() -> dict:
    """v8 rubric with the Smoothness scored-stall metric = ``stall_energy`` (√Σgap², the L2
    magnitude of the in-load fill gaps — the worst hang *and* the accumulation of stalls in one,
    threshold-free). It replaces ``stall_time`` (→ display-only) exactly as ``stall_time`` replaced
    ``total_stall``. Crown corners over FCP × LCP × stall_energy: first content painted (native
    FCP) × main content loaded (native LCP) × how smoothly the fill happened between them. This
    reverts v9's crown-chasing swaps (delivery / jank_fraction) back to display-only."""
    a = _ss_v8_assignments()
    del a["stall_time"]  # absolute-thresholded sum → display-only diagnostic
    a["stall_energy"] = {"axis": SMOOTHNESS, "weight": 30, "best": 0.0, "worst": 2000.0}
    return a


def _ss_v11_assignments() -> dict:
    """v10 rubric with the Smoothness scored-stall metric = ``worst_void_fraction`` (the
    "pregnant pause" index: the longest void within the FCP→LCP window as a fraction of that
    window). It replaces ``stall_energy`` (→ display-only) exactly as ``stall_energy`` replaced
    ``stall_time``. Crown corners over FCP × LCP × worst_void_fraction: first content painted
    (native FCP) × main content loaded (native LCP) × how *evenly* the fill progressed between
    them. Where ``stall_energy`` was absolute ms — and so correlated with LCP, double-counting a
    slow load's freeze on both the LCP and smoothness legs — ``worst_void_fraction`` is scale-free
    (a fraction of the FCP→LCP span), so it measures *only* evenness, decoupled from how long the
    journey took. A fast-but-lurching load (good FCP, good LCP, dead middle) now scores badly on
    the smoothness leg even though its endpoints are good; a load that dawdles evenly scores well
    here and is caught only by its slow LCP. Best 0 / worst 0.6 (a gap taking ≥60% of the FCP→LCP
    span is a dominant pause), calibratable. derive-v11 adds worst_void_fraction and is purely
    additive, so history re-grades straight from raw."""
    a = _ss_v10_assignments()
    del a["stall_energy"]  # absolute L2 magnitude → display-only diagnostic
    a["worst_void_fraction"] = {"axis": SMOOTHNESS, "weight": 30, "best": 0.0, "worst": 0.6}
    return a


def _ss_v12_assignments() -> dict:
    """v11 rubric, re-anchoring two saturated ``best`` thresholds to the fastest values actually
    measured (so a fast link no longer pins them at 99–100 with no headroom to show a tuning gain):
    DNS ``best`` 1.0 → 0.8ms (a Completion diagnostic, 91% saturated) and page-load (``load_event``)
    ``best`` 800 → 556.2ms (a scored Speed metric, 100% saturated). Crown metrics/thresholds are
    unchanged — these two are secondary axis metrics, so the re-anchor sharpens the Completion/Speed
    axis subscores + clears the saturation warnings without touching the Overall (which corners over
    field-percentile-normalized *raw* crown measurements, immune to grading). Pairs with derive-v12,
    which widens the crown's ``worst_void_fraction`` smoothness leg from the FCP→LCP window to
    FCP→loadEventEnd (same metric key, wider window — the felt pause on a fast link is in the
    post-LCP settle, which the LCP-bounded window missed and read 0)."""
    a = _ss_v11_assignments()
    a["dns"] = {**a["dns"], "best": 0.8}                   # 1.0 → 0.8ms (fastest measured)
    a["load_event"] = {**a["load_event"], "best": 556.2}  # 800 → 556.2ms (fastest measured)
    return a


def _ss_v13_assignments() -> dict:
    """v12 rubric with the Smoothness scored-stall metric = ``network_stall_all`` (floor-free
    network-attributed dead-air) in place of ``worst_void_fraction`` (→ display-only). On a fast
    link the felt/measured "pauses" are RTT-gated resource handoffs, and ``worst_void_fraction``
    read 0 for every profile because its 200ms perceptible floor discards those sub-perceptible
    gaps — so it couldn't rank anything. ``network_stall_all`` drops the floor entirely and isolates
    the network-attributed share (render excluded via LoAF overlap), so it registers the handoff
    gaps fq_codel actually moves and discriminates profiles. The crown corners over FCP × LCP ×
    network_stall_all. Deliberately sub-perceptible: the objective is to rank the *best* profile,
    not to gate on human-noticeable stalls."""
    a = _ss_v12_assignments()
    del a["worst_void_fraction"]  # 200ms-floored scale-free void → display-only (inert on fast links)
    a["network_stall_all"] = {"axis": SMOOTHNESS, "weight": 30, "best": 0.0, "worst": 2000.0}
    return a


def _ss_v16_assignments() -> dict:
    """v13 rubric minus every metric a *probe* plugin supplies — the HTTP-socket ``ttfb`` and
    the whole Completion axis (``dns``/``tcp``/``tls``/``jitter``/``packet_loss``).

    Not a judgement that they are worthless: a judgement that they are **not what the
    methodology requires**. The crown is FCP × LCP × network_stall_all, all browser-derived,
    and the probes never touched it — they ran alongside, roughly half of every run's wall
    clock, feeding a secondary axis the docs already described as barely moving human feel
    and weather covariates the browser's own navigation phases duplicate. With runs now
    measuring only what the methodology requires (``measurement.methodology_only``), a
    rubric that still scored them would grade every new run *partial* forever and shift the
    Responsiveness axis's composition mid-history. Dropping them keeps old and new runs on
    one definition: an old run's extra probe metrics are simply ignored. Browser metrics,
    thresholds and the Overall are byte-for-byte v15."""
    a = _ss_v13_assignments()
    for key in ("ttfb", "dns", "tcp", "tls", "jitter", "packet_loss"):
        del a[key]
    return a


def _ss_v17_assignments() -> dict:
    """v16's rubric with one threshold moved: ``network_stall_all`` gets a **positive
    anchor** (``best`` 0 → 10 ms), and stays **required**.

    `scoring.engine._normalize` puts a metric on the perception-calibrated log curve only
    when ``best > 0``; at ``best = 0`` it silently falls back to a linear ramp, so the one
    "smoothness" leg v13–v16 crowned on was the one leg not perception-calibrated at all
    (the review's M3). 10 ms is the scale ``longest_stall`` anchors at (25 ms) and a round
    trip on this link — below it a stall is not a stall. It keeps its Smoothness weight.

    ``required`` is set explicitly because the crown no longer names it: a run with no LoAF
    provenance cannot measure it (derive-v14 omits it rather than fabricating 0) and has
    been quarantined as *incomparable* since; without the flag those runs would silently
    become comparable under v17 and enter the crown ranking — a history change nobody
    asked for. CLS keeps ``best = 0`` deliberately: a ratio with a true zero, not a time.
    """
    a = _ss_v16_assignments()
    a["network_stall_all"] = {**a["network_stall_all"], "best": 10.0, "required": True}
    return a


def _ss_v9_assignments() -> dict:
    """v8 rubric reworked so the crown ranks only *rank-eligible* measurements (ledger roles
    N/S), not opaque milestone sums. Two scored-metric swaps feed the new crown:

      * Smoothness: the absolute ``stall_time`` → the ratio ``jank_fraction`` (fraction of the
        responseStart→loadEventEnd window spent in perceptible ≥200ms stalls) — weather-immune by
        normalization. ``stall_time`` returns to a display-only diagnostic (as ``total_stall`` did
        when ``stall_time`` superseded it).
      * Speed: newly score ``nav_response`` — body delivery (responseStart→responseEnd), the one
        SQM-facing network phase, the part shaping actually moves. Absolute ms (weather handled by
        interleaved measurement, not a rank-time lens).

    ``byte_earliness`` stays scored on Responsiveness. FCP/LCP/TTFB stay scored on their axes as
    display decompositions — they just leave the crown. Thresholds are reasoned, calibratable
    defaults (Methodology re-anchor)."""
    a = _ss_v8_assignments()
    del a["stall_time"]  # absolute → display-only; the ratio jank_fraction takes the scored slot
    a["jank_fraction"] = {"axis": SMOOTHNESS, "weight": 30, "best": 0.0, "worst": 0.5}
    a["nav_response"] = {"axis": SPEED, "weight": 25, "best": 100.0, "worst": 2000.0}
    return a


def _ss_v8_assignments() -> dict:
    """v6/v7 rubric with the Smoothness cumulative-stall metric swapped from the *relative*
    ``total_stall`` (excess of each gap over the run's own median pace — an average baked into
    the number) to the *absolute* ``stall_time`` (summed duration of every completion gap over a
    fixed 200ms perceptible-stall threshold). ``stall_time`` is an **actual per-run measurement**
    against a fixed yardstick — like FCP/LCP measure a real timestamp — so profiles compare on
    measured dead-air, not on each run's deviation from its own baseline (the "averages of
    averages" the median version introduced). It takes total_stall's Smoothness slot + weight;
    ``total_stall`` returns to a display-only diagnostic. Thresholds carry over (best 0 / worst
    3000ms, calibratable). Derivation bumps to derive-v5 (adds stall_time_ms), which is purely
    additive, so history re-grades straight from raw."""
    a = _ss_v6_assignments()
    del a["total_stall"]  # relative shape stat → back to display-only diagnostic
    a["stall_time"] = {"axis": SMOOTHNESS, "weight": 30, "best": 0.0, "worst": 3000.0}
    return a


# ── The duel's verdict rules (S24) ────────────────────────────────────────────────────
#
# The constants that decide (or describe) a duel's verdict, in the methodology record so a
# rule change is a version change. The user-tunable dials (``duel.p1``, ``alpha``,
# ``min_pairs``, ``max_pairs``, ``min_margin``, ``streak_wins``, ``method``) stay in config;
# these are the fixed rules those dials run inside. Read them through :func:`verdict_rules`.


@dataclass(frozen=True)
class VerdictRules:
    #: Severity points between a round's two legs that read as "the weather moved".
    #: Informational (flags rounds on the tape and live); the verdict math never reads it.
    round_weather_shift: float
    #: Most recent completed runs the round-weather severity scale is built from.
    weather_scale_sample: int
    #: Rounds the signed-rank test needs before it can say anything (below: p = 1.0, no opinion).
    wilcoxon_min_pairs: int
    #: Largest tie-free sample the signed-rank p-value is computed exactly (normal approx above).
    wilcoxon_exact_max_pairs: int
    #: The Pocock-style peek penalty: ``max(floor, slope·ln(peeks) − offset)`` divides alpha.
    peek_penalty_slope: float
    peek_penalty_offset: float
    peek_penalty_floor: float
    #: The SPRT's null pair-win rate (H0), and the clamps on its configured p1 and alpha.
    sprt_null_p: float
    #: The SPRT readout's p1 when config gives none.
    sprt_default_p1: float
    sprt_p1_min: float
    sprt_p1_max: float
    alpha_min: float
    alpha_max: float
    #: The alpha when config gives none (the signed-rank rule and the SPRT readout).
    paired_default_alpha: float


#: Today's verdict rules, as v17 states them.
_VERDICT_RULES_V17: dict = {
    "round_weather_shift": 25.0,
    "weather_scale_sample": 5000,
    "wilcoxon_min_pairs": 4,
    "wilcoxon_exact_max_pairs": 25,
    "peek_penalty_slope": 3.32,
    "peek_penalty_offset": 2.97,
    "peek_penalty_floor": 2.0,
    "sprt_null_p": 0.5,
    "sprt_default_p1": 0.70,
    "sprt_p1_min": 0.501,
    "sprt_p1_max": 0.999,
    "alpha_min": 0.001,
    "alpha_max": 0.2,
    "paired_default_alpha": 0.05,
}

#: THE fallback: a version that does not state its verdict rules (every version before v17,
#: and any GUI-published one not in the registry) is judged by these — the rules every duel
#: has been decided by so far. The one place that says so.
DEFAULT_VERDICT_RULES = VerdictRules(**_VERDICT_RULES_V17)


METHODOLOGY_REGISTRY: dict[str, dict] = {
    "speed-smoothness-v1": {
        "derivation_version": "derive-v2",
        "notes": (
            "Split the single SOPS headline into Speed (when content arrives) and "
            "Smoothness (how steady delivery was); CLS+INP become Stability & "
            "Interactivity. Thresholds anchored to CWV/Nielsen (perceptual-v5)."
        ),
        "axes": _SS_AXES,
        "assignments": _ss_assignments({"axis": SMOOTHNESS, "best": 500.0, "worst": 8000.0}),
    },
    "speed-smoothness-v2": {
        "derivation_version": "derive-v3",  # frozen: published under derive-v3 (perceived-time w_unoccupied 3→4)
        "notes": (
            "Recalibrate perceived-time so a mostly-stall load can't score green: the "
            "unoccupied/stall weight rose 3→4 (derive-v3) and the perceived-time "
            "threshold tightened to 400/8000ms. A reasoned default — the calibration "
            "harness fits the exact ratio to subjective ratings."
        ),
        "axes": _SS_AXES,
        "assignments": _ss_assignments({"axis": SMOOTHNESS, "best": 400.0, "worst": 8000.0}),
    },
    "speed-smoothness-v3": {
        "derivation_version": "derive-v3",  # frozen: published under derive-v3
        "notes": (
            "Re-anchor thresholds to home-connection 'good' scales while keeping v2's "
            "axes and weights: tighter best anchors on the connection metrics (DNS 1ms, "
            "TCP/TLS 5ms, jitter 0.5ms), the paint/speed metrics (TTFB best 50ms, FCP "
            "300ms, LCP 800ms, render 500ms, byte-earliness 200ms), and the smoothness "
            "metrics (longest-stall 25ms, perceived-time 300ms, cadence 0.20, evenness "
            "0.10), plus CLS best at a pristine 0. Derivation unchanged, so history "
            "re-grades straight from raw."
        ),
        "axes": _SS_AXES,
        "assignments": _ss_v3_assignments(),
    },
    "speed-smoothness-v4": {
        "derivation_version": "derive-v3",  # frozen: published under derive-v3
        "notes": (
            "Reframe the headline axes around the three phases of a load: split the "
            "old blended Speed into Responsiveness (time-to-first: TTFB/FCP/byte-"
            "earliness) and a redefined Speed (time-to-last + interactive: LCP/render/"
            "INP, so INP moves out of Stability). Smoothness unchanged; Stability "
            "becomes CLS-only. Thresholds/weights and derivation carried over from v3, "
            "so history re-grades straight from raw."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v4_assignments(),
    },
    "speed-smoothness-v5": {
        "derivation_version": "derive-v3",  # frozen: published under derive-v3
        "notes": (
            "Two changes. (1) Promote the seat-of-pants Overall to a first-class, versioned "
            "quantity so grading and crowning can never drift: Overall is defined here (not "
            "in the settings layer) as the corner over the 'feel trinity' metric subscores — "
            "fcp (quickest first response) + perceived_time (lowest perceived time) + inp "
            "(quickest to interactive) — an intersection, not a mean (one weak metric can't "
            "be averaged away); FCP + perceived-time required, INP folds in when captured. "
            "(2) Re-anchor the time-to-content 'best' thresholds to an aspirational floor "
            "(TTFB 50→30, FCP 300→150, byte-earliness 200→150, LCP 800→150ms) so a fast "
            "connection no longer pins FCP/LCP at 99–100 and tuning gains are visible. "
            "Axes/weights/worsts and derivation are otherwise unchanged from v4, so history "
            "re-grades straight from raw."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v5_assignments(),
        # First-class Overall: the methodology owns *which* metrics define the headline
        # roll-up and *how* they combine. The settings/crown layer reads this, never
        # redefines it. Crowning is then trivial — the confident profile with the highest
        # Overall wins; finding *challengers* to it (the optimistic-ceiling hunt) is separate.
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "perceived_time", "inp"],
            "required": ["fcp", "perceived_time"],
        },
    },
    "speed-smoothness-v6": {
        "derivation_version": "derive-v4",  # frozen: published under derive-v4 (adds total_stall_ms)
        "notes": (
            "Decompose the crown into independent, mostly-built-in metrics. The conflated "
            "perceived_time (which baked an uncalibrated 4× stall penalty into a duration) is "
            "dropped from scoring and kept as a display-only diagnostic. The Overall now corners "
            "over FCP × total_stall × load_event — quickest first response (FCP, a Core Web "
            "Vital), total dead-air across the load (total_stall, the one bespoke smoothness "
            "signal), and the recognized page-load time (load_event = loadEventEnd, a built-in "
            "Navigation-Timing value, newly scored on Speed). Stalls still pull the Overall down "
            "— via the corner geometry, not a hidden weight. total_stall joins Smoothness (best "
            "0 / worst 3000ms) and load_event joins Speed (best 800 / worst 8000ms); both are "
            "reasoned, calibratable defaults. v5's re-anchored time-to-content thresholds carry "
            "over. derive-v4 adds total_stall_ms, so history re-grades straight from raw."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v6_assignments(),
        # First-class Overall, now decomposed: FCP × total_stall × load_event (all three
        # required — each reliably present on a complete browser run). This single spec is
        # the source of truth the settings/crown layer + challenger race read.
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "total_stall", "load_event"],
            "required": ["fcp", "total_stall", "load_event"],
        },
    },
    "speed-smoothness-v7": {
        "derivation_version": "derive-v4",  # frozen: published under derive-v4 (no new metric; lcp already derived)
        "notes": (
            "Swap the crown's completion leg from load_event (the *technical* page-load: all "
            "resources fetched) to LCP (Largest Contentful Paint — the *perceptual* 'main "
            "content is visible / usefully loaded' milestone). The Overall now corners over "
            "FCP × LCP × total_stall — how fast it starts (FCP), how fast the main content is "
            "there (LCP), and how steadily it filled in between (total_stall, cumulative dead-"
            "air). Three genuinely independent dimensions of the felt experience, so the corner "
            "geometry does real work (paint milestones alone are correlated and co-saturate). "
            "load_event stays a scored Speed metric — just no longer a crown metric. Thresholds "
            "and derivation are unchanged from v6, so history re-grades straight from raw. NB: "
            "LCP's 'best' carries over from v5's aspirational anchor (150ms), so as a corner "
            "term it tends to dominate; re-anchor it from the Methodology page if the Overall "
            "reads too LCP-limited on your link."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v6_assignments(),  # unchanged from v6 (lcp already scored at best 150)
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "total_stall"],
            "required": ["fcp", "lcp", "total_stall"],
        },
    },
    "speed-smoothness-v8": {
        "derivation_version": "derive-v5",  # frozen: published under derive-v5 (adds stall_time_ms)
        "notes": (
            "Swap the crown's cumulative-stall leg from the *relative* total_stall (excess of "
            "each completion gap over the run's OWN median pace — an average baked into the "
            "metric, so a profile's stall standing is a comparison of deviations-from-own-"
            "baseline, not of measured values) to the *absolute* stall_time (summed duration of "
            "every gap over a fixed 200ms perceptible-stall threshold). Like FCP and LCP, "
            "stall_time is an actual per-run measurement against a fixed yardstick — the same for "
            "every run — so Settings-Impact compares profiles on real measured dead-air instead "
            "of averages-of-averages. The Overall now corners over FCP × LCP × stall_time (start "
            "× main-content-visible × measured dead-air). stall_time takes total_stall's "
            "Smoothness slot (best 0 / worst 3000ms); total_stall stays a display-only "
            "diagnostic. derive-v5 adds stall_time_ms and is purely additive, so history "
            "re-grades straight from raw — every run with resource-timing raw gains an actual "
            "stall_time; only pre-resource-timing legacy runs stay quarantined."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v8_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "stall_time"],
            "required": ["fcp", "lcp", "stall_time"],
        },
    },
    "speed-smoothness-v9": {
        "derivation_version": "derive-v8",  # frozen: v9 introduced at derive-v7; derive-v8 fixed jank's window
        "notes": (
            "Rework the crown to rank on *rank-eligible measurements* instead of opaque paint sums. "
            "FCP and LCP are what a human means by 'fast', but each silently bundles DNS+TCP+TLS+"
            "TTFB (network weather) with client render, so ranking on them credits a profile for "
            "network conditions its shaper didn't cause (run-level FCP and probe-TTFB are ~"
            "uncorrelated because the probes ride separate sockets — the confound is real). The "
            "Overall now corners over three independent, attributable dimensions of the felt load: "
            "nav_response (body delivery, responseStart→responseEnd — the SQM-facing phase shaping "
            "actually moves) × byte_earliness (did content arrive early and progressively) × "
            "jank_fraction (fraction of the delivery window responseStart→loadEventEnd spent frozen — the weather-immune "
            "ratio form of stall). Delivery is absolute ms, its weather handled by interleaved "
            "measurement (the challenger race + stale-refresh keep profiles contemporaneous), NOT a "
            "rank-time lens; jank is a ratio, weather-immune by construction. In the scored axes "
            "jank_fraction takes Smoothness's stall slot (stall_time → display-only, as total_stall "
            "was) and nav_response is newly scored on Speed; FCP/LCP/TTFB stay scored as display "
            "decompositions but leave the crown. Thresholds are calibratable defaults. derive-v7 "
            "adds jank_fraction + the nav waterfall and is purely additive, so history re-grades "
            "straight from raw — re-derive first to backfill the new measurements, then re-grade."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v9_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["nav_response", "byte_earliness", "jank_fraction"],
            "required": ["nav_response", "byte_earliness", "jank_fraction"],
        },
    },
    "speed-smoothness-v10": {
        "derivation_version": "derive-v10",  # frozen: adds stall_energy
        "notes": (
            "Return the crown to the three things a human directly experiences, ranked on their "
            "felt outcome rather than on what the shaper can move: FCP (initial content appears) × "
            "LCP (main content loaded) × stall_energy (how smoothly it filled in between). FCP and "
            "LCP are *native* browser paint timestamps, not abstractions. The smoothness leg is "
            "stall_energy = √(Σ gap²) over the in-load gaps between resource completions — the L2 "
            "magnitude: the worst single hang plus the accumulation of stalls in one threshold-free, "
            "absolute number (a load's felt smoothness is set by its worst freeze AND how often it "
            "stuttered; the sum of gaps is just duration, the max ignores frequency, √Σgap² captures "
            "both). It's minimised by a quick, even 'zipper' fill and rises as the wait clumps into "
            "chunky stalls. stall_energy takes the Smoothness scored-stall slot (stall_time → "
            "display-only). This reverts v9's crown-chasing legs (delivery/jank_fraction) — those "
            "were chosen for shaper-movability, which is a measurement concern, not what the crown "
            "should measure. derive-v10 adds stall_energy and is purely additive, so history "
            "re-grades straight from raw."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v10_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "stall_energy"],
            "required": ["fcp", "lcp", "stall_energy"],
        },
    },
    "speed-smoothness-v11": {
        "derivation_version": "derive-v11",  # frozen: adds worst_void_fraction (FCP→LCP window)
        "notes": (
            "Refine the crown's smoothness leg to measure the *journey from FCP to LCP*, not the "
            "whole-load dead-air. The felt difference between two profiles with identical fast FCP "
            "and LCP is the shape of the middle: one fills in with steady, consistent progress; the "
            "other paints, sits through a 'pregnant pause' where nothing arrives, then lurches to "
            "LCP. v10's stall_energy (√Σgap² over the whole in-load fill, absolute ms) missed this "
            "two ways: it spanned past LCP (punishing a post-content tail the user never felt) and, "
            "being absolute, it correlated with LCP — double-counting a slow load's freeze on both "
            "the LCP and smoothness legs. The new leg is worst_void_fraction: the single longest "
            "void within the FCP→LCP window as a *fraction* of that window (the pregnant-pause "
            "index). Scale-free by construction, so it measures ONLY the evenness of the fill, "
            "decoupled from how long the journey took (that stays LCP's job) — which makes the "
            "three crown legs genuinely independent (when it starts × when it's done × how steady "
            "the trip was) and kills the double-count. A fast-but-lurching load now scores badly on "
            "smoothness even with a good LCP; a load that dawdles evenly scores well here and is "
            "caught only by its slow LCP. The Overall corners over FCP × LCP × worst_void_fraction. "
            "worst_void_fraction takes stall_energy's Smoothness slot (best 0 / worst 0.6, "
            "calibratable); stall_energy stays a display-only diagnostic (as stall_time did when "
            "stall_energy superseded it). derive-v11 adds worst_void_fraction and is purely "
            "additive, so history re-grades straight from raw."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v11_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "worst_void_fraction"],
            "required": ["fcp", "lcp", "worst_void_fraction"],
        },
    },
    "speed-smoothness-v12": {
        "derivation_version": "derive-v12",  # frozen: widens worst_void_fraction to FCP→load
        "notes": (
            "Two changes, both driven by fast-link measurements. (1) Widen the crown's smoothness "
            "leg. worst_void_fraction stays the crown metric (FCP × LCP × worst_void_fraction) but "
            "its window widens from FCP→LCP to FCP→loadEventEnd (derive-v12). On a fast link the "
            "largest paint lands almost immediately after the first (FCP→LCP ~tens of ms), so there "
            "is no pre-LCP journey to have a pause in — the felt dead-air is in the *post-LCP "
            "settle*, which the LCP-bounded window missed entirely and read 0 for nearly every "
            "profile (an inert crown leg). Ending at the load event captures where the pause "
            "actually lives, while the resources_within_load bound still excludes the post-load "
            "background trickle. This is NOT a revert to v10's stall_energy: the metric stays "
            "scale-free (a *fraction* of the window), so — unlike absolute √Σgap² ms — it doesn't "
            "correlate with the load duration and doesn't double-count a slow load's freeze on both "
            "the LCP and smoothness legs. Only the window reverts; the form that fixed the "
            "double-count stays. (2) Re-anchor two saturated best thresholds to the fastest measured "
            "value so a fast link no longer pins them at 99–100: DNS best 1.0 → 0.8ms (Completion "
            "diagnostic, 91% saturated) and page-load best 800 → 556.2ms (scored Speed, 100% "
            "saturated). Both are secondary axis metrics, so this sharpens their subscores + clears "
            "the saturation warnings without moving the Overall. derive-v12 changes "
            "worst_void_fraction's value (a formula change), so re-derive from raw first, then "
            "re-grade."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v12_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "worst_void_fraction"],
            "required": ["fcp", "lcp", "worst_void_fraction"],
        },
    },
    "speed-smoothness-v13": {
        "derivation_version": "derive-v13",  # frozen: adds network_stall_all (fabricated 0 pre-v14)
        "notes": (
            "Swap the crown's smoothness leg to network-attributed stall with NO floor. On a fast "
            "link worst_void_fraction read 0 for every profile — its 200ms perceptible-stall floor "
            "discards exactly the sub-perceptible RTT/handoff gaps that a page load on fiber is made "
            "of (the waterfall is gated by round trips — DNS/TCP/TLS/request + ACK pacing — not "
            "bandwidth), so it couldn't rank anything. network_stall_all sums every network-"
            "attributed inter-resource gap with the minimum-gap floor dropped to 0, isolating the "
            "share fq_codel's fairness/AQM actually moves (render-covered time excluded via LoAF "
            "overlap). It is deliberately below human perception: the objective is to CROWN the best "
            "profile by measured network dead-air, not to gate on human-noticeable hitches. The "
            "Overall corners over FCP × LCP × network_stall_all; worst_void_fraction → display-only "
            "(joining stall_energy/stall_time/total_stall). derive-v13 adds network_stall_all and is "
            "purely additive, so history re-grades straight from raw."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v13_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "network_stall_all"],
            "required": ["fcp", "lcp", "network_stall_all"],
        },
    },
    "speed-smoothness-v14": {
        "derivation_version": "derive-v14",  # frozen: omit network_stall_all when unmeasurable
        "notes": (
            "Same rubric as v13 (crown = FCP × LCP × network_stall_all, identical axes/weights/"
            "thresholds) — this version exists to mark a **comparability boundary**, not a rubric "
            "change. Under v13 + derive-v13 the crown leg network_stall_all was fabricated as a "
            "perfect 0 for any run without LoAF/longtask provenance (loaf_source is None → the "
            "network-vs-render split is unmeasurable, so stall_attribution_times routed all gap time "
            "to 'unknown' and returned network_ms=0). Because the metric is lower-is-better, that 0 "
            "was the *best possible* score: pre-instrument history rode it to #1 and out-ranked real "
            "measurements, so a crowned profile slid down the standings over time as fresh, "
            "attributable runs arrived (the 'best drops to 65th' report). derive-v14 stops "
            "synthesizing the attribution metrics (network_stall/render_stall/network_stall_all) when "
            "provenance is absent — smoothness_metrics omits them — so comparability quarantines those "
            "runs as *incomparable* instead of scoring them wrong. Publishing v14 forces every run to "
            "be freshly graded under the corrected derivation (new Score rows), so no stale v13 Score "
            "with a fabricated 0 can linger. Follow-through: re-derive (drop the bogus 0s from raw) → "
            "re-grade (re-quarantine) → Re-run top-N profiles (winner-first refresh) to rebuild fresh "
            "comparable data on the best performers. The crown still pools across ALL times by design "
            "— comparing profiles across every scenario is the point; no recency-window/weather "
            "de-confound."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v13_assignments(),
        "overall": {
            "method": "corner",
            "metrics": ["fcp", "lcp", "network_stall_all"],
            "required": ["fcp", "lcp", "network_stall_all"],
        },
    },
    "speed-smoothness-v15": {
        "derivation_version": DERIVATION_VERSION,  # derive-v14 — grading change only, re-grade not re-derive
        "notes": (
            "Crown by a magnitude-aware WEIGHTED AVERAGE of the perception-calibrated subscores "
            "instead of a field-percentile CORNER. Measurement (the crown-lead-vs-noise readout) "
            "showed the percentile corner was un-crownable on a fast link: with ~149 profiles packed "
            "into a few ms, a sub-ms per-run wobble crosses dozens of profiles, so the normalized "
            "Overall carried a ±17-point SE and the top ~66 profiles were a statistical tie — no "
            "feasible number of runs could separate them (SE shrinks only as √n). The noise was "
            "manufactured by percentile ranking; it isn't in the raw milliseconds. v15 ranks on "
            "``weighted``: each run's Overall is the weight-averaged calibrated subscore (FCP 1 · LCP 1 "
            "· network_stall_all 0.5 — fastest-to-first and fastest-to-main-content even, smoothness "
            "secondary), a scale on which a profile's median is pinned to ~±1 and the field actually "
            "separates. It's additive, not an intersection: a strong FCP/LCP is no longer vetoed by a "
            "mediocre stall leg (the corner's behavior) — the deliberate trade the corner was hiding. "
            "Same metrics/derivation as v14, so history re-grades straight from cached scalars (no "
            "re-derive). Trade-off named: because it's calibrated, re-anchoring a threshold can move "
            "the crown — but that is exactly the lever that makes the field distinguishable, which the "
            "percentile corner could not. The per-metric percentile standings columns stay for display."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v13_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp", "network_stall_all"],
            "required": ["fcp", "lcp", "network_stall_all"],
            # Per-metric weights on the calibrated 0–100 subscore scale. FCP and LCP even;
            # network_stall_all (smoothness) secondary. Read generically by the crown wiring —
            # a new methodology changes the mix here, nothing else.
            "weights": {"fcp": 1.0, "lcp": 1.0, "network_stall_all": 0.5},
        },
    },
    "speed-smoothness-v16": {
        "derivation_version": DERIVATION_VERSION,  # derive-v14 — rubric-scope change only, re-grade not re-derive
        "notes": (
            "Score only what the methodology requires. Same browser metrics, thresholds, axes and "
            "Overall (FCP 1 · LCP 1 · network_stall_all 0.5, weighted) as v15; the probe-supplied "
            "metrics leave the rubric — the HTTP-socket TTFB (Responsiveness, weight 15) and the "
            "Completion axis (DNS/TCP/TLS/jitter/loss). None of them fed the crown; they cost about "
            "half of every run. Runs now measure only the plugins the crown needs "
            "(measurement.methodology_only), and a rubric that kept scoring probe metrics would have "
            "graded every new run 'partial' and changed the Responsiveness axis's composition "
            "mid-history. Old runs' probe metrics are ignored, not quarantined: this version grades "
            "history from cached scalars (no re-derive). Weather still reads the browser's own "
            "nav_dns/nav_tcp/nav_tls/nav_request phases."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v16_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp", "network_stall_all"],
            "required": ["fcp", "lcp", "network_stall_all"],
            "weights": {"fcp": 1.0, "lcp": 1.0, "network_stall_all": 0.5},
        },
    },
    "speed-smoothness-v17": {
        "derivation_version": DERIVATION_VERSION,  # derive-v15 — rubric change only, re-grade not re-derive
        "notes": (
            "A real SHAPE leg in the crown. v13-v16's smoothness leg network_stall_all is the load's "
            "duration minus its render time: on synthetic series an even 100 ms cadence and an 850 ms "
            "void-then-dump over the same span score identically, so the optimizer could not see "
            "stall-then-lurch, and its best=0 threshold put it on a linear ramp rather than the "
            "perceptual log curve. The crown is now FCP 1 · LCP 1 · cadence_cov 1 (weighted): the "
            "coefficient of variation of the gaps between resource completions, floor-free and "
            "scale-free, already derived for every run and already scored in Smoothness (0.2/2.5, "
            "on the log curve). Same axes, metrics and thresholds as v16 otherwise, except "
            "network_stall_all's best moves 0 → 10 ms (a positive log anchor; it stays scored in "
            "Smoothness and stays required, so the pre-LoAF runs quarantined since derive-v14 stay "
            "quarantined). No derive change: history re-grades from cached scalars. The crown-"
            "agreement audit (Methodology page) reports what the publish changed in the ranking."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v17_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp", "cadence_cov"],
            "required": ["fcp", "lcp", "cadence_cov"],
            "weights": {"fcp": 1.0, "lcp": 1.0, "cadence_cov": 1.0},
        },
        # The duel's verdict rules under this version (S24): today's values, written out.
        "verdict_rules": dict(_VERDICT_RULES_V17),
    },
    # A CANDIDATE, written so it can be audited before anyone decides to publish it — it is
    # deliberately NOT ``CURRENT_METHODOLOGY``. Nothing adopts a registry version on its own:
    # it only becomes current if someone points ``CURRENT_METHODOLOGY`` (or the Methodology
    # page's version picker) at it, so until then it exists for the Crown agreement card.
    "speed-smoothness-v18": {
        "derivation_version": DERIVATION_VERSION,  # rubric change only — re-grade, never re-derive
        "notes": (
            "CANDIDATE — FCP and LCP only. The crown is FCP 1 · LCP 1 (weighted); the third leg "
            "is dropped. Every smoothness leg the crown has carried has either read zero on this "
            "link (worst_void_fraction), sat on a linear ramp (network_stall_all), or ranked the "
            "field's clearest artifacts highest (cadence_cov), and on a fast link first paint and "
            "main content land ~30 ms apart, so there is little journey between them to grade. "
            "Same axes, metrics, thresholds and required set as v17 otherwise — cadence_cov and "
            "network_stall_all stay scored in Smoothness and network_stall_all stays required — "
            "so the only difference is what the Overall reads. Compare it to the current version "
            "on the Methodology page's Crown agreement card before publishing: if the top of the "
            "ranking barely moves, the third leg was buying nothing."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v17_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp"],
            "required": ["fcp", "lcp"],
            "weights": {"fcp": 1.0, "lcp": 1.0},
        },
        "verdict_rules": dict(_VERDICT_RULES_V17),
    },
    # A CANDIDATE, like v18: written so it can be audited and switched on from the
    # Methodology page, never adopted on its own. v17's rubric exactly, read differently: the
    # crown, Auto-apply and the standings read each profile's pooled median **per instrument
    # era**, put on today's scale, instead of one median over the whole record.
    "speed-smoothness-v19": {
        "derivation_version": DERIVATION_VERSION,  # rubric unchanged — re-grade, never re-derive
        "notes": (
            "CANDIDATE — v17's rubric, read per instrument era. v17 grades every run the same way, "
            "but the crown pooled each profile's runs into one median over the whole record. When "
            "the test sites themselves got slower (GitHub and Slickdeals' main content, late "
            "October), every run after the step scored lower, so a profile last measured before it "
            "out-ranked one measured after it for the date alone. The drift audit and the epoch "
            "layer (evidence.instrument_epochs) already found the step; this version makes the "
            "ranking use it. Each profile's median is read per era, the era offsets are learned "
            "from the profiles measured on both sides and from the ring (beliefs.era_adjusted), and "
            "each profile is placed on the newest era's scale before the ring is fused in. Same "
            "axes, metrics, thresholds, weights and verdict rules as v17, so a run's Overall and "
            "a duel round's margin mean what they did: the ring's v17 rounds carry over "
            "(same_scale_as). Compare it with v17 on the Crown agreement card before switching."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v17_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp", "cadence_cov"],
            "required": ["fcp", "lcp", "cadence_cov"],
            "weights": {"fcp": 1.0, "lcp": 1.0, "cadence_cov": 1.0},
        },
        "verdict_rules": dict(_VERDICT_RULES_V17),
        "ranking": {"pooled_read": "epochs"},
        "same_scale_as": "speed-smoothness-v17",
    },
    # A CANDIDATE, like v19: v19 exactly, plus one rule on what the crown may be. Before it,
    # the crown went to the fused #1 however slow it was, and the speed budget only told
    # Auto-apply to follow something else — two names for "the best", one of them far slower.
    "speed-smoothness-v20": {
        "derivation_version": DERIVATION_VERSION,  # rubric unchanged — re-grade, never re-derive
        "notes": (
            "CANDIDATE — v19, with the crown kept within the speed budget. Under v19 the crown is "
            "the fused #1 whatever its speed, and the speed budget (Settings → Auto-apply) only "
            "makes Auto-apply follow a different crown when that #1 is clearly slower than the "
            "field's fastest LCP or FCP by more than the budget allows. So the dashboard could "
            "crown one profile while the firewall ran another. Under v20 a profile over the "
            "budget is not eligible for the crown at all: the crown is the best fused Overall "
            "among profiles within it, which is the profile Auto-apply follows. The budget's "
            "percentages stay one setting (crown_follow.speed_budget), read by both. 'Cannot "
            "tell' never refuses a crown, and if no eligible profile is within the budget the "
            "fused #1 stands, as Auto-apply already did. Same rubric and per-era read as v19, so "
            "the ring's v17 rounds carry over (same_scale_as)."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v17_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp", "cadence_cov"],
            "required": ["fcp", "lcp", "cadence_cov"],
            "weights": {"fcp": 1.0, "lcp": 1.0, "cadence_cov": 1.0},
        },
        "verdict_rules": dict(_VERDICT_RULES_V17),
        "ranking": {"pooled_read": "epochs", "crown_within_speed_budget": True},
        "same_scale_as": "speed-smoothness-v17",
    },
    # A CANDIDATE: v20's rubric and read, plus the judgement block, so every number that
    # decides the crown is the methodology's and the overnight ring decides it (one chain).
    "speed-smoothness-v21": {
        "derivation_version": DERIVATION_VERSION,  # rubric unchanged — re-grade, never re-derive
        "notes": (
            "CANDIDATE — the ring decides the crown. Under v20 and earlier a crowning policy "
            "picked the crown from the pooled or fused record, a speed budget judged on pooled "
            "medians could hand it to a different definition of best, and the numbers behind "
            "both were settings. v21 states them all (judgement): the crown is the overnight "
            "ring's lineal champion, a win is a win (no extra margin), and the speed budget "
            "(LCP 20%, FCP 25%) is judged on raw milliseconds measured back to back in the "
            "ring. A champion clearly over it passes the crown to the next profile in the "
            "ring's standings. SQM off races in the ring but may not hold the crown. Same "
            "rubric and per-era read as v20, so the ring's v17 rounds carry over "
            "(same_scale_as). Compare it with the current version on the Crown agreement "
            "card before switching."
        ),
        "axes": _SS_V4_AXES,
        "assignments": _ss_v17_assignments(),
        "overall": {
            "method": "weighted",
            "metrics": ["fcp", "lcp", "cadence_cov"],
            "required": ["fcp", "lcp", "cadence_cov"],
            "weights": {"fcp": 1.0, "lcp": 1.0, "cadence_cov": 1.0},
        },
        "verdict_rules": dict(_VERDICT_RULES_V17),
        "ranking": {"pooled_read": "epochs", "crown_within_speed_budget": True},
        "judgement": {
            "crowned_by": "ring",
            "ring_crown_rule": "lineal",
            "ring_min_margin": 0.0,
            "tie_sigma": 2.0,
            "tie_min_margin": 0.5,
            "min_ring_rounds": 8,
            "speed_budget": {"enabled": True, "lcp_pct": 20.0, "fcp_pct": 25.0},
            "budget_judged_on": "ring",
            "allow_unshaped_crown": False,
        },
        "same_scale_as": "speed-smoothness-v17",
    },
}


#: How the ranking reads the pooled record: ``all`` (one median per profile over the whole
#: record, every version before v19) or ``epochs`` (one median per instrument era, each put
#: on the newest era's scale). A property of the methodology, so switching it is a publish.
POOLED_READS = ("all", "epochs")
#: What a methodology's ``ranking`` block may say: how the pooled record is read
#: (`pooled_read`) and whether the crown must sit within the speed budget
#: (`crown_within_speed_budget`, v20+).
RANKING_KEYS = ("pooled_read", "crown_within_speed_budget")
#: The spec keys that change how a version's numbers are *read*, not what they are. Two
#: versions that differ only here grade every run alike (`same_scale`).
READ_ONLY_KEYS = ("ranking", "judgement", "notes", "same_scale_as", "derivation_version")
#: The legs the speed budget is stated in (``lcp_pct`` / ``fcp_pct`` in a judgement block):
#: raw milliseconds, never Overall points. The ring keeps these per round
#: (`duel.ROUND_MS_METRICS`) so the budget can be judged back to back.
BUDGET_LEGS = ("fcp", "lcp")


# Invariant: a version that says it is on another's scale is that version's rubric exactly —
# only how the ranking reads it may differ — or a duel round fought under one would be added
# to rounds fought under the other on a different scale.
for _ver, _spec in METHODOLOGY_REGISTRY.items():
    _same = _spec.get("same_scale_as")
    if not _same:
        continue
    assert _same in METHODOLOGY_REGISTRY, f"methodology {_ver}: same_scale_as names unknown {_same}"
    _a = {k: v for k, v in _spec.items() if k not in READ_ONLY_KEYS}
    _b = {k: v for k, v in METHODOLOGY_REGISTRY[_same].items() if k not in READ_ONLY_KEYS}
    assert _a == _b, f"methodology {_ver}: same_scale_as {_same}, but the rubrics differ"
    assert (_spec.get("ranking") or {}).get("pooled_read", "all") in POOLED_READS
    assert set(_spec.get("ranking") or {}) <= set(RANKING_KEYS), f"methodology {_ver}: unknown ranking key"


def judgement_problems(block: object) -> list[str]:
    """What is wrong with a methodology's ``judgement`` block, in words; empty when it is
    whole. Every key must be stated (`judgement_shape.BLOCK_KEYS`): a block that leaves one
    out would fall back to a setting, and a setting must not be able to move the crown."""
    if not isinstance(block, dict):
        return ["the judgement block is not a mapping"]
    out: list[str] = []
    missing = [k for k in judgement_shape.BLOCK_KEYS if k not in block]
    unknown = sorted(set(block) - set(judgement_shape.BLOCK_KEYS))
    if missing:
        out.append(f"missing {', '.join(missing)}")
    if unknown:
        out.append(f"unknown {', '.join(unknown)}")
    if missing or unknown:
        return out
    if block["crowned_by"] not in judgement_shape.CROWNED_BY:
        out.append(f"crowned_by must be one of {judgement_shape.CROWNED_BY}")
    if block["budget_judged_on"] not in judgement_shape.BUDGET_JUDGED_ON:
        out.append(f"budget_judged_on must be one of {judgement_shape.BUDGET_JUDGED_ON}")
    if block["ring_crown_rule"] not in ("rating", "lineal", "floor"):
        out.append("ring_crown_rule must be rating, lineal or floor")
    for key in ("ring_min_margin", "tie_sigma", "tie_min_margin"):
        v = block[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            out.append(f"{key} must be a number of at least 0")
    rounds = block["min_ring_rounds"]
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        out.append("min_ring_rounds must be a whole number of at least 1")
    if not isinstance(block["allow_unshaped_crown"], bool):
        out.append("allow_unshaped_crown must be true or false")
    budget = block["speed_budget"]
    if not isinstance(budget, dict) or set(budget) != set(judgement_shape.SPEED_BUDGET_KEYS):
        out.append(f"speed_budget must state exactly {', '.join(judgement_shape.SPEED_BUDGET_KEYS)}")
    else:
        if not isinstance(budget["enabled"], bool):
            out.append("speed_budget.enabled must be true or false")
        for key in ("lcp_pct", "fcp_pct"):
            v = budget[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 200:
                out.append(f"speed_budget.{key} must be a percentage from 0 to 200")
    return out


# Invariant: a version that states its judgement states all of it, and sensibly. Versions
# before the judgement block state none and are read from the settings (`judgement`).
for _ver, _spec in METHODOLOGY_REGISTRY.items():
    if "judgement" in _spec:
        _problems = judgement_problems(_spec["judgement"])
        assert not _problems, f"methodology {_ver}: judgement block: {'; '.join(_problems)}"


# Invariant: every Overall/crown metric a version *requires* must be a scored metric in
# that version (have an assignment) — else no run could ever supply it and every run would
# be quarantined as ``incomparable`` (the "valid but unscorable Overall" trap). Asserted at
# import so a new methodology can't ship a crown-required metric it doesn't actually score.
for _ver, _spec in METHODOLOGY_REGISTRY.items():
    _crown_required = set((_spec.get("overall") or {}).get("required") or [])
    _scored_keys = set(_spec.get("assignments") or {})
    _unscored = _crown_required - _scored_keys
    assert not _unscored, (
        f"methodology {_ver}: crown-required metrics not scored (no assignment): "
        f"{sorted(_unscored)}"
    )

# Invariant: the crown never names a weather instrument or a client health-check
# (`metrics.CROWN_FORBIDDEN_ROLES`). The ledger said "O: never ranked" while every crown
# since v10 named FCP and LCP, and nothing checked either claim; the enforceable half is
# that a crown must never grade the probe sockets' weather or the measuring machine's CPU.
# History is frozen: v5's crown named `inp` (a client-CPU metric) and that version stays
# exactly as published, so it is listed here as the one known violation rather than
# rewritten — and the CURRENT version must be clean. A fork (`+sites-…`, a re-anchor)
# copies its base's `overall`, so asserting the registry covers them.
KNOWN_CROWN_LEDGER_VIOLATIONS: dict[str, dict[str, str]] = {
    "speed-smoothness-v5": {"inp": metrics_mod.ROLE_CLIENT},
}
for _ver, _spec in METHODOLOGY_REGISTRY.items():
    _bad = metrics_mod.crown_ledger_violations((_spec.get("overall") or {}).get("metrics") or [])
    assert _bad == KNOWN_CROWN_LEDGER_VIOLATIONS.get(_ver, {}), (
        f"methodology {_ver}: the crown names a weather/client metric the ledger forbids: {_bad}"
    )
assert not metrics_mod.crown_ledger_violations(
    (METHODOLOGY_REGISTRY[CURRENT_METHODOLOGY].get("overall") or {}).get("metrics") or []
), "the current methodology's crown must be ledger-clean"


@lru_cache(maxsize=64)
def _verdict_rules(version: str) -> VerdictRules:
    spec = METHODOLOGY_REGISTRY.get(version) or METHODOLOGY_REGISTRY.get(version.split("+", 1)[0])
    stated = (spec or {}).get("verdict_rules")
    if not stated:
        return DEFAULT_VERDICT_RULES
    return replace(DEFAULT_VERDICT_RULES, **stated)


def verdict_rules(version: str | None = None) -> VerdictRules:
    """The duel's verdict rules under a methodology version (default: the code's current one).

    Read from the version's registry record; a fork (``base+suffix``) reads its base's, and a
    version that states none falls back to :data:`DEFAULT_VERDICT_RULES`. A version that
    states only some rules takes the rest from the fallback. Pure and cheap (no database)."""
    return _verdict_rules(str(version or CURRENT_METHODOLOGY))  # registry records are frozen


def judged_rules(judged_under: str | None) -> VerdictRules:
    """The verdict rules a past duel was judged by (S25), from its ``Duel.judged_under``.

    **NULL means** :data:`DEFAULT_VERDICT_RULES`: a duel row written before S25 recorded no
    version it could be backfilled from, and every duel decided before then was decided by
    exactly those rules (no version stated others). The one place that says so. Never the
    current version: a past verdict is read under the rules it was reached by."""
    return verdict_rules(judged_under) if judged_under else DEFAULT_VERDICT_RULES


def linear_ramp_legs(spec: dict) -> dict[str, float]:
    """``{crown key: best}`` for every crown leg whose ``best`` threshold is not positive —
    the legs `scoring.engine._normalize` scores on a LINEAR ramp instead of the perceptual
    log curve (it takes the log branch only when ``best > 0``). Empty == every leg is
    perception-calibrated. Asserted for the current version at import."""
    assignments = spec.get("assignments") or {}
    out: dict[str, float] = {}
    for key in (spec.get("overall") or {}).get("metrics") or []:
        best = (assignments.get(key) or {}).get("best")
        if best is None or float(best) <= 0:
            out[key] = float(best) if best is not None else 0.0
    return out


# Invariant: every crown leg of the CURRENT version sits on the perceptual log curve. A
# ``best`` of 0 is a silent fall-back to a linear ramp (`_normalize`), which is how the
# v13–v16 smoothness leg came to be the one crown leg not calibrated to perception at all
# (the review's M3/R5). History keeps its ramps — a published version is never rewritten.
assert not linear_ramp_legs(METHODOLOGY_REGISTRY[CURRENT_METHODOLOGY]), (
    "the current methodology's crown has a leg on a linear ramp (best <= 0): "
    f"{linear_ramp_legs(METHODOLOGY_REGISTRY[CURRENT_METHODOLOGY])}"
)


def build_definition_from_spec(spec: dict) -> dict:
    """Build a full frozen definition from a registry spec + the metric catalog."""
    assignments = spec.get("assignments", {})
    overall = spec.get("overall") or {}
    # One universal `required` set, materialized onto the metric entries so the frozen
    # snapshot is self-describing: the Overall (a.k.a. *crown*) metrics this version
    # requires (``overall.required``) plus any axis metric explicitly flagged required.
    # Overall == Crown == required — the metrics that compute the headline roll-up are
    # exactly the ones a run must carry. ``comparability``, the Methodology view, and the
    # re-grade all read this one field via ``required_metric_keys``.
    required_keys = set(overall.get("required") or [])
    required_keys |= {k for k, a in assignments.items() if a.get("required")}
    out_metrics: list[dict] = []
    for m in metrics_mod.METRICS:
        a = assignments.get(m.key)
        if a is not None:
            out_metrics.append(
                {
                    "key": m.key, "axis": a["axis"], "plugin": m.plugin,
                    "source_key": m.source_key, "label": m.label,
                    "description": m.description, "unit": m.unit,
                    "weight": a["weight"], "best": a.get("best"), "worst": a.get("worst"),
                    "higher_is_better": m.higher_is_better,
                    "required": m.key in required_keys, "order": metrics_mod._order(m.key),
                }
            )
        else:  # not scored under this version — carried as a display-only diagnostic
            out_metrics.append(
                {
                    "key": m.key, "axis": None, "plugin": m.plugin,
                    "source_key": m.source_key, "label": m.label,
                    "description": m.description, "unit": m.unit, "weight": 0.0,
                    "best": m.best, "worst": m.worst, "higher_is_better": m.higher_is_better,
                    "required": False, "order": metrics_mod._order(m.key),
                }
            )
    out_metrics.sort(key=lambda x: x["order"])
    definition = {"axes": spec["axes"], "metrics": out_metrics}
    if spec.get("overall"):  # first-class Overall spec (v5+), carried into the frozen def
        definition["overall"] = spec["overall"]
    if spec.get("ranking"):  # how the ranking reads the record (v19+); absent = "all"
        definition["ranking"] = copy.deepcopy(spec["ranking"])
    if "judgement" in spec:  # who decides the crown, with every number (v21+); absent = settings
        definition["judgement"] = copy.deepcopy(spec["judgement"])
    return definition


# ── The collection: which sites a methodology measures ───────────────────────────────
#
# A methodology is "how raw becomes a score", and the site list decides what the raw IS:
# every browser metric is the mean over the URLs loaded, so a run against two sites and a
# run against three are measurements of different things, however faithful the derivation.
# That used to be invisible — the URL list lived in config, nothing stamped it on a run,
# and old and new runs pooled into the same profiles. The site list is therefore part of
# the methodology: a change is a new version (`publish_sites`), the runner reads the lists
# from the current version so config can't drift from it, every run is stamped with the
# site set it was configured with, and `comparability` quarantines a run whose set differs
# from the version's — kept, shown as legacy, out of the standings — like any run missing a
# crown metric. Code-shipped versions carry no list (sites are a deployment's choice, not
# the rubric's); the choice rides in a DB fork and is carried forward when a new code
# version is adopted, so a deploy never silently reverts it.

COLLECTION_KEY = "collection"

# The browser-config keys that decide WHAT PAGE a site serves — the client the load is
# measured as. A site hands a headless shell, a phone-sized viewport or an automated client
# a different page (or a challenge page) than it hands a person, so two runs of the same
# URL as different clients are, like two site lists, measurements of different things. The
# client is therefore the second half of the collection: declared by the version, overlaid
# onto every run, stamped, and quarantined under its own token when it differs.
CLIENT_FIELDS = (
    "headless_mode", "hide_automation", "user_agent", "viewport", "locale", "timezone_id",
    # The protocol the pages are fetched over is part of the client too: with `http3` on
    # PathBrain FORCES QUIC onto every listed origin, so an origin without HTTP/3 fails
    # outright and one with it is measured on a path a fresh visit never takes.
    "http3",
)


def _site_set_hash(browser_urls: list[str], http_urls: list[str]) -> str:
    payload = json.dumps([sorted(browser_urls), sorted(http_urls)], separators=(",", ":"))
    return hashlib.sha1(payload.encode()).hexdigest()[:12]


def _client_hash(client: dict) -> str:
    payload = json.dumps(client, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha1(payload.encode()).hexdigest()[:12]


def _urls(section: dict | None) -> list[str]:
    return [str(u).strip() for u in ((section or {}).get("urls") or []) if str(u).strip()]


def client_from_config(browser: dict | None) -> dict:
    """The normalized client block of a browser config section — the same shape whether it
    comes from config, a declaration, or a request body, so the hash is representation-free
    (``"1920"`` and ``1920`` are one viewport; a stray space in a locale is not a new client).
    ``user_agent`` ``"auto"`` is kept symbolic: it resolves to the bundled Chromium's major
    version at run time, which is the image's choice rather than the methodology's."""
    b = browser or {}
    mode = str(b.get("headless_mode", "new") or "new").strip().lower()
    vp = b.get("viewport") or {}
    try:
        width, height = int(vp.get("width") or 0), int(vp.get("height") or 0)
    except (TypeError, ValueError, AttributeError):
        width = height = 0
    ua = b.get("user_agent", "auto")
    ua = "auto" if ua is None else str(ua).strip()
    return {
        "headless_mode": "legacy" if mode == "legacy" else "new",
        "hide_automation": bool(b.get("hide_automation", True)),
        "user_agent": ua,
        "viewport": {"width": width, "height": height} if width > 0 and height > 0 else None,
        "locale": str(b.get("locale") or "").strip(),
        "timezone_id": str(b.get("timezone_id") or "").strip(),
        "http3": bool(b.get("http3", False)),
    }


def site_set_from_config(config: dict | None) -> str | None:
    """The site-set stamp of a run: a hash of the browser + HTTP URL lists it was configured
    with (`Run.config_used`). ``None`` when the config carries no URL list at all."""
    if not config:
        return None
    browser, http = _urls(config.get("browser")), _urls(config.get("http"))
    if not browser and not http:
        return None
    return _site_set_hash(browser, http)


def client_set_from_config(config: dict | None) -> str | None:
    """The client stamp of a run: a hash of the browser client it was configured as
    (`Run.config_used`). ``None`` when the config has no browser section at all — a run
    that never recorded what it measured as, which a declaring version quarantines."""
    if not config or not isinstance(config.get("browser"), dict):
        return None
    return _client_hash(client_from_config(config.get("browser")))


def collection_from_lists(
    browser_urls: list[str], http_urls: list[str], client: dict | None = None
) -> dict:
    browser = [u.strip() for u in browser_urls if u and u.strip()]
    http = [u.strip() for u in http_urls if u and u.strip()]
    out = {
        "browser_urls": browser,
        "http_urls": http,
        "site_set": _site_set_hash(browser, http),
    }
    if client is not None:
        normalized = client_from_config(client)
        out["client"] = normalized
        out["client_set"] = _client_hash(normalized)
    return out


def collection_hash(c: dict) -> str:
    """The identity of a whole collection — sites AND client — for the version name's
    ``+sites-<hash>`` segment, so a client-only change forks a distinct version too."""
    parts = [str(c.get("site_set") or ""), str(c.get("client_set") or "")]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def collection(definition: dict | None) -> dict | None:
    """The site lists (+ client) a methodology declares, or ``None`` for a version that
    measures whatever config says (every code-shipped version before a site publish)."""
    c = (definition or {}).get(COLLECTION_KEY)
    return c if isinstance(c, dict) and c.get("site_set") else None


def definition_condition(definition: dict | None) -> str | None:
    """The load condition a version declares (`background_load.condition_of`), or ``None``
    for a version that admits runs under any condition (every version before loaded tests)."""
    if not definition or "condition" not in definition or not definition["condition"]:
        return None
    return str(definition["condition"])


def definition_site_set(definition: dict | None) -> str | None:
    c = collection(definition)
    return c.get("site_set") if c else None


def definition_client_set(definition: dict | None) -> str | None:
    """The client a version declares, or ``None`` for a version published before the
    client became part of the collection (it ignores the client stamp, as a version with
    no sites ignores the site stamp)."""
    c = collection(definition)
    return c.get("client_set") if c and c.get("client_set") else None


def _strip_sites_suffix(version: str) -> str:
    """``v15+fcp-best150+sites-abc`` → ``v15+fcp-best150``: a site publish replaces the site
    segment rather than chaining a new one every time the list changes."""
    return "+".join(part for part in version.split("+") if not part.startswith("sites-"))


def _client_diff(before: dict | None, after: dict) -> list[str]:
    """``["viewport: 800×600 → 1920×1080", …]`` — the client fields that changed."""
    out: list[str] = []
    for key in CLIENT_FIELDS:
        a = (before or {}).get(key)
        b = after.get(key)
        if a == b:
            continue

        def _fmt(v):
            if isinstance(v, dict):
                return f"{v.get('width')}×{v.get('height')}"
            return "—" if v in (None, "") else str(v)

        out.append(f"{key}: {_fmt(a)} → {_fmt(b)}")
    return out


def publish_sites(
    session: Session,
    browser_urls: list[str],
    http_urls: list[str] | None = None,
    client: dict | None = None,
) -> tuple[Methodology, dict]:
    """Publish the current methodology with a new site list — and/or a new browser client —
    as a **new version**, point the runtime at it, and write both into config so every
    reader agrees.

    ``client`` is the browser client block (``CLIENT_FIELDS``); omitted, the config's
    current client is declared, so every version published from here on owns the whole
    instrument: what was loaded, and as what. Returns ``(row, info)``; ``info["changed"]``
    is False when sites and client both already match the current version (nothing
    published). Caller commits and kicks the re-grade."""
    config = get_config(session)
    base = ensure_current_methodology(session, config)
    base_def = base.definition or {}
    if http_urls is None:
        http_urls = _urls(config.get("http"))
    if client is None:
        client = client_from_config(config.get("browser"))
    new_collection = collection_from_lists(browser_urls, http_urls, client)
    if not new_collection["browser_urls"]:
        raise ValueError("at least one browser URL is required")
    old = collection(base_def)
    if (
        old
        and old.get("site_set") == new_collection["site_set"]
        and old.get("client_set") == new_collection["client_set"]
    ):
        return base, {"changed": False, "version": base.version, "added": [], "removed": [],
                      "client_changes": []}

    # Diff for the changelog, against the version's own list when it has one, else against
    # what config was measuring (the implicit list every earlier run used).
    before = set(old["browser_urls"] + old["http_urls"]) if old else set(_urls(config.get("browser")) + _urls(config.get("http")))
    after = set(new_collection["browser_urls"] + new_collection["http_urls"])
    added, removed = sorted(after - before), sorted(before - after)
    # The client likewise: against the version's declared client when it has one, else the
    # client config was measuring as (what every earlier run implicitly used).
    prior_client = (old or {}).get("client") if old and old.get("client") else client_from_config(config.get("browser"))
    client_changes = _client_diff(prior_client, new_collection["client"])

    new_def = copy.deepcopy(base_def)
    new_def[COLLECTION_KEY] = new_collection
    new_version = f"{_strip_sites_suffix(base.version)}+sites-{collection_hash(new_collection)}"
    site_change = ", ".join([f"+{u}" for u in added] + [f"−{u}" for u in removed])
    parts = []
    if site_change or not old:
        parts.append(f"Sites changed ({site_change or 'reordered'})")
    if client_changes:
        parts.append(f"Client changed ({'; '.join(client_changes)})")
    notes = (
        f"{'. '.join(parts) or 'Collection re-declared'}, forked from {base.version}. Runs "
        f"measured against a different site set, or as a different browser client, are "
        f"quarantined as incomparable under this version."
    )
    row = session.get(Methodology, new_version)
    if row is None:
        row = Methodology(
            version=new_version,
            rubric_version=base.rubric_version,
            derivation_version=base.derivation_version,
            notes=notes,
            definition=new_def,
            is_current=True,
        )
        session.add(row)
    else:  # re-issue: the same list published again after something else was current
        row.definition = new_def
        row.notes = notes
        row.is_current = True
    for other in session.scalars(select(Methodology).where(Methodology.version != new_version)):
        other.is_current = False
    # Config carries the same lists, so the Config page, the plugins and the stamp all read
    # one answer; the runner overlays from the version anyway, as the belt and braces.
    save_config(session, {
        "methodology_version": new_version,
        "browser": {"urls": list(new_collection["browser_urls"]), **_client_config(new_collection["client"])},
        "http": {"urls": list(new_collection["http_urls"])},
    })
    log.info("Published %s (%s)", new_version, notes)
    return row, {"changed": True, "version": new_version, "added": added, "removed": removed,
                 "client_changes": client_changes}


# The one judgement number Josh flips from the crown card: whether SQM off may hold the
# crown. It changes who may crown, never how a run is graded, so its fork keeps the base's
# scale (`scale_of`) and the re-grade copies scores instead of recomputing them.
UNSHAPED_CROWN_SEGMENT = "sqm-off-may-crown"


def _strip_unshaped_segment(version: str) -> str:
    return "+".join(part for part in version.split("+") if part != UNSHAPED_CROWN_SEGMENT)


def publish_unshaped_crown(session: Session, allow: bool) -> tuple[Methodology, Mapping[str, object]]:
    """Publish the current methodology with ``allow_unshaped_crown`` set to ``allow``, as a
    version of its own (``…+sqm-off-may-crown`` when allowed, the base when not), and point
    the runtime at it, so the ring, the crown, Auto-apply and every view read one value and
    the history shows when it changed. Only a version that states a judgement block can be
    published this way. Returns ``(row, info)``; ``info["changed"]`` is False when the
    current version already says ``allow``. Caller commits and kicks the re-grade."""
    config = get_config(session)
    base = ensure_current_methodology(session, config)
    base_def = base.definition or {}
    if "judgement" not in base_def:
        raise ValueError(f"{base.version} states no judgement block, so who may crown is a setting, not this switch")
    if bool(base_def["judgement"]["allow_unshaped_crown"]) == bool(allow):
        return base, {"changed": False, "version": base.version, "allow_unshaped_crown": bool(allow)}
    new_def = copy.deepcopy(base_def)
    new_def["judgement"]["allow_unshaped_crown"] = bool(allow)
    root = _strip_unshaped_segment(base.version)
    new_version = f"{root}+{UNSHAPED_CROWN_SEGMENT}" if allow else root
    notes = (
        f"SQM off {'may' if allow else 'may not'} hold the crown, from {base.version}. It races "
        "either way. Grading is unchanged, so scores carry over."
    )
    row = session.scalar(select(Methodology).where(Methodology.version == new_version))
    if row is None:
        row = Methodology(
            version=new_version,
            rubric_version=base.rubric_version,
            derivation_version=base.derivation_version,
            notes=notes,
            definition=new_def,
            is_current=True,
        )
        session.add(row)
    else:  # flipped back: the version it was before
        row.definition = new_def
        row.is_current = True
    for other in session.scalars(select(Methodology).where(Methodology.version != new_version)):
        other.is_current = False
    save_config(session, {"methodology_version": new_version})
    log.info("Published %s (%s)", new_version, notes)
    return row, {"changed": True, "version": new_version, "allow_unshaped_crown": bool(allow)}


# The crown measure Josh picks on the crown card: what the overnight ring scores head to
# head. The ring stays the judge either way and a win is still a win; the pick changes only
# what a leg's Overall counts. "fastest_on_paper" is first paint and main content alone
# (FCP and LCP, equal weight); "speed_smoothness" is the base version's own Overall (today
# FCP, LCP and delivery cadence). A different Overall is a different scale, so the fork
# (``…+fastest-on-paper``) is its own version: the re-grade recomputes every run, and the
# ring's ledger re-reads every past round from its legs under it (`duel` re-grade). Past
# match results stand as decided.
CROWN_MEASURES = ("speed_smoothness", "fastest_on_paper")
CROWN_MEASURE_SEGMENT = "fastest-on-paper"
FASTEST_ON_PAPER_OVERALL = {
    "method": "weighted",
    "metrics": ["fcp", "lcp"],
    "required": ["fcp", "lcp"],
    "weights": {"fcp": 1.0, "lcp": 1.0},
}


def crown_measure(version: str | None) -> str:
    """Which crown measure ``version`` scores the ring on (`CROWN_MEASURES`)."""
    parts = str(version or "").split("+")
    return "fastest_on_paper" if CROWN_MEASURE_SEGMENT in parts else "speed_smoothness"


def _with_measure_segment(version: str, measure: str) -> str:
    """``version`` with the crown-measure segment set for ``measure``: placed right after the
    root and any grading forks, before ``+sqm-off-may-crown`` (who may crown), so the two
    switches compose in one order whichever is flipped first."""
    parts = [p for p in version.split("+") if p != CROWN_MEASURE_SEGMENT]
    tail = [p for p in parts if p == UNSHAPED_CROWN_SEGMENT]
    head = [p for p in parts if p != UNSHAPED_CROWN_SEGMENT]
    if measure == "fastest_on_paper":
        head.append(CROWN_MEASURE_SEGMENT)
    return "+".join(head + tail)


def publish_crown_measure(session: Session, measure: str) -> tuple[Methodology, Mapping[str, object]]:
    """Publish the current methodology with its Overall set to ``measure`` (`CROWN_MEASURES`),
    as a version of its own (``…+fastest-on-paper`` for fastest on paper, the version without
    it for speed plus smoothness), and point the runtime at it, so the ring scores head to
    head on that measure and the crown, Auto-apply and every view read one value. The
    judgement block (the ring decides, a win is a win, the budget, SQM off) is carried over
    unchanged. Only a version that states a judgement block can be published this way.
    Returns ``(row, info)``; ``info["changed"]`` is False when the current version already
    scores ``measure``. Caller commits and kicks the re-grade (a new scale: it recomputes)."""
    if measure not in CROWN_MEASURES:
        raise ValueError(f"crown measure must be one of {', '.join(CROWN_MEASURES)}")
    config = get_config(session)
    base = ensure_current_methodology(session, config)
    base_def = base.definition or {}
    if "judgement" not in base_def:
        raise ValueError(f"{base.version} states no judgement block, so the ring does not crown under it")
    if crown_measure(base.version) == measure:
        return base, {"changed": False, "version": base.version, "crown_measure": measure}
    new_version = _with_measure_segment(base.version, measure)
    new_def = copy.deepcopy(base_def)
    if measure == "fastest_on_paper":
        new_def["overall"] = copy.deepcopy(FASTEST_ON_PAPER_OVERALL)
    else:
        # Back to the Overall the version without the segment grades on: its stored row when
        # one exists, else the registry spec it was built from.
        prior = session.scalar(select(Methodology).where(Methodology.version == new_version))
        root = new_version.split("+")[0]
        if prior is not None and prior.definition:
            source = prior.definition
        else:
            source = METHODOLOGY_REGISTRY[root] if root in METHODOLOGY_REGISTRY else {}
        if "overall" not in source:
            raise ValueError(f"cannot find the speed-plus-smoothness Overall for {new_version}")
        new_def["overall"] = copy.deepcopy(source["overall"])
    label = "fastest on paper (FCP and LCP)" if measure == "fastest_on_paper" else "speed plus smoothness"
    notes = (
        f"The overnight ring scores head to head on {label}, from {base.version}. The ring still "
        "decides the crown and a win is a win. A new Overall is a new scale: runs re-grade and "
        "past ring rounds are re-read under it; past match results stand."
    )
    row = session.scalar(select(Methodology).where(Methodology.version == new_version))
    if row is None:
        row = Methodology(
            version=new_version,
            rubric_version=base.rubric_version,
            derivation_version=base.derivation_version,
            notes=notes,
            definition=new_def,
            is_current=True,
        )
        session.add(row)
    else:  # flipped back: the version it was before
        row.definition = new_def
        row.is_current = True
    for other in session.scalars(select(Methodology).where(Methodology.version != new_version)):
        other.is_current = False
    save_config(session, {"methodology_version": new_version})
    log.info("Published %s (%s)", new_version, notes)
    return row, {"changed": True, "version": new_version, "crown_measure": measure}


def _client_config(client: dict) -> dict:
    """A declared client block as browser-config keys (the config form of the same fields:
    a viewport of ``None`` is written as 0×0, which the plugin reads as "Playwright's default")."""
    out = {k: client.get(k) for k in CLIENT_FIELDS}
    if not isinstance(out.get("viewport"), dict):
        out["viewport"] = {"width": 0, "height": 0}
    return out


def apply_collection(config: dict, definition: dict | None) -> dict:
    """The config a run should measure under: ``config`` with the URL lists — and the
    browser client, when declared — overlaid from the methodology's collection, when it
    declares one. Returns a new dict."""
    c = collection(definition)
    if not c:
        return config
    out = dict(config)
    # Both lists, always — the stamp a run gets (`site_set_from_config`) hashes both, so
    # keeping config's HTTP list where the version declares none would stamp every run
    # with a set the version never declared and quarantine all of them.
    browser = {**(config.get("browser") or {}), "urls": list(c["browser_urls"])}
    if c.get("client"):
        # Same reasoning for the client: the stamp hashes what the run was configured as,
        # so it is the version's client that is measured, not whatever config drifted to.
        browser.update(_client_config(c["client"]))
    out["browser"] = browser
    out["http"] = {**(config.get("http") or {}), "urls": list(c.get("http_urls") or [])}
    return out


def overall_from_definition(definition: dict, subscores: dict | None) -> float | None:
    """The methodology's first-class Overall for one run: the corner over its feel-trinity
    metric subscores, per the version's ``overall`` spec. Requires the spec's ``required``
    metrics and folds in the rest when present. Returns None if the version has no overall
    spec (pre-v5) or a required metric is missing — so grading and crowning derive the
    headline number from one versioned definition."""
    spec = (definition or {}).get("overall") or {}
    metrics = spec.get("metrics") or []
    required = spec.get("required") or []
    sub = subscores or {}
    if not metrics or any(sub.get(k) is None for k in required):
        return None
    # The combine method lives in the spec, so the crown formula is a methodology property, not
    # code: ``weighted`` = weight-averaged calibrated subscores (magnitude-aware); anything else
    # (default) = the √k corner (intersection). A new methodology swaps the method here, nothing else.
    if spec.get("method") == "weighted":
        weights = spec.get("weights") or {}
        return weighted_score([(sub.get(k), float(weights.get(k, 1.0))) for k in metrics])
    return corner_score([sub.get(k) for k in metrics if sub.get(k) is not None])


def overall_weights(definition: dict) -> dict:
    """The crown's per-metric weights from the methodology's ``overall`` spec (empty for a
    corner/percentile method, which is unweighted). The single source the crown wiring reads,
    so weights are a methodology property — change them there, not in the ranking code."""
    return dict(((definition or {}).get("overall") or {}).get("weights") or {})


def overall_method(definition: dict) -> str:
    """The crown's combine method (``corner`` default | ``weighted``) — read by the settings/crown
    layer so it ranks with the same rule the persisted per-run Overall was graded under."""
    return str(((definition or {}).get("overall") or {}).get("method") or "corner")


def pooled_read(definition: dict | None) -> str:
    """How this methodology's ranking reads the pooled record: ``"all"`` (one median per
    profile over everything, the default and every version before v19) or ``"epochs"`` (per
    instrument era, on the newest era's scale). The one accessor; a fork copies it."""
    read = str(((definition or {}).get("ranking") or {}).get("pooled_read") or "all")
    return read if read in POOLED_READS else "all"


def crown_within_speed_budget(definition: dict | None) -> bool:
    """Whether this methodology keeps the crown within the speed budget (v20+): a profile
    clearly slower than the field's fastest LCP or FCP by more than the budget allows is not
    eligible for the crown, so the crown and the profile Auto-apply follows are one. False
    for every version before v20. The one accessor; a fork copies it."""
    return bool(((definition or {}).get("ranking") or {}).get("crown_within_speed_budget"))


def scale_of(version: str | None) -> str | None:
    """The version whose Overall scale ``version`` grades on: itself, or the registry version
    it declares ``same_scale_as`` (a read-only change such as v19 over v17). A fork
    (``base+…``) changes what is graded, so it is always its own scale, except the
    ``+sqm-off-may-crown`` segment, which changes only who may hold the crown."""
    if version is None:
        return None
    version = _strip_unshaped_segment(str(version))  # who may crown is not how runs grade
    spec = METHODOLOGY_REGISTRY.get(version) or {}
    return str(spec.get("same_scale_as") or version)


def same_scale(a: str | None, b: str | None) -> bool:
    """Whether a duel round fought under ``a`` can be added to rounds read under ``b``:
    the same version, or two versions that grade every run alike (`scale_of`)."""
    if a is None or b is None:
        return a == b
    return scale_of(a) == scale_of(b)


def judgement(version: str, definition: dict | None, config: dict | None) -> Judgement:
    """Every number that decides the crown under ``version`` (`domain.judgement.Judgement`).

    A version whose definition states a ``judgement`` block is read from that block alone
    (``source == "methodology"``): no setting or constant can move its crown. A version that
    states none (v20 and earlier) is read exactly as it always was, from the settings and
    constants that held these numbers (``source == "settings"``), so reading through here
    changes nothing for it. The one accessor; callers never read these numbers elsewhere."""
    block = (definition or {})["judgement"] if "judgement" in (definition or {}) else None
    if block is not None:
        problems = judgement_problems(block)
        if problems:
            raise ValueError(f"methodology {version}: judgement block: {'; '.join(problems)}")
        budget = block["speed_budget"]
        return Judgement(
            version=str(version),
            source="methodology",
            crowned_by=str(block["crowned_by"]),
            ring_crown_rule=str(block["ring_crown_rule"]),
            ring_min_margin=float(block["ring_min_margin"]),
            tie_sigma=float(block["tie_sigma"]),
            tie_min_margin=float(block["tie_min_margin"]),
            min_ring_rounds=int(block["min_ring_rounds"]),
            speed_budget=SpeedBudget(
                enabled=bool(budget["enabled"]),
                lcp_pct=float(budget["lcp_pct"]),
                fcp_pct=float(budget["fcp_pct"]),
            ),
            budget_judged_on=str(block["budget_judged_on"]),
            allow_unshaped_crown=bool(block["allow_unshaped_crown"]),
        )
    return _judgement_from_settings(str(version), config or {})


def current_judgement(session: Session) -> Judgement:
    """`judgement` under the current methodology, for a reader that has only a session."""
    config = get_config(session)
    row = ensure_current_methodology(session, config)
    return judgement(row.version, row.definition or {}, config)


def _judgement_from_settings(version: str, config: dict) -> Judgement:
    """A version with no judgement block, read where each number has always lived. Each
    line mirrors today's reader exactly, defaults included, so nothing moves."""
    from .crowning import speed_budget  # lazy: both import this module
    from .duel import crown_rule
    from .overall_ranking import MIN_RING_ROUNDS_FOR_CROWN

    corr = config["correlation"] if "correlation" in config and isinstance(config["correlation"], dict) else {}
    ring = config["duel"] if "duel" in config and isinstance(config["duel"], dict) else {}
    budget = speed_budget(config)
    return Judgement(
        version=version,
        source="settings",
        crowned_by="policy",
        ring_crown_rule=crown_rule(ring),
        ring_min_margin=float((ring["min_margin"] if "min_margin" in ring else 1.0) or 0.0),
        tie_sigma=float((corr["crown_tie_sigma"] if "crown_tie_sigma" in corr else None) or 2.0),
        tie_min_margin=float(
            (corr["crown_tie_min_margin"] if "crown_tie_min_margin" in corr else None) or 0.0
        ),
        min_ring_rounds=MIN_RING_ROUNDS_FOR_CROWN,
        speed_budget=SpeedBudget(
            enabled=bool(budget["enabled"]),
            lcp_pct=float(budget["lcp_pct"]),
            fcp_pct=float(budget["fcp_pct"]),
        ),
        budget_judged_on="pooled",
        allow_unshaped_crown=False,
    )


def required_metric_keys(definition: dict) -> list[str]:
    """The single, canonical **required** set for a methodology — the one field referenced
    everywhere (comparability, the Methodology view, the re-grade) instead of each call site
    re-deriving it.

        required = metrics flagged ``required`` in the definition  ∪  the Overall (a.k.a.
        *crown*) metrics the version's ``overall`` spec marks required.

    Overall == Crown == required: the metrics that compute the headline roll-up are exactly
    the metrics a run must carry, or it can't reproduce this methodology's score and is
    quarantined as ``incomparable``. The union (rather than reading only the materialized
    per-metric flag) keeps this correct for definitions snapshotted before the flag was
    materialized onto crown metrics. Order-preserved, de-duplicated, limited to metrics the
    definition actually declares."""
    metrics = (definition or {}).get("metrics", [])
    known = {m["key"] for m in metrics}
    flagged = [m["key"] for m in metrics if m.get("required")]
    _, overall_required = overall_metrics(definition)
    return list(dict.fromkeys(flagged + [k for k in overall_required if k in known]))


def required_plugins(definition: dict) -> set[str]:
    """The plugins that supply a methodology's **required** metrics — i.e. what a run must
    measure to be scorable under it (under v13+ that is the browser alone: the crown is
    FCP × LCP × network_stall_all). Read from the one metric registry, so a future crown
    metric from another plugin pulls that plugin in with no call-site edit."""
    from .metrics import all_metric_sources

    sources = all_metric_sources()
    return {sources[k][0] for k in required_metric_keys(definition) if k in sources}


def is_comparable(score) -> bool:
    """The single predicate every scored view filters on: a run is comparable under a
    methodology iff its Score isn't ``incomparable`` (its raw supplied every required
    metric). Centralizing it means an incomparable run can't leak a headline number into a
    view that simply forgot the filter. ``None`` (no score) → not comparable."""
    return score is not None and getattr(score, "comparability", None) != "incomparable"


def overall_metrics(definition: dict) -> tuple[list[str], list[str]]:
    """The crown's ``(metrics, required)`` keys from a methodology's ``overall`` spec —
    the single source of truth for which metric subscores the Overall corners over. The
    settings/crown layer reads this so the persisted Overall, the live fallback, the
    challenger's optimistic estimate, and the per-metric spreads never diverge. Empty
    lists for a pre-v5 definition with no overall spec."""
    spec = (definition or {}).get("overall") or {}
    return list(spec.get("metrics") or []), list(spec.get("required") or [])


#: The registry version whose crown a definition with no ``overall`` spec ranks by: one of
#: v1–v4 pinned in config, or a version id the registry does not hold (built from the live
#: catalog, which carries no overall spec). Its legs (FCP, total stall, load event) are the
#: set the settings view has always fallen back to, so moving the fallback here changes
#: nothing anyone sees.
LEGACY_CROWN_VERSION = "speed-smoothness-v6"


def ranking_crown(definition: dict | None) -> tuple[list[str], list[str]]:
    """The crown ``(metrics, required)`` the profile ranking corners over for a definition:
    its own ``overall`` spec, or, when it has none, ``LEGACY_CROWN_VERSION``'s."""
    metrics, required = overall_metrics(definition or {})
    if metrics:
        return metrics, required
    return overall_metrics(build_definition_from_spec(METHODOLOGY_REGISTRY[LEGACY_CROWN_VERSION]))


def crown_keys(version: str = CURRENT_METHODOLOGY) -> tuple[str, ...]:
    """The crown legs of a registry version as **browser source keys** (``fcp_ms``,
    ``lcp_ms``, …), in the order its ``overall`` spec lists them — the names the raw browser
    readings and the instrument audits use. Crown legs that are not browser readings are
    left out. Empty for a version the registry does not hold (a GUI-published one) or one
    with no overall spec. Published versions are frozen, so the answer never changes."""
    return tuple(
        m["source_key"] for m in _crown_entries(version)
        if m.get("plugin") == "browser" and m.get("source_key")
    )


def crown_metric_keys(version: str = CURRENT_METHODOLOGY, *, unit: str | None = None) -> tuple[str, ...]:
    """The crown legs of a registry version as **metric keys** (``fcp``, ``lcp``, …), in
    the order its ``overall`` spec lists them; with ``unit``, only the legs measured in it
    (``unit="ms"`` keeps the timings and drops a unitless leg like ``cadence_cov``). Empty
    for a version the registry does not hold."""
    return tuple(
        m["key"] for m in _crown_entries(version)
        if unit is None or (m.get("unit") or "") == unit
    )


def _crown_entries(version: str) -> list[dict]:
    """The frozen definition's metric entries for a registry version's crown, in crown order."""
    spec = METHODOLOGY_REGISTRY.get(version)
    if not spec:
        return []
    definition = build_definition_from_spec(spec)
    keys, _required = overall_metrics(definition)
    by_key = {m["key"]: m for m in definition.get("metrics", []) if isinstance(m, dict)}
    return [by_key[k] for k in keys if k in by_key]


def _effective(m: metrics_mod.MetricDef, config: dict) -> tuple[float, float | None, float | None]:
    """A metric's weight + best/worst thresholds, with stored config overriding the
    registry defaults (so a snapshot reflects *this instance's* actual rubric)."""
    if m.axis == SOPS:
        weight = (config.get("weights") or {}).get(m.key, m.weight)
        thr = (config.get("thresholds") or {}).get(m.key) or {}
    elif m.axis == COMPLETION:
        weight = (config.get("completion_weights") or {}).get(m.key, m.weight)
        thr = (config.get("completion_thresholds") or {}).get(m.key) or {}
    else:  # display-only — not scored
        weight, thr = 0.0, {}
    return weight, thr.get("best", m.best), thr.get("worst", m.worst)


def build_definition(config: dict) -> dict:
    """The full frozen catalog + rubric for the current registry and config.

    Self-contained: axes plus every metric with its effective weight/thresholds,
    unit, label, and whether it's ``required`` (a run lacking a required metric
    can't be scored *exactly* under this methodology — drives comparability)."""
    axes = [{"key": axis, **meta} for axis, meta in AXIS_META.items()]
    out_metrics: list[dict] = []
    for m in metrics_mod.METRICS:
        weight, best, worst = _effective(m, config)
        out_metrics.append(
            {
                "key": m.key,
                "axis": m.axis,
                "plugin": m.plugin,
                "source_key": m.source_key,
                "label": m.label,
                "description": m.description,
                "unit": m.unit,
                "weight": weight,
                "best": best,
                "worst": worst,
                "higher_is_better": m.higher_is_better,
                # A run missing a `required` metric isn't exactly-scorable here.
                "required": m.marks_latest,
                "order": metrics_mod._order(m.key),
            }
        )
    out_metrics.sort(key=lambda x: x["order"])
    return {"axes": axes, "metrics": out_metrics}


def current_version(config: dict) -> str:
    """The methodology version id new runs are scored under.

    Defaults to ``CURRENT_METHODOLOGY``; an explicit ``methodology_version`` in config
    overrides it (lets an instance pin a version, and keeps tests isolated)."""
    return str((config or {}).get("methodology_version") or CURRENT_METHODOLOGY)


def ensure_current_methodology(session: Session, config: dict, notes: str | None = None) -> Methodology:
    """Record the current methodology if not already stored, and mark it current.

    Snapshots the definition the *first* time a version is seen — from the registry
    spec when one exists, else from the live catalog+config (legacy bootstrap) — and
    never edits it afterward (append-only). Flips ``is_current`` so exactly one row is
    the published-now methodology. Idempotent."""
    version = current_version(config)
    row = session.get(Methodology, version)
    if row is None:
        spec = METHODOLOGY_REGISTRY.get(version)
        definition = build_definition_from_spec(spec) if spec else build_definition(config)
        derivation = spec["derivation_version"] if spec else DERIVATION_VERSION
        row_notes = spec.get("notes") if spec else notes
        # Carry the site list forward. A code-shipped version knows nothing about this
        # deployment's sites; if the version it replaces declared a list, adopting the new
        # rubric must not silently revert the sites to config defaults (`publish_sites`
        # writes them to config too, so in practice they match — but the declaration is
        # what comparability enforces, and it has to be on the new version to enforce it).
        previous = session.scalar(select(Methodology).where(Methodology.is_current.is_(True)))
        inherited = collection(previous.definition if previous else None)
        if inherited and not collection(definition):
            definition = {**definition, COLLECTION_KEY: copy.deepcopy(inherited)}
            row_notes = (row_notes or "") + (
                f" Site list carried forward from {previous.version}."
            )
        row = Methodology(
            version=version,
            rubric_version=version,
            derivation_version=derivation,
            notes=row_notes,
            definition=definition,
            is_current=True,
        )
        session.add(row)
        log.info("Recorded methodology %s (derivation %s)", version, derivation)
    # Exactly one current: clear the flag on every other version.
    for other in session.scalars(select(Methodology).where(Methodology.version != version)):
        other.is_current = False
    row.is_current = True
    session.commit()
    return row


def supersede_stale_methodology_pin(session: Session, config: dict) -> str | None:
    """Drop a stale re-anchor pin so a newly-shipped code methodology takes over on deploy.

    The GUI re-anchor endpoint (``POST /api/methodologies/reanchor``) pins
    ``config.methodology_version`` to a *fork* of whatever methodology was current at the
    time — e.g. ``speed-smoothness-v6+fcp-best150``. That pin otherwise outlives the deploy
    that bumps ``CURRENT_METHODOLOGY``, so ``current_version`` keeps returning the old fork
    and a freshly-published methodology (say v7) never becomes current — the instance is
    permanently frozen on the old rubric.

    A fork pin whose base (the part before ``+``) is no longer ``CURRENT_METHODOLOGY`` was
    forked from a now-superseded methodology, so we clear it and let the code-published
    version take over. Left untouched: a bare (non-fork) pin — a deliberate operator choice
    to hold a version — and a re-anchor fork of the *current* base (still valid, keep it
    until the next methodology ships). Returns the cleared pin, if any."""
    pin = (config or {}).get("methodology_version")
    if not pin or "+" not in str(pin):
        return None  # unset, or a deliberate bare version pin — respect it
    if str(pin).split("+", 1)[0] == CURRENT_METHODOLOGY:
        return None  # a re-anchor of the still-current methodology — keep it
    save_config(session, {"methodology_version": None})
    log.info(
        "Superseded stale methodology pin %s → %s (code-published on deploy)",
        pin, CURRENT_METHODOLOGY,
    )
    return str(pin)


def seed_current_methodology() -> None:
    """Startup hook: ensure the current methodology is recorded. Best-effort.

    First drops any stale re-anchor pin (see ``supersede_stale_methodology_pin``) so a
    deploy that ships a new ``CURRENT_METHODOLOGY`` actually adopts it, then records +
    marks that version current."""
    try:
        with session_scope() as session:
            supersede_stale_methodology_pin(session, get_config(session))
            ensure_current_methodology(session, get_config(session))
    except Exception:  # noqa: BLE001 — never block startup on this
        log.warning("Could not seed current methodology", exc_info=True)


def _scored(definition: dict) -> list[dict]:
    return [m for m in definition.get("metrics", []) if m.get("axis")]


def summarize(row: Methodology) -> dict:
    """Compact list-view of a methodology (no full metric table)."""
    definition = row.definition or {}
    scored = _scored(definition)
    return {
        "version": row.version,
        "rubric_version": row.rubric_version,
        "derivation_version": row.derivation_version,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "notes": row.notes,
        "is_current": row.is_current,
        "axes": definition.get("axes", []),
        "metric_count": len(definition.get("metrics", [])),
        "scored_metric_count": len(scored),
        # The canonical required set (crown/Overall ∪ flagged), not just the materialized
        # per-metric flag — so old snapshots still report the crown metrics as required.
        "required_metrics": required_metric_keys(definition),
        # The site list this version measures (None = whatever config says, the pre-publish
        # behaviour). Part of the identity: a run against another set is incomparable here.
        "collection": collection(definition),
    }


def serialize(row: Methodology) -> dict:
    """Full methodology including the frozen definition.

    The per-metric ``required`` flag is overlaid from the canonical ``required_metric_keys``
    so the Methodology page's chips agree with what comparability enforces, even for a
    definition snapshotted before the flag was materialized onto crown metrics."""
    definition = row.definition or {}
    req = set(required_metric_keys(definition))
    metrics = [{**m, "required": m["key"] in req} for m in definition.get("metrics", [])]
    return {**summarize(row), "definition": {**definition, "metrics": metrics}}


# ── (run × methodology) scores ───────────────────────────────────────────────


def at_measure_comparability(metric_values: dict | None) -> tuple[str, list[str]]:
    """Comparability of a run's at-measure score: ``exact`` once it carries the
    current-rubric markers, else ``incomparable`` (the legacy case — a required
    metric the run never captured). The cross-methodology ``partial`` tier is a
    Phase-3 concern (re-grading onto a *different* methodology)."""
    if has_latest_metrics(metric_values):
        return "exact", []
    missing = [k for k in latest_metric_keys() if (metric_values or {}).get(k) is None]
    return "incomparable", missing


SITE_SET_MARKER = "site_set"  #: the `missing_metrics` token for "measured against other sites"
CLIENT_SET_MARKER = "client_set"  #: … and for "measured as a different browser client"
SITE_COVERAGE_MARKER = "site_coverage"  #: … and for "a declared page failed to load"
CONDITION_MARKER = "condition"  #: … and for "measured under another load condition"
INSTRUMENT_MARKER = "instrument"  #: … and for "the machine was degraded while measuring"


def comparability(
    definition: dict,
    metric_values: dict | None,
    site_set: str | None = None,
    client_set: str | None = None,
    pages_missing: list[str] | None = None,
    instrument: str | None = None,
    condition: str | None = None,
) -> tuple[str, list[str]]:

    """Can a run's raw reproduce this methodology's metrics? (the at-present check)

    ``exact`` (every scored metric present), ``partial`` (some optional metrics
    missing → redistributed; ``missing`` lists them), or ``incomparable`` (a
    ``required`` metric the raw never captured — a new instrument added after this
    run). Drives the RTINGS-style "scored under v4; under current v6: N (exact)" vs
    "not comparable — needs metric X".

    Comparability is tied to *crownability*: the methodology's ``overall`` crown
    metrics (``overall_metrics``) count as required, so a run whose raw can't produce
    the headline Overall (e.g. a pre-v6 run with no ``total_stall``) is flagged
    ``incomparable`` and quarantined — never silently scored without the metrics that
    define the score. This auto-adapts to every methodology's crown."""
    metrics = (definition or {}).get("metrics", [])
    # The required set is the single canonical accessor (per-metric `required` flags ∪ the
    # crown/Overall metrics) — one source of truth, never re-unioned ad hoc here.
    required = required_metric_keys(definition)
    scored = [m["key"] for m in metrics if m.get("axis")]
    mv = metric_values or {}
    missing_required = [k for k in required if mv.get(k) is None]
    if missing_required:
        return "incomparable", missing_required
    # The site set is part of the identity: a version that declares its sites quarantines
    # a run measured against any other set (or one whose config never recorded a list),
    # because its browser means are means over different pages. Reported under one token
    # so a reader can tell "other sites" from "missing instrument".
    tokens: list[str] = []
    declared = definition_site_set(definition)
    if declared is not None and site_set != declared:
        tokens.append(SITE_SET_MARKER)
    # The client is the other half of what a browser metric is a mean over: the same URL
    # loaded as a headless shell at 800×600 and as a person's desktop Chrome is two pages.
    declared_client = definition_client_set(definition)
    if declared_client is not None and client_set != declared_client:
        tokens.append(CLIENT_SET_MARKER)
    # Coverage: the browser means are over the pages that LOADED, so a run in which any
    # configured page failed is a mean over a subset — a different measurement wearing the
    # same site-set stamp. Gated on the run's own list, declared or not: the stamp says
    # what was asked for, this says whether it was delivered.
    if pages_missing:
        tokens.append(SITE_COVERAGE_MARKER)
    # The instrument itself. Every check above asks whether the run measured the same
    # *thing*; this asks whether the thing doing the measuring was working. A degraded
    # host makes the browser slower, which lands inside FCP and LCP through the render
    # phase — so the numbers are worse with nothing about the link having changed, and
    # the profile that happened to be live wears it in its pooled median forever. Only a
    # `degraded` verdict quarantines: `strained` is recorded and shown and still counts
    # (flag-and-steer, as the weather stamp does), and no opinion never quarantines —
    # the gate removes measurements taken on a machine we can *show* was sick, and
    # "we could not tell" is not that. See `instrument_health`.
    if instrument == "degraded":
        tokens.append(INSTRUMENT_MARKER)
    # The load condition: what else was using the line while it measured. A version that
    # declares one (``definition["condition"]``, e.g. ``"load:3fa1c2d9"`` from
    # `background_load.condition_of`) quarantines a run measured idle, under another
    # recipe, or under a mix that was not delivered. A version that declares none admits
    # every run, as before.
    declared_condition = definition_condition(definition)
    if declared_condition is not None and condition != declared_condition:
        tokens.append(CONDITION_MARKER)
    if tokens:

        return "incomparable", tokens
    missing = [k for k in scored if mv.get(k) is None]
    if missing:
        return "partial", missing
    return "exact", []


def rubric_from_definition(definition: dict, axis: str) -> tuple[dict, dict]:
    """Reconstruct an axis's ``(weights, thresholds)`` from a frozen methodology
    definition — so a run can be re-scored under *that* methodology's rubric, not
    whatever the live config happens to be."""
    metrics = [m for m in (definition or {}).get("metrics", []) if m.get("axis") == axis]
    weights = {m["key"]: m["weight"] for m in metrics}
    thresholds = {m["key"]: {"best": m["best"], "worst": m["worst"]} for m in metrics}
    return weights, thresholds


def scored_axes(definition: dict) -> list[dict]:
    """The axes that actually carry scored metrics, in definition order."""
    have = {m["axis"] for m in (definition or {}).get("metrics", []) if m.get("axis")}
    return [a for a in (definition or {}).get("axes", []) if a["key"] in have]


def axis_rubric(definition: dict, axis: str) -> tuple[dict, dict, dict]:
    """An axis's ``(metric_sources, weights, thresholds)`` for generic scoring —
    enough to call ``compute_score`` for *any* axis the methodology defines."""
    metrics = [m for m in (definition or {}).get("metrics", []) if m.get("axis") == axis]
    sources = {m["key"]: (m["plugin"], m["source_key"]) for m in metrics}
    weights = {m["key"]: m["weight"] for m in metrics}
    thresholds = {m["key"]: {"best": m["best"], "worst": m["worst"]} for m in metrics}
    return sources, weights, thresholds


def serialize_score(row: Score) -> dict:
    """A (run × methodology) Score for the API."""
    return {
        "run_id": row.run_id,
        "methodology_version": row.methodology_version,
        "is_at_measure": row.is_at_measure,
        "comparability": row.comparability,
        "missing_metrics": row.missing_metrics or [],
        "axis_scores": row.axis_scores or {},
        "subscores": row.subscores or {},
        "weights_used": row.weights_used or {},
        "metric_values": row.metric_values or {},
        "bands": row.bands or {},
        "computed_at": row.computed_at.isoformat() if row.computed_at else None,
    }


def _band(stdev, lo, hi) -> dict | None:
    band = {"stdev": stdev, "min": lo, "max": hi}
    return band if any(v is not None for v in band.values()) else None


def score_fields_from_score_result(sr: ScoreResult) -> dict:
    """Translate a legacy ``ScoreResult`` into the unified (run × methodology) Score
    fields, merging the SOPS and Completion axes into one record."""
    metric_values = {**(sr.completion_metric_values or {}), **(sr.metric_values or {})}
    axis_scores: dict[str, float] = {"sops": sr.sops}
    if sr.completion is not None:
        axis_scores["completion"] = sr.completion
    bands: dict[str, dict] = {}
    sb = _band(sr.sops_stdev, sr.sops_min, sr.sops_max)
    if sb:
        bands["sops"] = sb
    cb = _band(sr.completion_stdev, sr.completion_min, sr.completion_max)
    if cb:
        bands["completion"] = cb
    comparability, missing = at_measure_comparability(sr.metric_values)
    return {
        "axis_scores": axis_scores,
        "subscores": {**(sr.subscores or {}), **(sr.completion_subscores or {})},
        "weights_used": {**(sr.weights_used or {}), **(sr.completion_weights_used or {})},
        "metric_values": metric_values,
        "bands": bands or None,
        "comparability": comparability,
        "missing_metrics": missing or None,
    }


def latest_score():
    """SQL condition: this ``Score`` row is the latest for its ``(run, methodology)`` pair.

    The one "latest" selector every reader of a run's score under a version goes through
    (S21a). "Latest" is the newest row by ``id``: no newer row exists for the same run and
    version. Today a pair holds one row (the unique constraint), so this filters nothing;
    once at-measure rows are kept write-once beside an at-present re-grade (S21b), it picks
    the re-grade and keeps join/group readers from counting a run twice. Use it inside
    ``.where(...)`` wherever ``Score`` is selected or joined."""
    newer = aliased(Score)
    return ~exists().where(
        newer.run_id == Score.run_id,
        newer.methodology_version == Score.methodology_version,
        newer.id > Score.id,
    )


def upsert_score(session: Session, run_id: int, version: str, *, is_at_measure: bool, **fields) -> Score:
    """Write the Score row for ``(run, methodology, is_at_measure)``.

    The **at-measure** row (``is_at_measure=True``) is the capture-time record: it is
    written once, and a second at-measure write for the same run and version raises
    ``ValueError`` rather than overwrite it. The **at-present** row (``False``) is what a
    re-grade writes; it is created or refreshed in place, beside the at-measure row. The
    UNIQUE(run_id, methodology_version, is_at_measure) constraint backs this up."""
    row = session.scalar(
        select(Score).where(
            Score.run_id == run_id,
            Score.methodology_version == version,
            Score.is_at_measure == is_at_measure,
        )
    )
    if row is not None and is_at_measure:
        raise ValueError(
            f"run {run_id} already has its at-measure score under {version}; "
            "at-measure rows are written once (a re-grade writes the at-present row)"
        )
    if row is None:
        row = Score(run_id=run_id, methodology_version=version, is_at_measure=is_at_measure)
        session.add(row)
    for k, v in fields.items():
        setattr(row, k, v)
    # `computed_at` defaults on INSERT only, so an in-place re-grade left it reading as the
    # moment the run was *first* scored — which is wrong on its own terms (the column is
    # named for when the score was computed, and it is serialized as exactly that), and is
    # load-bearing besides: a re-grade under the same methodology rewrites the subscores
    # while the run count and newest run id both stay put, so this timestamp is the only
    # thing that tells a per-profile rollup its inputs moved.
    row.computed_at = datetime.now(timezone.utc)
    return row


def record_at_measure(session: Session, run: Run, sr: ScoreResult, version: str) -> Score:
    """Write a run's at-measure Score (its capture-time interpretation) and stamp
    the run with the methodology it was scored under. Caller commits."""
    run.methodology_version = version
    return upsert_score(
        session, sr.run_id, version, is_at_measure=True, **score_fields_from_score_result(sr)
    )


# Note: there is deliberately no migration of historical ScoreResults into the
# Score table. The raw observations ("state of the internet") are the only thing
# worth preserving; because raw + methodology → score is deterministic, historical
# runs are (re)scored from their preserved raw under whatever methodology we choose
# (Phase 3's rederive), rather than carrying forward churny pre-foundation scores.
