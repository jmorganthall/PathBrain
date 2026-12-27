"""ORM models for PathBrain.

Core entities:

* ``Run``             — a single execution of a benchmark suite.
* ``BenchmarkResult`` — raw metrics from one plugin within a run.
* ``ScoreResult``     — the computed Seat of Pants Score for a run.
* ``ConfigSnapshot``  — a captured firewall configuration (for safety/rollback).
* ``AppConfig``       — persisted runtime config (targets, weights, thresholds).
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .domain.background_load import LoadReport, LoadReportJSON
from .domain.results import SiteLoads, SiteLoadsJSON
from .domain.pipes import PipesJSON
from .domain.devices import MachineReport, MachineReportJSON
from .domain.lab import LabRecord, LabRecordJSON, PairWhy, SiteListJSON
from .domain.testing_hours import TestingHours, TestingHoursJSON


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RunStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    #: A finished forced test (`forced_test`): a PC measured while someone may have been using
    #: it. Its page loads count for the profile (`lab.FINISHED`). Its own status, so head-to-heads
    #: and scores, which read COMPLETE runs, leave it out.
    FORCED = "forced"
    #: A finished round of all-day testing (`allday`): measured on a PC alone, with no loads on the
    #: NAS and no score. The lab judges it; everything that reads COMPLETE runs leaves it out.
    PC_ONLY = "pc_only"
    #: A finished turn of the first look (`first_look`): one quick test on a PC, to see where to
    #: look next. Its page loads count for the profile (`lab.FINISHED`). Its own status, so the
    #: head-to-heads the crown is decided from (`lab.JUDGED`) can never see it.
    FIRST_LOOK = "first_look"
    #: A finished turn of a trial night (`nas_trial`): the NAS's Edge or the PC, on the same profile.
    #: The PC's page loads count for the profile (`lab.FINISHED`), the NAS's never do
    #: (`LabSample.trial`), and the head-to-heads the crown is decided from read neither.
    NAS_TRIAL = "nas_trial"
    #: A finished turn of the staggered-loading experiment (`stagger_trial`). It judges a way of loading
    #: pages, so its loads are kept and count for nothing.
    STAGGER_TRIAL = "stagger_trial"


class Run(Base):
    __tablename__ = "runs"
    # Nearly every query filters by status and/or orders by created_at, and the
    # settings views group by fingerprint. Without these, SQLite full-scans + filesorts
    # the whole table on each request — the dominant cost as history grows.
    __table_args__ = (
        Index("ix_runs_status_created_at", "status", "created_at"),
        Index("ix_runs_created_at", "created_at"),
        Index("ix_runs_settings_fingerprint", "settings_fingerprint"),
        Index("ix_runs_job_group", "job_group"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus), default=RunStatus.PENDING)

    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Multi-iteration support: run the whole suite `iterations` times and average.
    iterations: Mapped[int] = mapped_column(Integer, default=1)
    iterations_completed: Mapped[int] = mapped_column(Integer, default=0)
    # Mean wall-clock duration of a single full iteration, for ETA estimates.
    per_iteration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    # When this run is one chunk of a larger operation (a long manual run split into
    # 5-iteration chunks, a test-to-minimum, a test-current, a baseline test), this tags
    # it with the broader job's id (e.g. "run-series-12", "profile_test-5") so the jobs
    # feed can group the chunks under one parent line with aggregate progress. NULL for a
    # standalone run. ``job_group_total`` is the whole operation's target iteration count,
    # so a synthesized parent (the manual series has no DB row of its own) can show N/total.
    job_group: Mapped[str | None] = mapped_column(String(64), nullable=True)
    job_group_total: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Was the MACHINE healthy while this run measured? (`instrument_health`) — the
    # host-side readings the shaper cannot move (the browser's own context setup/close and
    # timing reads, plus render-to-first-paint) as a ratio against what this machine does
    # when it is well, with a verdict. A `degraded` run is quarantined by the comparability
    # gate, because a slow host lands inside FCP and LCP through the render phase and would
    # otherwise sit in a profile's pooled median forever. NULL until assessed; the first
    # grading of a run stamps it, so a re-grade heals history without re-measuring.
    instrument_health: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # How loaded the HOST was over this run's window (`host_pressure`): pressure-stall
    # shares for CPU/IO/memory, the host's CPU busy share against the CPU this container
    # used, load and memory — so a slow stretch can be attributed to the NAS or to
    # PathBrain. Recorded only; nothing grades or gates on it. NULL on runs from before it.
    host_pressure: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The background load that ran while this run measured (`background_load`): the raw
    # report of what the mix asked for and delivered. None means no load was asked for (an
    # idle run, or a run from before loaded tests existed).
    background_load: Mapped[LoadReport | None] = mapped_column(LoadReportJSON, nullable=True)


    # Firewall/SQM settings in effect during this run, for settings-vs-score
    # attribution. ``settings`` is the normalized pipe list; ``settings_fingerprint``
    # is a stable hash so runs can be grouped by configuration profile.
    settings_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # The methodology version this run was scored under at capture (its at-measure
    # interpretation). See the Score table + docs/methodology.md.
    methodology_version: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # The benchmark config used for this run (snapshot for reproducibility).
    config_used: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The firewall config snapshot id associated with this run, if any.
    config_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("config_snapshots.id"), nullable=True
    )

    results: Mapped[list["BenchmarkResult"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="BenchmarkResult.id"
    )
    score: Mapped["ScoreResult | None"] = relationship(
        back_populates="run", cascade="all, delete-orphan", uselist=False
    )
    config_snapshot: Mapped["ConfigSnapshot | None"] = relationship()


class BenchmarkResult(Base):
    __tablename__ = "benchmark_results"
    # Results are always fetched by run_id (per-run detail + the eager-load on profile/
    # trend aggregations). SQLite doesn't auto-index foreign keys, so add it explicitly.
    __table_args__ = (Index("ix_benchmark_results_run_id", "run_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    plugin: Mapped[str] = mapped_column(String(64))
    success: Mapped[bool] = mapped_column(default=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Derived, scoreable metrics — a *materialized cache* of the current
    # interpretation, e.g. {"latency_ms": 12.3, "jitter_ms": 1.1}. Rebuildable from
    # ``raw`` at any time; never the source of truth.
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    # Per-target / detailed breakdown.
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Immutable raw observations the plugin captured, per iteration:
    # ``{"iterations": [<plugin-specific raw payload>, ...]}``. The source of truth —
    # every value in ``metrics`` is derived from here, so a new metric or a changed
    # formula can be re-derived across history without re-collecting. Read it through
    # ``raw_access.stored_iterations`` / ``browser_url_observations`` — the single readers of this
    # nesting — never by indexing ``raw["urls"]``/``raw["iterations"]`` ad hoc (that drift is what
    # silently emptied the pause-diagnostic card).
    raw: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    run: Mapped["Run"] = relationship(back_populates="results")


class ScoreResult(Base):
    __tablename__ = "score_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), unique=True)
    sops: Mapped[float] = mapped_column(Float)  # 0..100 (robust central value)

    # Spread of the per-iteration SOPS, for a confidence band on the headline.
    sops_stdev: Mapped[float | None] = mapped_column(Float, nullable=True)
    sops_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    sops_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The scoring rubric (curve/thresholds) version that produced this score.
    rubric_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # The derivation (raw -> metric values) version behind the cached metric_values.
    # Lets us tell when a run's cache predates the current derivation and needs a
    # re-derive (vs. a cheaper rubric-only rescore).
    derivation_version: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # Per-metric subscores and the (possibly redistributed) weights used.
    subscores: Mapped[dict] = mapped_column(JSON, default=dict)
    weights_used: Mapped[dict] = mapped_column(JSON, default=dict)
    metric_values: Mapped[dict] = mapped_column(JSON, default=dict)

    # The Completion score — a *separate* axis from SOPS (pure-infrastructure
    # timing, not human-feel). NULL when none of its metrics were captured.
    # Stored in the legacy ``responsiveness``/``perceptual_*`` columns: SOPS is now
    # the perception-led headline, so this axis was relabeled to "completion" at
    # the attribute/API layer while reusing the existing columns (no migration;
    # a deeper column rename is deferred).
    completion: Mapped[float | None] = mapped_column("responsiveness", Float, nullable=True)
    completion_stdev: Mapped[float | None] = mapped_column(
        "responsiveness_stdev", Float, nullable=True
    )
    completion_min: Mapped[float | None] = mapped_column(
        "responsiveness_min", Float, nullable=True
    )
    completion_max: Mapped[float | None] = mapped_column(
        "responsiveness_max", Float, nullable=True
    )
    completion_subscores: Mapped[dict | None] = mapped_column(
        "perceptual_subscores", JSON, nullable=True
    )
    completion_weights_used: Mapped[dict | None] = mapped_column(
        "perceptual_weights_used", JSON, nullable=True
    )
    completion_metric_values: Mapped[dict | None] = mapped_column(
        "perceptual_metric_values", JSON, nullable=True
    )

    run: Mapped["Run"] = relationship(back_populates="score")


class ConfigSnapshot(Base):
    """A captured firewall configuration for safety and rollback."""

    __tablename__ = "config_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    provider: Mapped[str] = mapped_column(String(64))
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The discovered configuration (e.g. FQ-CoDel parameters, bandwidth).
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class ExperimentStatus(str, enum.Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    ABORTED = "aborted"


class Experiment(Base):
    """An autonomous sweep of one shaper parameter across candidate values."""

    __tablename__ = "experiments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[ExperimentStatus] = mapped_column(
        Enum(ExperimentStatus), default=ExperimentStatus.RUNNING
    )

    param: Mapped[str] = mapped_column(String(64))
    pipe_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    candidates: Mapped[list] = mapped_column(JSON, default=list)
    dry_run: Mapped[bool] = mapped_column(default=True)

    baseline_value: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Full pre-experiment settings snapshot, restored at window close by default.
    baseline_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Outcome: per-value medians, winner, and whether we promoted or restored.
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    trials: Mapped[list["ExperimentTrial"]] = relationship(
        back_populates="experiment", cascade="all, delete-orphan", order_by="ExperimentTrial.id"
    )


class ExperimentTrial(Base):
    """One measured sample of a candidate value within an experiment."""

    __tablename__ = "experiment_trials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    experiment_id: Mapped[int] = mapped_column(ForeignKey("experiments.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    value: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    sops: Mapped[float | None] = mapped_column(Float, nullable=True)
    applied: Mapped[bool] = mapped_column(default=False)

    experiment: Mapped["Experiment"] = relationship(back_populates="trials")


class SweepStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Sweep(Base):
    """A fast, supervised foreground sweep across shaper parameter values.

    Unlike the autonomous Experiment (window-gated, dry-run-by-default), a sweep is
    kicked off on demand: it applies each variant for real, benchmarks it, and
    restores the original config at the end. The row persists the baseline so a
    crash mid-sweep can still restore the firewall on startup.
    """

    __tablename__ = "sweeps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[SweepStatus] = mapped_column(Enum(SweepStatus), default=SweepStatus.PENDING)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    dry_run: Mapped[bool] = mapped_column(default=False)
    iterations: Mapped[int] = mapped_column(Integer, default=2)
    dwell_s: Mapped[float] = mapped_column(Float, default=0.0)
    pipe_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # The sweep definition: per-param {min,max,step} ranges + the generated variants.
    spec: Mapped[dict] = mapped_column(JSON, default=dict)
    # Pre-sweep baseline to restore: {quantum, target, settings:[...]}.
    baseline: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    total_variants: Mapped[int] = mapped_column(Integer, default=0)
    completed_variants: Mapped[int] = mapped_column(Integer, default=0)
    # Per-variant outcomes: [{index, quantum, target, run_id, sops}].
    results: Mapped[list] = mapped_column(JSON, default=list)


class AppConfig(Base):
    """Singleton-ish key/value store for persisted runtime configuration."""

    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class Methodology(Base):
    """An immutable, append-only snapshot of *how raw becomes a score* at a point in time.

    A methodology bundles a **derivation** (raw → metric scalars) with a **rubric**
    (metric scalars → axis scores: the metric set, weights, thresholds, axes). The
    ``definition`` JSON is a self-contained snapshot of that whole interpretation —
    everything needed to read or reproduce a score with no reference to current code,
    so a historical run can always be shown "scored under this methodology" (see
    ``docs/methodology.md``). You never edit a methodology; a new weight, threshold,
    or metric is published as a new version.
    """

    __tablename__ = "methodologies"

    # The bundle id scores reference (the rubric version, e.g. "perceptual-v5").
    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    rubric_version: Mapped[str] = mapped_column(String(64))
    derivation_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # Human changelog, e.g. "re-anchored thresholds to CWV good/poor boundaries".
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Exactly one row is the published-now methodology.
    is_current: Mapped[bool] = mapped_column(default=False)
    # The full frozen catalog + rubric: {axes:[...], metrics:[{key, axis, weight,
    # best, worst, unit, label, required, ...}]}. See methodology.build_definition.
    definition: Mapped[dict] = mapped_column(JSON, default=dict)


class Score(Base):
    """A run's score under one methodology — the (run × methodology) record.

    Each pairing of a run with a methodology is its own immutable row, so a run can
    be viewed under any past or present methodology (see ``docs/methodology.md``):

    * **score-at-measure** — the row whose ``methodology_version`` is the one that was
      current when the run was collected (``is_at_measure=True``). Written once at
      capture, never overwritten.
    * **score-at-present** — the row for the *current* methodology; added/refreshed by
      re-grading (Phase 3), which never touches an at-measure row, of this version or any
      other. A run captured under the current version so holds both rows for it (S21b).

    ``comparability`` records whether this run's raw can reproduce the methodology's
    metrics: ``exact`` (all present), ``partial`` (some optional ones missing —
    redistributed, see ``missing_metrics``), or ``incomparable`` (a required metric the
    raw never captured).
    """

    __tablename__ = "scores"
    # The unique constraint indexes (run_id, methodology_version, is_at_measure) — good for
    # joining by run_id. A pair holds at most two rows: the at-measure row, written once at
    # capture, and the at-present row a re-grade keeps beside it (S21b); readers take the
    # newest through ``methodology.latest_score``. The aggregations also filter by
    # methodology_version alone, which that index can't serve; add a leading-column index.
    # ``latest_score``'s NOT EXISTS probes (run_id, methodology_version, id > ?) once per
    # row. Without an index ending in ``id``, SQLite serves that probe from
    # ix_scores_methodology_version as (methodology_version=? AND rowid>?), a scan of every
    # newer row under the version, so the field read goes quadratic in history (60s+ at
    # ~40k runs). ix_scores_run_methodology_id answers it with a single seek.
    __table_args__ = (
        UniqueConstraint(
            "run_id", "methodology_version", "is_at_measure", name="uq_score_run_methodology_measure"
        ),
        Index("ix_scores_methodology_version", "methodology_version"),
        Index("ix_scores_run_methodology_id", "run_id", "methodology_version", "id"),
        # The field caches' "has any score under these runs been rewritten?" probe
        # (`profile_aggregates.newest_score_under`) walks this from the newest down.
        Index("ix_scores_computed_at", "computed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    # Soft reference (no hard FK): pre-foundation versions may not be recorded.
    methodology_version: Mapped[str] = mapped_column(String(64))
    is_at_measure: Mapped[bool] = mapped_column(default=False)
    comparability: Mapped[str] = mapped_column(String(16), default="exact")
    missing_metrics: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Per-axis headline scores, e.g. {"sops": 78.1, "completion": 70.4}.
    axis_scores: Mapped[dict] = mapped_column(JSON, default=dict)
    # Per-metric 0..100 subscores, redistributed weights, and the scalars scored.
    subscores: Mapped[dict] = mapped_column(JSON, default=dict)
    weights_used: Mapped[dict] = mapped_column(JSON, default=dict)
    metric_values: Mapped[dict] = mapped_column(JSON, default=dict)
    # Per-axis confidence bands: {axis: {stdev, min, max, ...}}.
    bands: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProfileTestStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProfileTest(Base):
    """An on-demand "test this profile up to the confidence minimum" session.

    Applies a stored settings profile to the firewall, runs one benchmark with
    exactly the iterations still needed to reach ``correlation.min_iterations``,
    then restores the pre-test settings — always, in a ``finally``. Like
    ``Sweep``, the row persists the baseline so a crash mid-test can still restore
    the firewall on startup (``reconcile_interrupted_profile_tests``).
    """

    __tablename__ = "profile_tests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[ProfileTestStatus] = mapped_column(
        Enum(ProfileTestStatus), default=ProfileTestStatus.PENDING
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Human-readable current step, updated live as the test progresses (snapshot → apply →
    # verify → benchmark → restore), so the UI can show a step-by-step readout.
    stage: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # The profile being topped up + a short human label, for the status display.
    fingerprint: Mapped[str] = mapped_column(String(40))
    target_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # How many iterations this test runs (the gap to the minimum).
    iterations: Mapped[int] = mapped_column(Integer, default=1)
    # Pre-test live settings to restore: normalized pipe list.
    baseline: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The settings to apply, persisted rather than held in module state. Tests QUEUE — several
    # can be waiting at once, and a queued one may sit behind a duel window for hours — so the
    # target cannot live in a single in-memory slot that the next request would overwrite.
    target: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The benchmark run this test produced (once it starts), for linking.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    # The fingerprint the firewall ACTUALLY reported after the apply, which is not always the
    # one we asked for: ``fingerprint`` above hashes the profile we intended to reach, and the
    # firewall echoes values in its own spelling (we write the CoDel interval as ``55``, it
    # reports ``"55"``). Semantically identical — the verify compares numerically and passes —
    # but a different hash, and runs are filed under the firewall's version. Recording it here
    # makes "which profile did this test actually measure?" answerable immediately, instead of
    # being inferred from the runs once they land.
    reached_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)


class ChallengerRaceStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ChallengerRace(Base):
    """An adaptive, time-boxed "race" of limited-data profiles against the confident
    best (the adaptive sibling of ``ProfileTest``).

    Runs ONE iteration at a time on the most promising under-minimum profile, re-ranks,
    and eliminates any challenger whose optimistic best-case can no longer beat the
    best. Like ``ProfileTest``/``Sweep`` it persists the pre-race baseline so a crash
    mid-race can still restore the firewall on startup
    (``reconcile_interrupted_challenges``). When ``auto_promote`` is set and a
    challenger confirms it beats the best, the winner is left applied instead of
    restoring the baseline.
    """

    __tablename__ = "challenger_races"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[ChallengerRaceStatus] = mapped_column(
        Enum(ChallengerRaceStatus), default=ChallengerRaceStatus.PENDING
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Race configuration.
    time_budget_s: Mapped[int] = mapped_column(Integer, default=300)
    auto_promote: Mapped[bool] = mapped_column(Boolean, default=False)

    # Pre-race live settings to restore (normalized pipe list) — drives reconcile.
    baseline: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Live/result progress.
    iterations_run: Mapped[int] = mapped_column(Integer, default=0)
    # Iterations spent re-measuring the crowned incumbent (a stale-bar refresh), so the
    # challengers race a contemporaneous bar. Counted within iterations_run.
    incumbent_refreshes: Mapped[int] = mapped_column(Integer, default=0)
    leader_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    leader_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    winner_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    promoted: Mapped[bool] = mapped_column(Boolean, default=False)
    # Eliminated challengers: [{fingerprint, label, reason}].
    eliminated: Mapped[list | None] = mapped_column(JSON, nullable=True)


class ProfileRefreshStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProfileRefresh(Base):
    """A "re-run all profiles" session: top every stored profile up to the confidence
    minimum under the current methodology, so profiles whose history can't supply the
    current crown metrics get fresh, comparable data.

    For each profile it applies the stored settings, benchmarks exactly the iterations
    still needed to reach ``correlation.min_iterations`` of comparable runs, then moves
    on — restoring the pre-refresh baseline at the end (always, in a ``finally``). Like
    ``ProfileTest``/``ChallengerRace`` it persists the baseline so a crash mid-refresh
    can still restore the firewall on startup (``reconcile_interrupted_refreshes``).
    """

    __tablename__ = "profile_refreshes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[ProfileRefreshStatus] = mapped_column(
        Enum(ProfileRefreshStatus), default=ProfileRefreshStatus.PENDING
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Pre-refresh live settings to restore (normalized pipe list) — drives reconcile.
    baseline: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Live/result progress.
    profiles_total: Mapped[int] = mapped_column(Integer, default=0)
    profiles_done: Mapped[int] = mapped_column(Integer, default=0)
    iterations_run: Mapped[int] = mapped_column(Integer, default=0)
    current_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    current_label: Mapped[str | None] = mapped_column(String(255), nullable=True)


class BaselineTestStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BaselineTest(Base):
    """A "test baseline (SQM off) behavior" session — measures the unshaped link.

    It snapshots each shaper pipe's on/off state, **disables SQM on every pipe**, waits a
    configurable settle time for the link to stabilize, benchmarks the unshaped path for a
    configurable number of iterations (in ``runner.CHUNK_ITERATIONS`` chunks so partial data
    persists), then **restores each pipe's prior state** — always, in a ``finally``. Like
    ``ProfileTest``/``Sweep`` the row persists the pre-test pipe states so a crash mid-test can
    still re-enable SQM on startup (``reconcile_interrupted_baseline_tests``).

    Runs either on demand or on a nightly schedule (``config.baseline_test``). Because a
    disabled pipe fingerprints as its own profile (see ``settings_profile.fingerprint``), the
    collected runs group into a distinct "SQM off" profile instead of polluting the shaped one.
    """

    __tablename__ = "baseline_tests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[BaselineTestStatus] = mapped_column(
        Enum(BaselineTestStatus), default=BaselineTestStatus.PENDING
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Human-readable current step (snapshot → disable → settle → benchmark → restore).
    stage: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # How this test was kicked off: "manual" (on-demand) or "scheduled" (nightly).
    trigger: Mapped[str] = mapped_column(String(16), default="manual")

    # Configuration for this run.
    iterations: Mapped[int] = mapped_column(Integer, default=10)
    settle_s: Mapped[int] = mapped_column(Integer, default=30)

    # Pre-test per-pipe on/off state to restore: [{uuid, label, enabled}].
    baseline: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Live/result progress: total iterations collected, chunk runs created, and their ids.
    iterations_run: Mapped[int] = mapped_column(Integer, default=0)
    runs_created: Mapped[int] = mapped_column(Integer, default=0)
    run_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)


class CurrentTestStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CurrentTest(Base):
    """A "test the current settings for X minutes" session — a time-boxed data-collection
    loop on whatever profile the firewall is **already** on.

    Unlike ``ProfileTest``/``ChallengerRace`` it never writes the firewall (it measures the
    live profile as-is), so there is no baseline to snapshot or restore. It just benchmarks
    the current settings in short chunks (``runner.CHUNK_ITERATIONS`` iterations each) until
    the deadline, so each chunk's data is persisted the moment it finishes and an interrupted
    session keeps everything collected so far. A crash leaves nothing to undo —
    ``reconcile_interrupted_current_tests`` only marks the orphaned row FAILED.
    """

    __tablename__ = "current_tests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[CurrentTestStatus] = mapped_column(
        Enum(CurrentTestStatus), default=CurrentTestStatus.PENDING
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # How long to keep collecting (seconds) + which profile is under test: its fingerprint
    # (the identity — what its call sign and its history are keyed on) and a short technical
    # label. The label alone can't be resolved back to a profile, so a status readout built
    # from it could only ever print the raw settings string.
    duration_s: Mapped[int] = mapped_column(Integer, default=300)
    target_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # Live/result progress: total iterations collected, chunk runs created, and their ids.
    iterations_run: Mapped[int] = mapped_column(Integer, default=0)
    runs_created: Mapped[int] = mapped_column(Integer, default=0)
    run_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)


class SettingsOverride(Base):
    """A correction to a run's recorded settings, kept **beside** the run (S22).

    Append-only: a run row's ``settings`` / ``settings_fingerprint`` stay as captured, and
    a correction is a new row here. Readers see "the newest override for the field if
    present, else the run's own" through :mod:`pathbrain.settings_overrides`. ``field`` is
    the run column corrected (``settings`` or ``settings_fingerprint``); ``value`` is the
    corrected value; ``source`` says what wrote it (e.g. ``backfill``)."""

    __tablename__ = "settings_overrides"
    __table_args__ = (Index("ix_settings_overrides_run_field", "run_id", "field", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    field: Mapped[str] = mapped_column(String(64))
    value: Mapped[object] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class InstrumentHealthVerdict(Base):
    """A run's instrument-health verdict, as derived (S23).

    The derived record of :mod:`pathbrain.instrument_health`: one row per assessment, keyed
    by run and :data:`~pathbrain.instrument_health.HEALTH_VERSION` (the assessment rule).
    Insert-only; readers take the newest row per (run, version) through the accessor in
    ``instrument_health`` and fall back to ``Run.instrument_health`` only for a run with no
    row. ``source`` says what wrote it: ``assess`` (capture or re-grade) or ``run_row`` (the
    one-time copy of a stamp that was already on the run row)."""

    __tablename__ = "instrument_health_verdicts"
    __table_args__ = (Index("ix_instrument_health_verdicts_run_version", "run_id", "version", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    version: Mapped[str] = mapped_column(String(32))
    health: Mapped[dict] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProfileAggregate(Base):
    """Per-profile rollup of the runs behind it — the layer between the run and the profile.

    Every consumer asks about **profiles** (~150 of them); every row stores a **run**
    (hundreds of thousands, growing nightly). With nothing in between, answering "what does
    this profile score?" meant re-reading the whole run table and decoding a JSON document
    per run — a cost bounded by *time* rather than by the question, which is why the
    standings, the crown follower and the explore ledger all slowed down as history grew
    while the question they ask never did.

    This is that missing layer. It holds each profile's medians and quartiles per metric
    under one methodology, so a read touches one row per profile instead of thousands.

    **It is a cache, and it is never trusted blind.** ``source_*`` records exactly what it
    was derived from — the newest run, how many runs, and the newest scoring timestamp. A
    reader re-reads those four numbers for every profile in *one* grouped query (~150 rows,
    ~80ms against a 120k-run table) and uses the stored row only where they match; anything
    that doesn't is recomputed from the runs themselves and written back. So the failure
    mode of a stale row is *slower*, never *wrong* — which matters because the number this
    feeds decides which profile gets written to the firewall.

    The metrics live in one JSON payload rather than a row per metric because the decode
    cost that made this necessary was 120k documents, not one: at one document per profile
    it is free, and it keeps a profile's aggregate a single atomic row.
    """

    __tablename__ = "profile_aggregates"
    __table_args__ = (
        UniqueConstraint(
            "settings_fingerprint", "methodology_version", name="uq_profile_agg_fp_methodology"
        ),
        Index("ix_profile_agg_methodology", "methodology_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    settings_fingerprint: Mapped[str] = mapped_column(String(40))
    methodology_version: Mapped[str] = mapped_column(String(64))

    # Total iterations and runs behind this rollup (comparable runs only) — `iterations` is
    # the unit the confidence bar counts, so it is aggregated here rather than re-derived.
    iterations: Mapped[int] = mapped_column(Integer, default=0)
    run_count: Mapped[int] = mapped_column(Integer, default=0)

    # {metric_key: {"n": int, "median": float, "p25": float|None, "p75": float|None}} over
    # this profile's comparable runs. Full precision — rounding belongs at grade time, so
    # there is exactly one place that decides it.
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    # The same summary over the RAW measurements (milliseconds, from `Score.metric_values`)
    # for the few metrics a reader wants unscored — `profile_aggregates.RAW_METRICS`. The
    # mathematical crown reads these: fastest median FCP × LCP, no curve and no weights.
    # None on a row written before the column existed, which `aggregates` treats as stale.
    raw: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # What this was derived from. `source_scored_at` is here because a re-derive can rewrite
    # a Score **in place**: the run count and newest id would both be unchanged while the
    # values underneath moved, and a cache that only watched the ids would serve the old
    # answer forever.
    source_max_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_run_count: Mapped[int] = mapped_column(Integer, default=0)
    source_scored_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class CrownEvent(Base):
    """Crown-follower ledger: the history of *who is crowned* and what the follower did.

    One row is written per **observed crown change** (``kind="change"`` — the crowned
    ``best_fingerprint`` differs from the previously recorded one; the very first
    observation has ``previous_fingerprint=None`` and only marks when tracking began),
    plus one per **standalone firewall apply** (``kind="apply"`` — the follower wrote the
    crown to the firewall without a crown change, e.g. right after being enabled while
    the firewall sat on another profile).

    ``kind="change"`` rows are the source of the crown-churn statistics ("how often does
    the best profile change?", ``crown_follower.stats``); ``applied``/``error``/``detail``
    record what the follower did (or why it skipped) at that moment. Rows are written by
    ``crown_follower.check`` regardless of whether following is enabled, so the churn
    stat accrues before the user ever arms the apply switch.
    """

    __tablename__ = "crown_events"
    __table_args__ = (Index("ix_crown_events_kind_created_at", "kind", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    # "change" = the crowned best profile changed; "apply" = a follow write outside a change.
    kind: Mapped[str] = mapped_column(String(20), default="change")

    # The (new) crown / apply target, and what it replaced (None on the first observation;
    # for "apply" rows, the fingerprint the firewall was on before the write).
    fingerprint: Mapped[str] = mapped_column(String(40))
    previous_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    previous_label: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # The crown's Overall at observation time (field-relative; informational).
    overall: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Did the follower write the firewall as part of this event? ``error`` records a
    # failed write; ``detail`` records why an apply was skipped (disabled / SQM off /
    # unreachable / deferred) or what was written.
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class DuelStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Duel(Base):
    """An interleaved head-to-head **duel ladder** session (the adjudication engine).

    Strict A/B/A/B alternation between an incumbent (the pooled crown at window start) and
    a ladder of challengers (heirs priority order). Each adjacent pair of one-iteration runs
    shares its weather by construction, so the paired verdict is confound-free and decides in
    tens of pairs. A sequential test (Wald SPRT on the pair-win rate, plus a practical-margin
    floor) stops each matchup the moment the evidence is decisive — winner stays on as the
    new incumbent, next challenger steps up — so the window never burns all night on a
    settled question. Verdicts are the head-to-head ledger (``matchups``); the runs
    themselves flow into the pooled record like any others. The duel NEVER writes a winner
    to the firewall itself — it restores the pre-duel baseline; acting on the verdict is the
    crown follower's job under the ``crowning`` policy.
    """

    __tablename__ = "duels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[DuelStatus] = mapped_column(Enum(DuelStatus), default=DuelStatus.PENDING)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Live step readout (ladder position, current matchup, pair count).
    stage: Mapped[str | None] = mapped_column(String(255), nullable=True)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    # The session KIND, chosen at start and stored on the row: None/"ring" for the ladder
    # (whoever the ring says is most likely to unseat the belt), "levers" for a lever session
    # (the champion against single-setting variants of itself). A per-session choice, never
    # a stored config value: the Levers page starts one, the ladder's own config never does.
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # A lever session belongs to a campaign (``LeverCampaign``): the base it measures
    # against is pinned there, and its open matches are carried there — never through the
    # ladder's own sessions. None for an ordinary ladder session.
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    duration_s: Mapped[int] = mapped_column(Integer, default=7200)
    # Pre-duel firewall settings to restore (persisted for crash reconcile).
    baseline: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Completed matchup verdicts: [{incumbent, challenger, incumbent_label, challenger_label,
    #   pairs, wins_incumbent, wins_challenger, median_delta, llr_incumbent, llr_challenger,
    #   verdict: "incumbent"|"challenger"|"draw", reason}].
    matchups: Mapped[list | None] = mapped_column(JSON, nullable=True)
    iterations_run: Mapped[int] = mapped_column(Integer, default=0)
    run_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Matches still OPEN when this row was last written: one snapshot per seated match
    # (challenger, reference, every margin so far, the weather/leg audit, how many sessions
    # it has spanned). Rewritten after every round, so a window that closes or a process
    # that dies mid-match loses nothing — the next session replays the snapshot into a
    # seat and the match resumes where it stopped instead of being recorded as "window
    # closed (undecided)" and restarted from round zero. Cleared once carried.
    open_matches: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # The bout in progress, as structured state rather than prose. ``stage`` is a sentence
    # for a status line; a scoreline like "(2-1)" in a sentence cannot say *who* those wins
    # belong to, by how much, or how close the bout is to being decided — which is the only
    # thing anyone watching a duel wants to know. Rewritten after every pair, cleared when
    # the session ends.
    live: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The session's exploration share (``explore_share``): the Explore bets it queued, their
    # profile-test ids and status, and the time they cost against the share's budget.
    explore: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The ladder's final incumbent (the duel champion) when the session completed.
    champion_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    champion_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The methodology version whose verdict rules (``methodology.verdict_rules``) this
    # session's matches were judged under (S25). Set when the session records its matches;
    # NULL on an old row with nothing to backfill it from, read as the default rules
    # (``methodology.judged_rules``). A match's own ``verdict_methodology`` /
    # ``methodology`` names the version for that match when a session re-seeded mid-way.
    judged_under: Mapped[str | None] = mapped_column(String(64), nullable=True)


class LeverCampaign(Base):
    """A lever campaign: one base profile, measured one setting at a time until its levers
    are settled — across as many sessions as that takes.

    A lever session used to defend whoever the ring said was #1, re-decided every cycle:
    a variant that won took the belt and became the next base, a crown change between
    sessions moved the base, and a carried match was closed the moment the belt changed
    hands. Evidence about *one* profile's levers was scattered across bases and thrown
    away. The campaign pins the base — every match in it is "this profile with one
    setting moved" — and holds the open matches itself, so an ordinary ladder session in
    between cannot consume them and the next lever session resumes exactly where the last
    one stopped."""

    __tablename__ = "lever_campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # "open" until closed by hand (or superseded); a closed campaign keeps its record.
    status: Mapped[str] = mapped_column(String(16), default="open")
    base_fingerprint: Mapped[str] = mapped_column(String(40))
    base_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    base_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # The base's full settings, so the campaign can be applied even when the field no
    # longer lists the profile (no comparable runs under the current methodology).
    base_settings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Seat snapshots of the matches still open (the same shape a duel row carries).
    open_matches: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Every duel session run under this campaign, oldest first.
    sessions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProfileName(Base):
    """A settings profile's memorable **call sign** ("Speedy Sloth").

    A fingerprint identifies a profile exactly and a settings summary describes it
    precisely, but neither is scannable: a field of 150 profiles differing in one number
    reads as a wall of near-identical strings, and a duel between two of them is
    unnarratable. The name is assigned once — deterministically derived from the
    fingerprint by ``profile_names``, or set by hand — and then **persisted here forever**,
    so a profile is never renamed behind the user's back and old duel tapes keep their
    cast. ``name`` is unique, which is what makes the call sign a real identifier rather
    than a decoration.
    """

    __tablename__ = "profile_names"

    fingerprint: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class UpdateAttempt(Base):
    """One "Update now" attempt and what actually became of it.

    Self-update is the one operation that destroys its own evidence: a *successful* update
    recreates the container mid-response, so the request looks identical to a dropped
    connection, in-memory state is wiped, and the container log the user would grep is
    replaced along with it. "It never seems to work" is then unfalsifiable.

    So every attempt is persisted *before* the call and resolved afterwards, including
    across the restart. ``git_sha_before`` is the build that was running when the button
    was pressed; once enough time has passed the running build is compared against it,
    which is the only conclusive answer to "did the update take effect?" — ``confirmed``
    when the build changed, ``no_change`` when Watchtower accepted the request and the
    build stayed put (most often: this container isn't in Watchtower's scope, or the
    image was already current).
    """

    __tablename__ = "update_attempts"
    __table_args__ = (Index("ix_update_attempts_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    # What we asked, and of whom (never the token itself — only whether one was sent).
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    token_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    # How the call itself went: "accepted" (HTTP 2xx), "rejected" (HTTP error — usually a
    # bad token), "unreachable" (connection refused / DNS / timeout before the request
    # landed), "dropped" (connection severed after the request — consistent with the
    # update recreating us), or "not_configured".
    outcome: Mapped[str] = mapped_column(String(20), default="unknown")
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # The verdict, resolved after the fact by comparing builds.
    git_sha_before: Mapped[str | None] = mapped_column(String(64), nullable=True)
    git_sha_after: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # "pending" until enough time has passed, then "confirmed" | "no_change" | "failed".
    verdict: Mapped[str] = mapped_column(String(20), default="pending")
    verdict_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class PortableRun(Base):
    """One run of the **portable (away) test** — a plain browser tab on any device
    measuring a synthetic CDN waterfall, a streamed download and warm round trips
    (``portable.py`` / ``interpret/portable.py``).

    Deliberately its **own table**, never joined to ``runs``/``scores``: a portable run is a
    different instrument from the Chromium page-load test and must never enter the pooled
    crown, the duel, the trends baseline or the weather pass. Its only comparison is
    "vs home" — the same ``device_id`` + ``instrument_version``, marked ``is_home``.
    ``raw`` is the source of truth (the comparison re-derives from it over the resource
    subset both sides completed); ``metrics``/``per_origin``/``coverage``/``score`` are the
    materialized derivation over the whole recipe.
    """

    __tablename__ = "portable_runs"
    __table_args__ = (
        Index("ix_portable_runs_device_home", "device_id", "is_home"),
        Index("ix_portable_runs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # The page keeps a random id in local storage; "same device" is the comparison's first stamp.
    device_id: Mapped[str] = mapped_column(String(64))
    device_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Where the run was taken ("Hotel Wi-Fi, Denver"); free text, for the reader.
    venue: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Home runs are the reference pool for away runs. Normally DETECTED — the device's public
    # egress address equals the home WAN's (``portable.decide_home``) — else stated by the
    # user; ``home_detection`` says which ("ip" / "manual"), and both addresses are kept so the
    # verdict is auditable.
    is_home: Mapped[bool] = mapped_column(Boolean, default=False)
    home_detection: Mapped[str | None] = mapped_column(String(16), nullable=True)
    egress_ip: Mapped[str | None] = mapped_column(String(96), nullable=True)
    home_ip: Mapped[str | None] = mapped_column(String(96), nullable=True)
    # Hash of the recipe + derive version — the second stamp (``portable.instrument_version``).
    instrument_version: Mapped[str] = mapped_column(String(24))
    # Browser/device facts the page could read (user agent, platform, viewport, connection).
    client: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The device's UTC offset at the time, so "same hour" means the device's wall clock.
    tz_offset_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Home runs only: the firewall profile in effect (best-effort), the third stamp.
    settings_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    settings_summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Who the network belongs to — ISP / organisation / ASN and the rough place — looked up
    # server-side from the egress address at upload (``portable.lookup_network``). Best-effort
    # and null when unknown; a run is never refused for it.
    network: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    raw: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # A sample taken by PathBrain's own `portable` plugin keeps ONE copy of its raw — in that
    # run's BenchmarkResult — and points at the run here (``raw`` is None for those rows).
    source_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    per_origin: Mapped[dict] = mapped_column(JSON, default=dict)
    coverage: Mapped[dict] = mapped_column(JSON, default=dict)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    subscores: Mapped[dict] = mapped_column(JSON, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ExploreRecommendation(Base):
    """One exploration proposal we actually spent a benchmark on — and the claim it made.

    The Explore page's whole output is a *prediction*: "this untested profile should score
    about X, and it might reach Y". Until now that claim evaporated the moment the test
    started — the run landed in history like any other, the page recomputed a fresh
    landscape from the new field, and nobody could answer the only question that decides
    whether the model is worth reading: **when the data suggested something, was the data
    right?**

    So the claim is written down *before* the measurement exists. The row records what was
    proposed (the parent, the levers moved, the settings applied), what the model asserted
    (``predicted`` ± ``uncertainty``, the ``upside`` it was ranked on, and the ``best_overall``
    it was claiming to beat), and — crucially — **what the prediction rested on**
    (``evidence``: a controlled matched pair, the parent's own neighbourhood, or a marginal
    curve we already knew was confounded). The outcome is deliberately *not* stored: it is
    re-derived from the measured field on every read, exactly like every other score in
    PathBrain, so a re-grade or fresh runs move the verdict instead of freezing a stale one.

    ``methodology_version`` is what makes the comparison honest. A prediction is a number on
    one rubric's scale; measured under a different one it is not wrong, it is *incomparable*
    — so a recommendation made under an older methodology is reported as such rather than
    scored against a yardstick it never claimed.

    ``baseline_iterations`` is the target's iteration count at proposal time (normally 0 —
    candidates are by construction untested combinations). It keeps "measured over N
    iterations" honest if the same combination is ever proposed twice.
    """

    __tablename__ = "explore_recommendations"
    __table_args__ = (
        Index("ix_explore_recommendations_created_at", "created_at"),
        Index("ix_explore_recommendations_fingerprint", "fingerprint"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    # What was actually applied: the fingerprint of the profile the firewall was driven to,
    # plus the profile it was branched from (so "X, but with the download quantum nobody has
    # tried" stays readable long after the landscape that proposed it has been recomputed).
    fingerprint: Mapped[str] = mapped_column(String(40))
    parent_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    parent_overall: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The starting point the prediction was actually built on: the parent's Overall after the
    # winner's-curse shrink. The claimed margin over the parent is ``predicted - anchor``, so
    # the ledger needs it to grade a claim as a margin (``evidence.margin``). Null on claims
    # recorded before it existed, which grade against ``parent_overall`` instead.
    anchor: Mapped[float | None] = mapped_column(Float, nullable=True)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The levers moved, and how the prediction for each was arrived at.
    changes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    multi_lever: Mapped[bool] = mapped_column(Boolean, default=False)

    # The claim itself, and the field it was claiming against.
    predicted: Mapped[float | None] = mapped_column(Float, nullable=True)
    uncertainty: Mapped[float | None] = mapped_column(Float, nullable=True)
    upside: Mapped[float | None] = mapped_column(Float, nullable=True)
    best_overall: Mapped[float | None] = mapped_column(Float, nullable=True)
    methodology_version: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # How it was measured.
    iterations_requested: Mapped[int] = mapped_column(Integer, default=0)
    baseline_iterations: Mapped[int] = mapped_column(Integer, default=0)
    profile_test_id: Mapped[int | None] = mapped_column(ForeignKey("profile_tests.id"), nullable=True)
    # The firewall could not hold the full proposal (a field the provider cannot write, or
    # a value its selects don't offer, was dropped/reverted before benchmarking) — so the
    # benchmark measured the closest REACHABLE profile, not this claim. Grading such a row
    # would charge a plumbing failure to the model's evidence class, so the ledger reports
    # it as its own verdict and keeps it out of the calibration summary.
    unreachable: Mapped[bool] = mapped_column(Boolean, default=False)
    # Anything that makes the measurement less than a faithful reproduction of the proposal
    # (e.g. the parent's stored settings were unavailable, so the levers were pasted onto the
    # live profile instead). Read it before believing a verdict.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class QueuedJob(Base):
    """A submitted job waiting for the pipeline — the queue, on disk.

    A ticket used to live only in memory, on the argument that a queued job has by
    definition applied nothing and so has nothing to resume. That was true and beside the
    point: the person who queued twelve bets for the night pressed the button *once*, and a
    container recreate (a self-update after every merged PR, an OOM kill, a compose restart)
    silently emptied the line — reported as "cancelled a duel and every queued job vanished".
    So each queued ticket is written here with a JSON ``spec`` its kind's registered starter
    can rebuild the call from, and ``job_queue.restore`` re-queues the pending ones at startup
    inside ``RESUME_WINDOW_HOURS``. ``state`` walks pending → started | failed | cancelled |
    expired (too old to resume, or no starter for the kind).
    """

    __tablename__ = "queued_jobs"
    __table_args__ = (Index("ix_queued_jobs_state", "state"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(255))
    spec: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    state: Mapped[str] = mapped_column(String(16), default="pending")
    # Carried across a restart at least once (so the feed can say so).
    resumed: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class FirewallWrite(Base):
    """One write to the firewall — every ``setPipe``/reconfigure/pipe toggle PathBrain issues,
    with who issued it, what it cost the firewall, and how it went (``firewall_guard``).

    The write path was the one part of PathBrain with no instrument on it; this is the
    ledger that makes "what did PathBrain do before the drop?" one query. ``outcome`` is
    ``ok``, ``verified`` (the call timed out and a re-read showed it took — never reissued),
    ``failed``, or ``refused`` (it named a field PathBrain never writes).

    This ledger is also what disproved the theory it was first read against: the cost was
    one field in a handful of writes, never the rate, which is why the rate valve built
    around it is gone and this is not.
    """

    __tablename__ = "firewall_writes"
    __table_args__ = (Index("ix_firewall_writes_at", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    op: Mapped[str] = mapped_column(String(24))
    # The coordination-lock holder at the time ("duel#412", "profile_test#9"), best-effort.
    owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pipe_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    field: Mapped[str | None] = mapped_column(String(120), nullable=True)
    value: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    reconfigures: Mapped[int] = mapped_column(Integer, default=1)
    outcome: Mapped[str] = mapped_column(String(16), default="ok")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    # (``waited_ms`` was the guard's pacing wait, kept apart from ``latency_ms`` so
    # PathBrain's own rate limiting never read as firewall slowness. Nothing paces writes
    # now, so it is unmapped; the column stays in existing databases with its old rows.)
    # What this write cost the household, measured by ``link_watch``: the worst continuous
    # ping gap in the window around it, split by target (the box itself vs through it).
    # None means nothing was watching, which is not the same as zero and must not read as it.
    gap_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    box_gap_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    through_gap_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    watch: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    git_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)


class LinkGap(Base):
    """One continuous run of lost pings, whether or not PathBrain caused it.

    The unattributed rows are the point. A ledger that only recorded the gaps around writes
    could only ever conclude that writes cause gaps — it never looked anywhere else. Filing
    every gap the watch sees, with ``write_id`` set only when a write was actually in
    flight, is what turns "PathBrain broke the internet" from an impression into a ratio.
    """

    __tablename__ = "link_gaps"
    __table_args__ = (Index("ix_link_gaps_at", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: When the gap started (UTC, naive, like every other timestamp here).
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    #: "firewall" (its own address) or "through" (a public address beyond it).
    target: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[float] = mapped_column(Float)
    #: The write in flight at the time, or None — the control.
    write_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    op: Mapped[str | None] = mapped_column(String(24), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(64), nullable=True)


# ``FirewallGuardState`` stood here: one row holding hands-off, the build last armed and
# the firewall's reachability, persisted so a restart could not clear a trip. It is gone
# with the valve it served — the write ledger showed the hazard was one field, not the
# write rate, so there is no state to keep and nothing to arm. The table is left alone in
# existing databases rather than dropped; nothing reads it.


class AlertAck(Base):
    """One acknowledgement: "I have seen this, stop showing it until it changes."

    A diagnostic banner is worth showing the first time and noise every time after, and
    PathBrain has several that stay true for weeks (the ladder's round health, a fading
    crown, a saturated threshold). Dismissing one in the browser only would be per-device
    and forgotten on the next deploy, so the acknowledgement is a row: which alert
    (``key``), the *situation* it was acknowledged for (``signature``), and enough of that
    situation (``state``) for the alert to decide later whether things have got materially
    worse — see ``alerts.status``.
    """

    __tablename__ = "alert_acks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    signature: Mapped[str] = mapped_column(String(64))
    state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    acked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    acked_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class WriteProbeStatus(str, enum.Enum):
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WriteProbe(Base):
    """One write-and-ping run: what a firewall write cost the network, measured.

    ``samples`` is the raw per-packet series per target (``{t, rtt_ms}``, rtt_ms None for a
    loss) and ``steps`` the per-operation summary derived from it. The raw series is kept
    because the summary answers today's question and the series answers tomorrow's — the
    same raw-then-derive discipline the benchmark plugins follow.
    """

    __tablename__ = "write_probes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[WriteProbeStatus] = mapped_column(
        Enum(WriteProbeStatus), default=WriteProbeStatus.RUNNING
    )
    stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: ``"single"`` — one write, decomposed into its field-write and reload halves; or
    #: ``"sweep"`` — every writable field stepped and reverted in turn. The steps differ in
    #: shape (a sweep's carry ``param``/``phase``/``index``), so a reader has to be told
    #: which question the row answers rather than inferring it from the step names.
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True, default="single")
    changes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    firewall_target: Mapped[str | None] = mapped_column(String(64), nullable=True)
    through_target: Mapped[str | None] = mapped_column(String(64), nullable=True)
    steps: Mapped[list | None] = mapped_column(JSON, nullable=True)
    samples: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    verdict: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FieldRecord(Base):
    """One real-browser page-load record from the field recorder extension (S32).

    Append-only and raw: ``record`` is the JSON object exactly as the extension posted it,
    never reshaped (the extension keeps only a hostname, never a URL). The server adds when
    it arrived and which firewall profile was live, as far as PathBrain already knew without
    asking the firewall (``field_ingest.known_fingerprint``): ``firewall_fingerprint`` is NULL
    when nothing trustworthy was known. ``fingerprint_source`` names where it came from and
    ``fingerprint_seen_at`` when that reading was taken, so a reader can judge its age.
    SQLite triggers refuse UPDATE and DELETE on this table (``database._migrate_field_records``).
    """

    __tablename__ = "field_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    record: Mapped[dict] = mapped_column(JSON)
    firewall_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    fingerprint_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    fingerprint_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LabSample(Base):
    """One page load the desktop lab measured (`lab`): the extension's record, unchanged,
    against the run whose profile was live. Append-only; whether it counts is decided at
    read time (`lab.summary`: the run completed, and the load fell inside its window)."""

    __tablename__ = "lab_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("runs.id"), index=True)
    # The device name set in the extension. None means the extension was given no name.
    device: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # "wired" or "wifi", as set for the PC when it sent this. None means nobody had set it.
    link: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Measured in hours that let the PC test while someone uses it (`testing_hours`). Judged apart.
    any_time: Mapped[bool] = mapped_column(Boolean, default=False)
    # Measured by a device on trial (`PcKey.trial`). Shown for that device, never counted for a profile.
    trial: Mapped[bool] = mapped_column(Boolean, default=False)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    # What measured it (`LoadStamp`). None means it is not known, as for every load from before these.
    extension_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Such as "Edge 143". None means it is not known.
    browser: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The site list in force. None means it is not known (`lab.sites_before_stamps`).
    sites: Mapped[list[str] | None] = mapped_column(SiteListJSON, nullable=True)
    record: Mapped[LabRecord] = mapped_column(LabRecordJSON)


class LabPair(Base):
    """Two tests a session ran back to back on one PC (`lab_pairs`), written once both are stored:
    which came first, and why they were run. Append-only, and it holds no result: who won is worked
    out from the two tests' page loads on every read, by the rule in force."""

    __tablename__ = "lab_pairs"
    __table_args__ = (UniqueConstraint("first_run_id", "second_run_id", name="uq_lab_pair_runs"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # When the second test began.
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    first_run_id: Mapped[int] = mapped_column(Integer, ForeignKey("runs.id"))
    second_run_id: Mapped[int] = mapped_column(Integer, ForeignKey("runs.id"), index=True)
    # The device name set in the extension. None means the extension was given no name.
    device: Mapped[str | None] = mapped_column(String(64), nullable=True)
    why: Mapped[PairWhy] = mapped_column(String(16))


class RunSiteLoads(Base):
    """One run's page loads per site on PathBrain's own browser, for the results table.

    A cache, never the source: derived from the run's raw (`results_table.read_in`), so a
    raw of a megabyte or more is parsed once instead of on every page view. Safe to empty."""

    __tablename__ = "run_site_loads"

    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("runs.id"), primary_key=True)
    loads: Mapped[SiteLoads] = mapped_column(SiteLoadsJSON)


class PcReport(Base):
    """What a test PC said about itself (`pc_rank`): append-only, the latest few are read."""

    __tablename__ = "pc_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # The device name set in the extension. None means the extension was given no name.
    device: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    report: Mapped[MachineReport] = mapped_column(MachineReportJSON)


class PcLinkSetting(Base):
    """How a person said a test PC is connected (`pc_links`): append-only, the latest counts."""

    __tablename__ = "pc_link_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # The device name set in the extension. None means the extension was given no name.
    device: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # "wired" or "wifi". None means it was set back to "not set".
    link: Mapped[str | None] = mapped_column(String(8), nullable=True)


class TestingHoursSetting(Base):
    """When a test PC may measure, as a person set it (`testing_hours`): append-only, the latest
    counts."""

    __tablename__ = "testing_hours_settings"
    __test__ = False  # not a pytest class

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # The device name set in the extension. None means the extension was given no name.
    device: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    hours: Mapped[TestingHours] = mapped_column(TestingHoursJSON)


class AlldayPair(Base):
    """What the test queue owes the firewall (`test_queue`): the settings that were live, and the
    other profile its tests may leave on. ``baseline`` is what goes back. While ``finished_at`` is
    empty the firewall may still be on the other one. All-day testing counts its pairs here too
    (``measured``)."""

    __tablename__ = "allday_pairs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    # None means the settings have not been confirmed back yet.
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The device name set in the extension.
    device: Mapped[str] = mapped_column(String(64))
    home_fingerprint: Mapped[str] = mapped_column(String(40), index=True)
    rival_fingerprint: Mapped[str] = mapped_column(String(40))
    baseline: Mapped[list] = mapped_column(PipesJSON)
    # A write has begun and was not confirmed, so the firewall may be part-way between the two.
    unsure: Mapped[bool] = mapped_column(Boolean, default=False)
    measured: Mapped[bool] = mapped_column(Boolean, default=False)  # both halves were measured
    # None means it ended as planned.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class FirstLookPass(Base):
    """One press of "first look" (`first_look`): a shuffled list of profiles, one PC test each.
    While ``finished_at`` is empty it carries on whenever its PC is free."""

    __tablename__ = "first_look_passes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # None means it still has tests to do.
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The PC all of it is measured on. None means no PC has started on it.
    device: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The person agreed to switch settings never timed on this line (`known_good.quiet_fields`).
    untimed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Page loads per site in each test.
    loads: Mapped[int] = mapped_column(Integer, default=1)
    # Booked for the night instead of the race: when it may start and when it ends. Until then the
    # list is shuffled and run again. None means it runs once, as soon as a PC is free.
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Why it ended early. None means it did not.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class FirstLookTurn(Base):
    """One profile's test in a pass. ``place`` is its place in the chain; a profile measured again
    to carry on a broken chain has a second row at the same place."""

    __tablename__ = "first_look_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pass_id: Mapped[int] = mapped_column(ForeignKey("first_look_passes.id"), index=True)
    place: Mapped[int] = mapped_column(Integer)
    fingerprint: Mapped[str] = mapped_column(String(40))
    tries: Mapped[int] = mapped_column(Integer, default=0)
    # The run that measured it. None means it has not been measured.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True, index=True)
    # Why it was passed over. None means it was not.
    skipped: Mapped[str | None] = mapped_column(Text, nullable=True)


class NasTrialNight(Base):
    """One booked night of trying the NAS as a test device (`nas_trial`), instead of the nightly race."""

    __tablename__ = "nas_trial_nights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # None means it is still to come or under way.
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Why it ended early, or what last went wrong. None means nothing did.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class NasTrialPair(Base):
    """Profile a against b on the PC and on the NAS's Edge, minutes apart. ``a`` equals ``b`` when a
    profile is measured against itself."""

    __tablename__ = "nas_trial_pairs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    night_id: Mapped[int] = mapped_column(ForeignKey("nas_trial_nights.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    a: Mapped[str] = mapped_column(String(40))
    b: Mapped[str] = mapped_column(String(40))
    # The profile the PC had already found better. None means a profile against itself.
    pc_winner: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # The PC's run on a. None means it was not measured.
    pc_a: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    # The NAS's run on a. None means it was not measured.
    nas_a: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    # The PC's run on b. None means it was not measured.
    pc_b: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    # The NAS's run on b. None means it was not measured.
    nas_b: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    # Why it was not finished. None means it was, or is under way.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class PcKey(Base):
    """One browser's key to PathBrain, made when it was connected (`pc_keys`). Revoked, never deleted."""

    __tablename__ = "pc_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    device: Mapped[str] = mapped_column(String(64), index=True)
    # SHA-256 of the key. The key itself is random and is kept only by the extension.
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # When it was disconnected or replaced. None means it still works.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A browser being tried out (`edge_container`): it measures only when a person asks, and its loads are kept apart.
    trial: Mapped[bool] = mapped_column(Boolean, default=False)


class BlindSessionStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BlindSession(Base):
    """A sitting of the removed Blind test, which switched profiles while a person browsed.
    Nothing starts one any more. The table stays so that one cut off by the update that removed
    the feature still gets its ``baseline`` put back at startup (`blind_restore`)."""

    __tablename__ = "blind_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # None means the session hasn't ended yet.
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[BlindSessionStatus] = mapped_column(
        Enum(BlindSessionStatus), default=BlindSessionStatus.PENDING
    )
    fingerprint_a: Mapped[str] = mapped_column(String(40))
    fingerprint_b: Mapped[str] = mapped_column(String(40))
    pairs: Mapped[int] = mapped_column(Integer)
    # None means the firewall was never read, so there is nothing to put back.
    baseline: Mapped[list | None] = mapped_column(PipesJSON, nullable=True)
    # None means it ended without a problem (or is still going).
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class VerdictRecord(Base):
    """The history of **the Verdict** (`verdict.Verdict`): who was the crown, who named it,
    and why — one row each time the answer changes.

    The crown-churn ledger (``crown_events``) tracks the *pooled* crown statistic. This is
    the governing answer every reader acts on: a row is written by `verdict.record` when the
    Verdict's crown, source or policy differs from the newest row, so "when did the crown
    change, and on whose word?" is one indexed read. ``evidence`` keeps only the other
    judges' crown fingerprints (``{fused: fp, …}``), never their full readings.
    """

    __tablename__ = "verdicts"
    __table_args__ = (Index("ix_verdicts_decided_at", "decided_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # None means no profile could be named yet (an empty field under the version).
    fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # None means this is the first answer on record.
    previous_fingerprint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(20))
    policy: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str] = mapped_column(Text)
    # None means the version could not be read when the answer was recorded.
    methodology_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # None means the budget was not stated on the answer; else the Verdict's speed_budget.
    speed_budget: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # None means no other judge's crown was read on the way; else {judge: fingerprint}.
    evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class RingNomination(Base):
    """A profile put forward for the ring by an engine that found it promising.

    One chain: only Auto-apply writes the crown to the firewall. A challenger race or an
    experiment that finds a winner (with its promote option on) used to apply it directly;
    now it nominates the winner here and restores the baseline, and the ring seats the
    nominee against the crown as a live threat (`duel.contender_order`). The crown moves
    only if the nominee then wins in the ring. A nomination is open until the ring has
    decided a match involving the profile after it was made, or until it expires
    (`nominations.OPEN_DAYS`).
    """

    __tablename__ = "ring_nominations"
    __table_args__ = (Index("ix_ring_nominations_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    fingerprint: Mapped[str] = mapped_column(String(40))
    # "challenger" or "experiment": the engine that put it forward.
    source: Mapped[str] = mapped_column(String(20))
    # One sentence on why, shown as the ring seat's reason.
    reason: Mapped[str] = mapped_column(Text)


class RingRoundMs(Base):
    """One metric's raw milliseconds for one counted ring round, both sides. Append-only.

    The ring scores a round in the methodology's Overall; the speed budget is about raw
    milliseconds (how much slower than the fastest the crown may be). Before this table the
    ring kept only subscore points per crown leg, so the budget could only be judged on the
    pooled record. A row is written for each counted round (`duel._resolve`) and each of
    FCP and LCP that both sides measured, so the budget can be judged back to back
    (`methodology` judgement ``budget_judged_on == "ring"``). Never updated or deleted.
    """

    __tablename__ = "ring_round_ms"
    __table_args__ = (
        Index("ix_ring_round_ms_pair", "incumbent", "challenger"),
        Index("ix_ring_round_ms_duel", "duel_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    duel_id: Mapped[int] = mapped_column(Integer)
    # The round's number within its match (0-based, the match's counted rounds in order).
    round_index: Mapped[int] = mapped_column(Integer)
    # The methodology version the round was scored under.
    methodology: Mapped[str] = mapped_column(String(64))
    # The belt-holder's and the challenger's settings fingerprints.
    incumbent: Mapped[str] = mapped_column(String(40))
    challenger: Mapped[str] = mapped_column(String(40))
    # "fcp" or "lcp".
    metric: Mapped[str] = mapped_column(String(8))
    # The challenger leg's run median, and the mean of the usable belt legs flanking it.
    challenger_ms: Mapped[float] = mapped_column(Float)
    incumbent_ms: Mapped[float] = mapped_column(Float)
    challenger_run_id: Mapped[int] = mapped_column(Integer)
