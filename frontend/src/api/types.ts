// Shared TypeScript types mirroring the PathBrain backend API contract.

export interface Health {
  status: string;
  version: string;
}

export interface RunSummary {
  id: number;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  status: string;
  label?: string | null;
  // Headline axis scores under the current methodology (null until scored/comparable).
  // `overall` is the first-class corner roll-up (the headline figure, replacing SOPS).
  overall?: number | null;
  responsiveness?: number | null;
  speed?: number | null;
  smoothness?: number | null;
  // Every axis score under the current methodology (incl. "overall"), keyed by axis.
  axes?: Record<string, number> | null;
  // True when the run has a score but isn't comparable under the current methodology.
  legacy?: boolean;
  iterations: number;
  iterations_completed: number;
  per_iteration_ms?: number | null;
}

export interface RunEstimate {
  per_iteration_ms: number | null;
  /** What a PC's turn adds to each run, from that PC's own past rounds; null: no PC would join. */
  pc_turn_ms: number | null;
  chunk_iterations: number; // a longer request is done as several runs of at most this many
  based_on_runs: number;
  // Which tier of the recent-first ladder answered ("recent" = last 30 min, "today" = last
  // 6 h, "history" = the last few runs whatever their age), and what it rests on.
  basis?: "recent" | "today" | "history" | null;
  based_on_iterations?: number;
  window_minutes?: number | null;
  newest_age_s?: number | null;
  default_iterations: number;
  max_iterations: number;
}

// Where the window's stall time came from (PRD R7). dominant is the layer to act
// on: "network" is tunable (FQ-CoDel/quantum); "render" is main-thread, not.
export interface StallAttribution {
  network_ms: number;
  render_ms: number;
  unknown_ms: number;
  dominant: "network" | "render" | "mixed" | "unknown";
}

export interface AxisStat {
  median: number;
  p25: number;
  p75: number;
  p95: number;
  min: number;
  max: number;
}

// Methodology-aware rolling window: per-axis distributions under the current
// methodology (no single SOPS), plus the per-metric breakdown + attribution.
export interface RollingScore {
  window_hours: number;
  count: number;
  methodology: string;
  axes: MethodologyAxis[];
  axis_scores: Record<string, AxisStat>;
  subscores: Record<string, number>;
  metric_values: Record<string, number>;
  weights: Record<string, number>;
  attribution?: StallAttribution | null;
  // The crown: which metric subscores the Overall is actually computed from, how they are
  // combined, and their weights — read from the current methodology on every request. The
  // axes above are a *different* decomposition and have not been the Overall's inputs
  // since v5, so anything presenting "what the Overall is built from" must read these.
  overall_metrics?: string[];
  overall_required?: string[];
  overall_method?: string;
  overall_weights?: Record<string, number>;
}

export interface AxisSeriesPoint {
  run_id: number;
  timestamp: string;
  [axis: string]: number | string | null;
}

/** One trended series. `role: "headline"` is the Overall and the crown legs it is computed
 *  from; the axes are carried at `role: "axis"`, demoted rather than dropped. `source` says
 *  which dict the value came from, so one point builder serves both. */
export interface AxisSeriesEntry {
  key: string;
  label: string;
  role: string;
  source: "axis" | "metric";
  weight?: number | null;
  required?: boolean;
}

export interface AxisSeriesResponse {
  methodology: string;
  axes: AxisSeriesEntry[];
  points: AxisSeriesPoint[];
  /** The live crown, so a caption can state the rubric rather than assert a stale one. */
  overall_metrics: string[];
  overall_method: string;
  overall_weights: Record<string, number>;
}

export interface MonitoringStatus {
  enabled: boolean;
  interval_minutes: number;
  active: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface ProfileSpread {
  count: number;
  // Total iterations behind this spread (present on the completion axis).
  iterations?: number;
  confident: boolean;
  median: number;
  p25: number;
  p75: number;
  min: number;
  max: number;
}

export interface SettingsProfile {
  fingerprint: string;
  // `label` is the technical settings summary ("wan: 900Mbit q1514 t5ms") — what the
  // profile IS. `name` is its call sign ("Speedy Sloth") — what to CALL it. Views lead
  // with the name and keep the summary as secondary detail.
  label: string;
  name?: string;
  settings: Array<Record<string, unknown>> | null;
  count: number;
  iterations: number;
  confident: boolean;
  first_seen: string;
  last_seen: string;
  // Top-level distribution is Smoothness (the ranking axis).
  median: number;
  p25: number;
  p75: number;
  min: number;
  max: number;
  // Speed axis distribution (the other headline axis), shown alongside.
  speed: ProfileSpread | null;
  // Completion axis distribution; null until any run in the profile captured its
  // (infra) metrics.
  completion: ProfileSpread | null;
  // Per infra-metric medians, e.g. { dns: { median, count }, tcp: {...} }.
  completion_metrics: Record<string, { median: number; count: number }>;
  // Time-adjusted SOPS: median of (run SOPS − the day×hour historical norm).
  // Positive = this profile performs above the historical average for the times
  // it actually ran. Null until any run has a usable baseline.
  relative_sops: { delta_median: number; p25: number; p75: number; count: number } | null;
  // Median 0–100 score per axis (speed/smoothness/stability/completion).
  scores: Record<string, number>;
  // Median 0–100 *subscore* per scored metric (perception-calibrated grade). Drives the axis
  // scores + the custom-crown lens — NOT the canonical Overall (which is raw-based below).
  crown_scores: Record<string, number>;
  // Each crown metric's raw measurement mapped to its 0–100 percentile (rank) within the
  // field (no methodology grading) — the exact values the Overall corners over. Percentile
  // normalization gives every metric equal spread, so no one metric dominates; the scale
  // moves only when the measurements do, never when a grading threshold changes.
  crown_norm: Record<string, number>;
  // Single "closeness to the ideal Speed=100/Smoothness=100 corner" (higher = better);
  // null until both axes exist. This IS the crown basis: the highest Overall among
  // confident profiles is "best".
  overall: number | null;
  // IQR of the per-run Overall score (its own run-to-run variation). Null until scorable.
  overall_p25: number | null;
  overall_p75: number | null;
  // "% vs SQM off": percent improvement of this profile's Overall over the honest unshaped
  // baseline (the best Overall among measured "SQM off" profiles). Positive = shaping helps;
  // negative = this profile is worse than turning SQM off. Derived from the methodology's
  // Overall, so it re-derives when the methodology changes. Null when no baseline exists yet
  // or the profile has no Overall.
  pct_vs_sqm_off: number | null;
  // True when this profile is itself an "SQM off" baseline (a pipe with shaping disabled).
  is_sqm_off: boolean;
  // Setup-stripped decomposition: the Overall re-cornered over fcp/lcp with each run's own
  // nav dns+tcp+tls subtracted. API-only — no longer rendered anywhere on Settings Impact
  // (the measured-weather `weather_relative` below is the one surfaced "vs weather" reading).
  weather_adjusted_overall: number | null;
  // Time-adjusted ("vs typical") Overall: how much this profile beats its day×hour norm.
  // Informational only — it does not feed the crown; no longer a surfaced column
  // (superseded by weather_relative). Null until a usable baseline exists.
  relative_overall: { delta_median: number; p25: number; p75: number; count: number } | null;
  // "Wins above the weather": per-run Overall vs the median of OTHER profiles' runs in the
  // same measured-weather severity band (conditions from each run's own probe instruments,
  // not the clock). coverage = fraction of runs that had a usable cohort. Flag-and-steer
  // only — never a crown input. Null when no run had a cohort.
  weather_relative: {
    delta_median: number;
    p25: number;
    p75: number;
    count: number;
    coverage: number;
  } | null;
  // Median measured-weather severity (0–100 percentile; higher = harsher conditions) this
  // profile has been sampled under — a sampling-fairness readout.
  weather_severity: number | null;
  // Residual standing far above raw standing → "there may be something here".
  weather_beater: boolean;
  // "Overall (recent)": the crown grade recomputed over only the most recent
  // crown_window_iterations — the drift lens (what the Overall would be on current
  // evidence). The ranked `overall` pools all time. Null when the window is disabled,
  // the methodology isn't weighted, or the window lacks a required crown subscore.
  overall_recent: number | null;
  recent_iterations: number;
  recent_scores: Record<string, number>;
  // The field-as-prior reading (shrinkage.py): this profile's Overall shrunk toward the field's
  // centre by exactly as much as its own noise warrants, with the posterior SD. A 3000-iteration
  // profile does not move; a one-run 88 reads as the ~73 it probably is. Display only — the
  // crown is still the argmax of the raw `overall`. Null until the profile has an Overall, or
  // under a field-relative (corner) crown.
  overall_shrunk: number | null;
  overall_shrunk_se: number | null;
  // SE of the raw median Overall with the thin-profile floor (a one-run profile reads the
  // field's per-run noise, never zero).
  overall_se: number | null;
  // The posterior CEILING (shrunk + 2 SD) — the number the heirs card, the challenger race and
  // the duel's live-threat tier admit a thin profile on. `optimistic_p75` is the p75 it replaced.
  optimistic: number | null;
  optimistic_p75: number | null;
  // The pooled host adjustment (host_adjust.py): this profile's Overall with the measuring
  // machine's own speed priced out — each run's Overall less β · (its log host readings − the
  // field's reference machine), medianed over the runs that carry readings — beside how many
  // runs did and the shift it made (adjusted − raw). Display only; the crown is the raw argmax.
  // Null when no β is fitted or none of its runs carry host readings.
  overall_host_adjusted: number | null;
  host_adjusted_runs: number;
  host_adjustment: number | null;
  // Current form vs prior record: recent-window median Overall vs the rest of history,
  // significance-gated both directions. "fading" = pooled Overall propped by a past it no
  // longer delivers; "rising" = pooled Overall understates its present. Null when there
  // isn't enough history to split. Flag-and-steer only — never a crown input.
  form: {
    recent: number;
    prior: number;
    delta: number;
    threshold: number;
    direction: "rising" | "fading" | "steady";
    recent_n: number;
    prior_n: number;
  } | null;
  // Median of every numeric metric we collect (logical key → value), for the
  // dynamic chart axes + the table column selector.
  metrics: Record<string, number>;
  /** Which verdict placed this profile: the ring measured it, or pooled seeded it. */
  verdict_source?: "ring" | "pooled" | "unmeasured";
  // Under the fused order: the one-scale number this row is sorted on and what it is — the
  // fused Overall where the ring has fought the profile, its shrunk pooled Overall otherwise,
  // the raw pooled one when no posterior exists.
  primary_score?: number | null;
  primary_score_source?: "fused" | "shrunk" | "pooled" | null;
  /** Position under the primary ordering (1 = best). */
  primary_rank?: number | null;
  /** The ring's fitted strength and how many rounds stand behind it (null if unraced). */
  ring_rating?: number | null;
  ring_rounds?: number | null;
  /** Set when this profile sits far outside the field on a crown metric or the Overall. */
  outlier?: ProfileOutlier | null;
}

// A selectable non-metric numeric field (axis scores + run stats) the /api/metrics
// catalog doesn't describe; metric fields get their metadata from the catalog.
export interface ProfileField {
  key: string;
  label: string;
  unit: string;
  higher_is_better: boolean;
  group: string;
}

// One planned/applied firewall field write from "Apply this profile".
export interface ApplyProfileChange {
  pipe_uuid: string;
  param: string;
  value: string | number | boolean;
  label: string;
  field: string;
  field_label: string;
  from: string | number | boolean | null;
  to: string | number | boolean | null;
}

export interface ApplyProfileResult {
  ok?: boolean;
  preview?: boolean;
  fingerprint: string;
  label: string;
  // Present on preview responses: the writes that *would* happen.
  changes?: ApplyProfileChange[];
  // Present on commit responses: the writes that happened.
  applied?: Array<{ label: string; field_label: string; to: string | number | boolean | null }>;
  warnings: string[];
  already_applied: boolean;
  resulting_fingerprint?: string | null;
  // The single-iteration benchmark kicked after applying (when run_benchmark), if any.
  run_id?: number | null;
}

export interface ProfileFieldChange {
  pipe: string;
  field: string;
  field_label: string;
  from_value: string | number | boolean | null;
  to_value: string | number | boolean | null;
  direction: "higher" | "lower" | "changed";
}

export interface ProfileDiffSide {
  fingerprint: string;
  label: string;
  name?: string | null;
  // Field-normalized Overall (the crown corner we rank on), null if no crown data.
  overall: number | null;
  completion: number | null;
  // Time-adjusted Overall (median vs the day×hour norm), null if not computable.
  relative_overall: number | null;
  confident: boolean;
}

export interface ProfileDiff {
  best: ProfileDiffSide;
  comparison: ProfileDiffSide;
  // Overall gap (best − comparison); null when either side lacks a crown Overall.
  delta_abs: number | null;
  delta_pct: number | null;
  // Completion median delta (best − comparison); can move opposite to the Overall.
  completion_delta: number | null;
  // Time-adjusted advantage of best over comparison (their relative_overall gap).
  relative_delta: number | null;
  changes: ProfileFieldChange[];
}

// A pretender to the crown: a limited-data or stale profile whose *optimistic ceiling*
// (the crown corner over each metric's upper estimate — the same number the challenger
// race uses) could still clear the reigning crown's Overall. "Run these and one may
// dethrone the crown."
export interface CrownHeir {
  fingerprint: string;
  label: string;
  name?: string;
  // Why it isn't the crown yet: "limited-data" (under the iteration minimum),
  // "stale" (confident but not re-run recently), or "untested" (no ceiling estimate yet).
  reason: "limited-data" | "stale" | "untested";
  // Optimistic ceiling Overall (0–100) and how far it clears the crown (null when either
  // the ceiling or the crown's Overall isn't yet estimable — e.g. bootstrap).
  optimistic: number | null;
  margin: number | null;
  // Current (median) Overall, iterations collected, and iterations still needed to reach
  // confidence — so the card can show "N to go".
  overall: number | null;
  iterations: number;
  iterations_to_min: number;
  confident: boolean;
  // The prior methodology's Overall — present only when the field was seeded from one
  // (nothing comparable under the current version yet); orders the untested tier.
  prior_overall?: number | null;
  last_seen: string;
}

export interface CrownHeirs {
  // Top heirs, ranked by ceiling-above-crown (descending).
  items: CrownHeir[];
  // Every qualifying heir (drives the "N could beat your crown" badge), even beyond `items`.
  total: number;
  // How many `items` are returned (config challenger.heir_count).
  limit: number;
  // The reigning crown's Overall the ceilings are measured against (null in bootstrap).
  crown_overall: number | null;
}

// Effective best/worst threshold (and direction) a metric is *scored* with under the
// current methodology — used to flag a quadrant axis as "saturated" (every profile already
// past 'best', so its raw spread carries no score signal).
export interface MetricThreshold {
  best: number;
  worst: number;
  higher_is_better: boolean;
}

// Methodology health for one scored, non-zero-`best` metric: the share of profiles whose
// value already clears 'best' (so the metric scores ~100 and can't rank them). `flagged`
// when that share exceeds 50% — the threshold is too lenient to crown the fastest profile;
// `suggested_best` re-anchors it to the fastest value measured.
export interface MetricSaturation {
  key: string;
  label: string;
  unit: string;
  best: number;
  saturated_fraction: number;
  profiles: number;
  flagged: boolean;
  suggested_best: number | null;
  higher_is_better: boolean;
}

// One (weather covariate × crown metric) correlation from GET /settings/weather-sensitivity.
// `within_profile_spearman` is the causal signal (profile held fixed); `pooled_spearman` mixes
// in between-profile differences. `clean` covariates are profile-orthogonal (usable to adjust);
// shaped ones are moved by the shaper itself and shown for transparency only.
export interface WeatherSensitivityRow {
  covariate: string;
  covariate_label: string;
  clean: boolean;
  role: string | null;
  metric: string;
  metric_label: string;
  metric_higher_is_better: boolean;
  pooled_spearman: number | null;
  pooled_n: number;
  within_profile_spearman: number | null;
  within_profile_profiles: number;
  metric_direction: "increases" | "decreases" | "none";
  weather_sensitive: boolean;
}

// One outcome's share of within-profile run-to-run variance the clean covariates jointly
// explain — the ceiling on any covariate-based weather adjustment. `explained_share` null
// means the decomposition couldn't answer, and `why` says the reason. `within_sd` /
// `residual_sd` are the ± run noise before and after the best linear use of the covariates
// (residual can read slightly WORSE when the covariates are useless — the honest
// out-of-sample price of fitting them).
export interface WeatherVarianceOutcome {
  outcome: string;
  outcome_label: string;
  unit: string;
  covariates_used: string[];
  runs: number;
  profiles: number;
  explained_share: number | null;
  r2: number | null;
  within_sd: number | null;
  residual_sd: number | null;
  why: string | null;
}

export interface WeatherVariance {
  min_runs: number;
  min_runs_per_profile: number;
  outcomes: WeatherVarianceOutcome[];
  // One sentence: the explained share of the Overall's noise, or why it can't be said yet.
  headline: string;
}

export interface WeatherSensitivity {
  crown_metrics: string[];
  covariates: { key: string; clean: boolean; role: string | null; label: string }[];
  within_profile_min_points: number;
  trend_rho: number;
  runs_analyzed: number;
  profiles_analyzed: number;
  rows: WeatherSensitivityRow[];
  variance: WeatherVariance;
}

export interface SeededField {
  version: string;
  best_fingerprint: string | null;
  best_name: string | null;
  best_prior_overall: number | null;
  profiles_without_data: number;
  profiles_seeded: number;
  // True when the current version already has a crown of its own (the seed then orders only
  // the unmeasured rest); false when the prior crown is standing in for one.
  current_crown?: boolean;
}

export interface SettingsProfilesResponse {
  profiles: SettingsProfile[];
  count: number;
  min_runs: number;
  // Total iterations a profile needs to be "confident" (the unit of signal).
  min_iterations: number;
  complete_only: boolean;
  // The "SQM off" baseline Overall that "% vs SQM off" is measured against (best Overall
  // among measured SQM-off profiles). Null until a baseline test has run.
  sqm_off_overall: number | null;
  // The prior behind `overall_shrunk` / `optimistic`: the field's centre, between-profile τ
  // (null when flat), pooled per-run noise, and the basis of each. Null under a corner crown.
  shrinkage: {
    mean: number;
    tau: number | null;
    run_noise: number;
    profiles: number;
    noise_profiles: number;
    basis: "fitted" | "flat";
    noise_basis: "fitted" | "default";
    ceiling_z: number;
  } | null;
  // The POOLED crown: confident and highest all-time Overall. Kept as its own field and
  // deliberately NOT re-pointed at the ring — the duel's matchmaking reads it as the
  // independent opinion, and pointing it at the ring would make the ladder choose who gets
  // checked against the ladder.
  best_fingerprint: string | null;
  // The field's primary ordering — the ring where it has real head-to-head evidence,
  // pooled where it doesn't. `profiles` arrives sorted by it.
  ranking?: "fused" | "ring" | "pooled";
  // Under the fused order: how many profiles each kind of score placed.
  score_sources?: { fused: number; shrunk: number; pooled: number } | null;
  primary_best_fingerprint?: string | null;
  primary_best_source?: "ring" | "pooled" | "unmeasured";
  // How many profiles each verdict is placing.
  ring_rated_count?: number;
  seeded_count?: number;
  // The current methodology's crown metric set — the metrics the Overall corners over
  // (fcp/lcp/stall_time under v8). The table pins these as its standings columns so the
  // displayed columns are the ones that actually compute Overall.
  overall_metrics: string[];
  // Fingerprints statistically tied with the crown (co-leaders): the crown's median lead
  // over these is within run-to-run noise, so the UI flags them as a tie rather than
  // implying the crown is decisively better. Excludes the crown itself; empty when the
  // crown stands clearly apart.
  co_leaders: string[];
  // The measured signal-to-noise behind the #1 verdict: the crown's Overall + its standard
  // error, the gap to the runner-up, and the significance threshold (σ · pooled SE of the
  // medians). `clear_lead` is true only when the gap clears that bar. Null when no crown.
  crown_confidence: CrownConfidence | null;
  // The profile the firewall is on right now (best-effort live discovery), so the UI
  // can flag the active row. Null when discovery is unavailable.
  current_fingerprint: string | null;
  // When the "vs weather" residual ranking's top profile differs from the raw crown:
  // the crown may be weather-confounded — race these two. Null when they agree.
  weather_crown_suspect: {
    fingerprint: string;
    label: string;
    delta_median: number;
    coverage: number;
  } | null;
  // The pooled host adjustment's readout: the ring's β (per host reading, Overall points per
  // log unit), the field's reference machine in ms, how many runs carried readings, and the
  // raw vs host-adjusted argmax. Null when `duel.host_adjust` is off.
  host_adjust: {
    active: boolean;
    beta: Record<string, number> | null;
    pairs: number;
    heldout_gain: number | null;
    why: string;
    runs_with_readings: number;
    reference: Record<string, number> | null;
    crown_raw: string | null;
    crown_adjusted: string | null;
  } | null;
  // The host-adjusted argmax when it differs from the raw crown: the crown may owe its rank to
  // a faster machine during its runs — race these two. Null when they agree.
  host_crown_suspect: {
    fingerprint: string;
    label: string;
    name: string | null;
    overall: number | null;
    overall_host_adjusted: number;
    host_adjustment: number | null;
    crown_fingerprint: string;
    crown_label: string;
    crown_name: string | null;
    crown_overall: number | null;
    crown_overall_host_adjusted: number | null;
    crown_host_adjustment: number | null;
    why: string;
  } | null;
  // The ghost-crown signal: the crown's current form significantly trails its own prior
  // record, so the bar challengers must clear may be stale. Null when steady/rising.
  crown_fading: ({ fingerprint: string; label: string } & NonNullable<SettingsProfile["form"]>) | null;
  // The recent-evidence window the informational `overall_recent` column is computed
  // over (iterations per profile; 0 = column disabled). The verdict pools all time.
  crown_window_iterations: number;
  // Selectable non-metric numeric fields for the chart axes + column selector.
  fields: ProfileField[];
  best_diff: ProfileDiff | null;
  // The crown's heirs — limited-data / stale profiles that could still beat it.
  heirs: CrownHeirs;
  // Set when nothing has a comparable run under the current methodology yet (right after a
  // publish): the heirs, the race and the ladder are ordered by the prior version's standings.
  seeded?: SeededField | null;
  // Per-metric effective thresholds (for the saturated-axis warning), keyed by metric key.
  metric_thresholds: Record<string, MetricThreshold>;
  // Methodology health: scored metrics whose 'best' is too lenient to rank profiles
  // (saturating >50%), with a suggested re-anchor.
  saturation: MetricSaturation[];
  // Profiles far outside the field on a crown metric / the Overall (see ProfileOutlier).
  outliers?: OutlierSummary;
}

// One "Test this profile up to the minimum" session.
export interface ProfileTest {
  id: number;
  status: "pending" | "running" | "complete" | "failed";
  fingerprint: string;
  label: string | null;
  iterations: number;
  run_id: number | null;
  error: string | null;
  // Live step readout: snapshot → apply → verify → benchmark → restore → done/failed.
  stage: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  // Best-effort label of whatever holds the coordination lock (for queued tests).
  lock_owner: string | null;
}

export interface ProfileTestStart extends QueuePlacement {
  id: number;
  fingerprint: string;
  iterations: number;
  current_iterations: number;
  min_iterations: number;
  // Which of the two lengths ran: "top_up" (to the confidence minimum) or "exact" (the
  // caller named a count — a re-measurement, which a confident profile can still have).
  mode?: "top_up" | "exact";
}

export interface ChallengerRace {
  id: number;
  status: "pending" | "running" | "complete" | "failed" | "cancelled";
  time_budget_s: number;
  auto_promote: boolean;
  iterations_run: number;
  // Iterations spent re-measuring the crowned incumbent so challengers race a
  // contemporaneous bar (counted within iterations_run).
  incumbent_refreshes: number;
  leader_fingerprint: string | null;
  leader_label: string | null;
  winner_fingerprint: string | null;
  promoted: boolean;
  eliminated: Array<{ fingerprint: string; label: string | null; reason: string }>;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  lock_owner: string | null;
}

// Starting a profile re-run: which profiles, how long each, and where it landed in the queue.
export interface RefreshStart extends QueuePlacement {
  id: number | null;
  iterations: number;
  top: number | null;
  fingerprints?: number | null;
}

// Testing arbitrary settings (an AI suggestion, an Explore candidate) plus where it landed.
export interface TestSettingsStart extends QueuePlacement {
  id: number;
  fingerprint: string;
  iterations: number;
  label: string | null;
  existing_iterations?: number;
  warnings?: string[];
}

export interface RaceStart extends QueuePlacement {
  id: number;
  contenders: number;
  auto_promote: boolean;
}

export interface ProfileRefresh {
  id: number;
  status: "pending" | "running" | "complete" | "failed" | "cancelled";
  profiles_total: number;
  profiles_done: number;
  iterations_run: number;
  current_fingerprint: string | null;
  current_label: string | null;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  lock_owner: string | null;
}

export interface ProfileRefreshPreview {
  profiles: number;
  iterations: number;
  total_iterations: number;
  per_iteration_ms: number | null;
  estimated_seconds: number | null;
  // Winner-first context: when set, only the top-N profiles run, ranked by their Overall
  // under `ranked_by` (the prior methodology). Both null for a full, unranked batch.
  top?: number | null;
  ranked_by?: string | null;
  // How many of an explicit fingerprint list were found (null for the other scopes).
  fingerprints?: number | null;
}

// One metric on which a profile sits far outside the field: its median, the field's
// median, the robust z (MAD-based), and whether that is the bad side for the metric.
export interface ProfileOutlierMetric {
  key: string;
  label: string;
  value: number;
  field_median: number;
  z: number;
  side: "worse" | "better";
}

export interface ProfileOutlier {
  metrics: ProfileOutlierMetric[];
  // Under the confidence minimum — most likely one bad run standing in for a median.
  thin: boolean;
}

// Field-level outlier summary: who is flagged, and how many of them are thin (re-measure)
// vs confident (a real result, however unwelcome).
export interface OutlierSummary {
  count: number;
  thin: number;
  confident: number;
  fingerprints: string[];
  threshold_z: number;
  min_profiles: number;
  method: string;
}

export interface VersionInfo {
  version: string;
  git_sha: string | null;
  git_sha_short: string | null;
  update_check: boolean;
  // The registry's :latest is not the running build, so there is something to pull.
  update_available: boolean;
  // Merged, but the image is still being built: nothing to pull yet.
  build_pending: boolean;
  // What an update would cut off right now, in words. Empty when it is safe.
  update_busy: string[];
  update_waiting_since: string | null;
  update_wait_error: string | null;
  latest_sha: string | null;
  latest_sha_short: string | null;
  compare_url: string | null;
  // True when a one-click self-update is wired up (Watchtower HTTP API configured); the
  // "Update now" button is shown only then.
  self_update: boolean;
  // Transparency: which upstream the check compares against, and when it last looked — so
  // "up to date" isn't a black box.
  update_repo?: string;
  update_branch?: string;
  checked_at?: string | null;
  error: string | null;
}

export type UpdateMode = "now" | "when_idle" | "force";

export interface UpdateTriggerResult {
  triggered: boolean;
  waiting?: boolean;
  detail?: string;
  attempt_id?: number | null;
}

// One recorded "Update now" attempt. `outcome` is how the CALL went; `verdict` is whether the
// build actually changed — the only thing that answers "did the update work?", and the reason
// this is persisted rather than logged (a successful update replaces the container's log).
export interface UpdateAttempt {
  id: number;
  created_at: string | null;
  url: string | null;
  token_sent: boolean;
  outcome: "requested" | "accepted" | "dropped" | "rejected" | "unreachable" | "not_configured" | string;
  http_status: number | null;
  response_body: string | null;
  error: string | null;
  elapsed_ms: number | null;
  git_sha_before: string | null;
  git_sha_after: string | null;
  verdict: "pending" | "confirmed" | "no_change" | "failed" | string;
  verdict_at: string | null;
  detail: string | null;
}

export interface UpdateLog {
  attempts: UpdateAttempt[];
  running_sha: string | null;
  verify_after_seconds: number;
}

export interface BuildChange {
  sha: string;
  title: string;
  pr: number | null;
  url: string;
}

export interface BuildChanges {
  from_sha: string | null;
  to_sha: string | null;
  changes: BuildChange[];
  error: string | null;
}

// Lines the repository's compose file has and the one this container was started from doesn't.
export interface DeploymentReport {
  checked: boolean;
  missing: { key: string; where: string; line: string; why: string }[];
}

export interface UpdateConfig {
  configured: boolean;
  url: string | null;
  token_set: boolean;
}

export interface CrownConfidence {
  overall: number;
  overall_se: number;
  runner_up_overall: number | null;
  gap_to_runner_up: number | null;
  noise_threshold: number | null;
  sigma: number;
  clear_lead: boolean;
  co_leader_count: number;
  confident_count: number;
}

export interface DerivationCohort {
  checked: number;
  drifting: number;
  consistent: boolean;
  drift_metrics: string[];
}

export interface CollectionShape {
  runs: number;
  urls: string[];
  loaf_present_frac: number;
  loaf_sources: string[];
  median_resources: Record<string, number>;
}

export interface CollectionComparison {
  urls_added: string[];
  urls_removed: string[];
  loaf_changed: boolean;
  loaf_present: { old: number; new: number };
  resource_shift: Record<string, { old: number; new: number }>;
  changed: boolean;
  oldest: CollectionShape;
  newest: CollectionShape;
}

export interface DerivationAudit {
  fingerprint: string;
  total_runs: number;
  current_derivation: string;
  oldest: DerivationCohort;
  newest: DerivationCohort;
  consistent: boolean;
  stale_history: boolean;
  collection: CollectionComparison;
}

export interface UpdateConnectionTest extends UpdateConfig {
  reachable: boolean;
  status: "ok" | "unreachable" | "not_configured";
  detail: string;
}

export interface ImpactSide {
  label: string;
  // The profile's call sign — what the sentence should read as ("Tall Garland"), with the
  // settings summary above kept as the detail for whoever wants the numbers.
  name?: string | null;
  fingerprint: string;
  median: number;
  count: number;
  iterations?: number;
}

export interface SettingsDiagnostics {
  total_completed: number;
  stamped: number;
  unstamped: number;
  distinct_profiles: number;
  with_latest_metrics: number;
  legacy_metrics: number;
  recent: Array<{
    id: number;
    created_at: string;
    label?: string | null;
    fingerprint: string | null;
  }>;
}

export interface SettingsImpact {
  changed: boolean;
  threshold_pct: number;
  min_runs?: number;
  min_iterations?: number;
  enough_data?: boolean;
  changed_at?: string;
  delta_abs?: number;
  delta_pct?: number | null;
  significant?: boolean;
  before?: ImpactSide;
  after?: ImpactSide;
}

export interface ScoreOut {
  sops: number;
  sops_stdev?: number | null;
  sops_min?: number | null;
  sops_max?: number | null;
  subscores: Record<string, number>;
  weights_used: Record<string, number>;
  metric_values: Record<string, number>;
  // True when this score predates the current rubric's metrics (legacy).
  legacy?: boolean;

  // Completion axis (pure-infra timing) — separate from SOPS. null when the run
  // captured none of its metrics.
  completion?: number | null;
  completion_stdev?: number | null;
  completion_min?: number | null;
  completion_max?: number | null;
  completion_subscores?: Record<string, number> | null;
  completion_weights_used?: Record<string, number> | null;
  completion_metric_values?: Record<string, number> | null;
}

export interface BenchmarkResult {
  id: number;
  plugin: string;
  success: boolean;
  error?: string | null;
  duration_ms?: number | null;
  metrics: Record<string, number | null>;
  details?: Record<string, unknown> | null;
}

export interface RunBaseline {
  run_id: number;
  // "best_profile" = averaged over the profile with the highest median SOPS;
  // "all" = averaged over the most recent completed runs (fallback).
  scope: "best_profile" | "all";
  profile_fingerprint: string | null;
  profile_label: string | null;
  profile_median_sops: number | null;
  // True when the viewed run already belongs to the best-scoring profile.
  is_best_profile: boolean;
  run_count: number;
  // plugin name -> { metric_key: mean_value }
  metrics: Record<string, Record<string, number>>;
}

// "Where's the pause?" diagnostic: the single longest void in one page load, which phase it
// falls in, and whether it's byte-delivery (network) or main-thread (render) bound.
export interface PauseDiagnostic {
  url: string;
  start_ms: number;
  end_ms: number;
  duration_ms: number;
  phase: "pre_fcp" | "fcp_lcp" | "lcp_load" | "post_load";
  attribution: "network" | "render" | "mixed" | "unknown" | null;
  fcp_ms: number | null;
  lcp_ms: number | null;
  load_ms: number | null;
}

// Profile-level roll-up of the "Where's the pause?" diagnostic — the median longest void per URL
// across a profile's runs, with the dominant phase and network/render attribution split.
export interface ProfilePauseUrl {
  url: string;
  runs: number;
  median_void_ms: number;
  phase: "pre_fcp" | "fcp_lcp" | "lcp_load" | "post_load";
  phase_fraction: number;
  attribution: "network" | "render" | "mixed" | "unknown" | null;
  network_fraction: number | null;
  render_fraction: number | null;
}

export interface ProfilePauseRollup {
  fingerprint: string;
  runs: number;
  run_cap: number;
  urls: ProfilePauseUrl[];
}

// Extends QueuePlacement because POST /run answers with the run *and* where it landed:
// a manual run queues behind whatever holds the pipeline, like every other job.
export interface RunDetail extends RunSummary, QueuePlacement {
  notes?: string | null;
  error?: string | null;
  settings_fingerprint?: string | null;
  settings?: Array<Record<string, unknown>> | null;
  config_used?: Record<string, unknown> | null;
  results: BenchmarkResult[];
  score: ScoreOut | null;
  pause_diagnostics?: PauseDiagnostic[] | null;
  // Was the MACHINE healthy while this run measured? The host-side readings the shaper
  // cannot move (browser context setup/close, timing reads, render to first paint) as a
  // ratio against what this machine does when it is well. A `degraded` run is quarantined
  // by the comparability gate; `strained` is noted and still counts. Null = never assessed,
  // which never quarantines.
  instrument_health?: InstrumentHealth | null;
  instrument_health_why?: string | null;
  // How loaded the NAS was over the run's window, and by whom (backend `host_pressure`).
  host_pressure?: HostPressure | null;
  host_pressure_why?: string | null;
}

export interface InstrumentHealth {
  verdict: "healthy" | "strained" | "degraded";
  // The run's median ratio across its comparable host-side readings — what the verdict is on.
  ratio: number;
  ratios: Record<string, number>;
  readings: Record<string, number>;
  baseline: Record<string, number>;
  quantities: number;
  baseline_samples?: number;
}


export interface SeriesPoint {
  run_id: number;
  timestamp: string;
  label?: string | null;
  overall?: number | null;
  responsiveness?: number | null;
  speed: number | null;
  smoothness: number | null;
  stability?: number | null;
  completion?: number | null;
  // Every axis score, metric subscore (0-100) and raw metric value under the current
  // methodology, keyed by axis or metric key.
  axes?: Record<string, number> | null;
  subscores?: Record<string, number> | null;
  values?: Record<string, number> | null;
}

export interface SeriesResponse {
  points: SeriesPoint[];
}

export interface TestApplyStep {
  step: string;
  ok: boolean;
  detail: string;
}

// ── Shotgun Sweep ────────────────────────────────────────────────────────────
export interface SweepParamRange {
  enabled: boolean;
  min: number;
  max: number;
  step: number;
}

// A shaper field the sweep can vary (from /sweep/fields, driven by the shaper-field
// registry) — its label, unit, and a sensible starting range for the UI control.
export interface SweepField {
  key: string;
  label: string;
  unit: string | null;
  default: SweepParamRange;
  // Only ever swept downward from the value the pipe is on now (bandwidth): any variant
  // above it is dropped before the sweep starts.
  never_above_live?: boolean;
}

export interface SweepPipe {
  uuid: string;
  label: string;
  direction?: string | null;
}

// A range per swept field (keyed by field key, e.g. "quantum"/"target") plus the pipes
// to vary. The field set is dynamic — whatever the registry marks sweepable.
export interface SweepSpec {
  [field: string]: SweepParamRange | SweepPipe[] | undefined;
  // Pipes to sweep; the parameter grid runs on each (one pipe varied at a time).
  // Omitted/empty = the single default pipe.
  pipes?: SweepPipe[];
}

export interface SweepResult {
  index: number;
  pipe_uuid?: string | null;
  pipe_label?: string | null;
  run_id: number | null;
  sops: number | null;
  created_at: string | null;
  relative: TrendRelative | null;
  // Each swept field's value for this variant (quantum/target + any future field).
  [field: string]: number | string | null | TrendRelative | undefined;
}

export interface Sweep extends QueuePlacement {
  id: number;
  status: "pending" | "running" | "complete" | "cancelled" | "failed";
  dry_run: boolean;
  iterations: number;
  dwell_s: number;
  pipe_uuid: string | null;
  total_variants: number;
  completed_variants: number;
  baseline: Record<string, number | string | null> | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  active: boolean;
  results: SweepResult[];
}

export interface SweepPreview {
  variants: { quantum?: number; target?: string }[];
  total_variants: number;
  eta_ms: number | null;
  per_iteration_ms: number | null;
  cap: number;
  // Variants dropped because they would raise a pipe's bandwidth above its live rate.
  skipped_above_live?: Record<string, unknown>[];
}

export interface TestApplyResult {
  provider: string;
  pipe_uuid: string | null;
  pipe_label: string | null;
  param: string;
  original: number;
  test_value: number;
  changed: boolean;
  restored: boolean;
  ok: boolean;
  error: string | null;
  steps: TestApplyStep[];
}

// ── Historical trends (day-of-week × hour-of-day baselines) ──────────────────
export interface TrendCell {
  weekday: number; // 0 = Mon … 6 = Sun
  hour: number; // 0–23, viewer-local
  median: number;
  p25: number;
  p75: number;
  count: number;
}

export interface TrendHourCell {
  hour: number;
  median: number;
  p25: number;
  p75: number;
  count: number;
}

export interface TrendWeekdayCell {
  weekday: number;
  median: number;
  p25: number;
  p75: number;
  count: number;
}

export interface TrendHeatmapResponse {
  metric: string;
  label: string;
  unit: string;
  higher_is_better: boolean;
  total: number;
  window_days: number;
  cells: TrendCell[];
  by_hour: TrendHourCell[];
  by_weekday: TrendWeekdayCell[];
}

export interface TrendRelative {
  metric: string;
  label: string;
  unit: string;
  higher_is_better: boolean;
  current: number | null;
  baseline: number;
  p25: number;
  p75: number;
  count: number;
  baseline_source: "exact" | "hour" | "weekday" | "global";
  delta: number | null;
  delta_pct: number | null;
  z: number | null;
  percentile: number | null;
  better: boolean | null;
  band: "typical" | "mild" | "strong" | "unknown";
}

export interface TrendRelativeResponse {
  weekday: number;
  hour: number;
  window_hours: number;
  window_days: number;
  min_samples: number;
  // The current methodology's crown measurements (what we rank on today), so the UI can
  // feature the same day×hour "vs typical" matrix for them without a hardcoded set.
  crown_metrics?: string[];
  metrics: Record<string, TrendRelative>;
}

export interface Threshold {
  best: number;
  worst: number;
}

export interface WeightsResponse {
  weights: Record<string, number>;
  thresholds: Record<string, Threshold>;
}

export interface FqCodelPipe {
  download_bandwidth: string | null;
  upload_bandwidth: string | null;
  quantum: number | null;
  limit: number | null;
  target: string | null;
  interval: string | null;
  ecn: boolean | null;
  flows: number | null;
  queues: number | null;
  scheduler: string | null;
  extra: Record<string, unknown>;
}

export interface DnsProvider {
  name: string;
  server: string;
}

export interface HostPort {
  host: string;
  port: number;
}

export interface BrowserConfig {
  urls: string[];
  timeout_s: number;
  wait_until: string;
  headless: boolean;
  screenshot: boolean;
  har: boolean;
  http3: boolean;
  force_quic_origins: string[];
  // The client every page is loaded as (see BrowserClient) — part of the methodology's
  // collection once a version declares one, like the URL list.
  headless_mode: string;
  hide_automation: boolean;
  user_agent: string;
  viewport: { width: number; height: number };
  locale: string;
  timezone_id: string;
}

// The browser client a page load is measured as. A site serves a headless shell, a
// phone-sized viewport or an automated client a different page than it serves a person,
// so this is the other half of what a browser metric is a mean over.
export interface BrowserClient {
  headless_mode: string;
  hide_automation: boolean;
  user_agent: string;
  viewport: { width: number; height: number } | null;
  locale: string;
  timezone_id: string;
  // Forces QUIC onto every listed origin — an origin without HTTP/3 fails outright.
  http3: boolean;
}

// The tools that overlap the head-to-head duels (`pathbrain.frozen`).
export type FrozenKind =
  | "sweep"
  | "experiment"
  | "race"
  | "profile_test"
  | "refresh"
  | "baseline_test"
  | "explore";

export interface FrozenTool {
  kind: FrozenKind;
  label: string;
  why: string;
  frozen: boolean;
  /** Another tool this one cannot run without. */
  needs: FrozenKind | null;
}

export interface BenchmarkConfig {
  /** One switch per overlapping tool; true = frozen. */
  frozen_tools: Record<string, boolean>;
  icmp: { targets: string[]; count: number; interval_s: number; timeout_s: number };
  dns: { providers: DnsProvider[]; hostnames: string[]; timeout_s: number };
  tcp: { targets: HostPort[]; timeout_s: number };
  tls: { targets: HostPort[]; timeout_s: number };
  http: { urls: string[]; timeout_s: number };
  browser: BrowserConfig;
  iterations: number;
  monitoring: { enabled: boolean; interval_minutes: number };
  // Settings-vs-responsiveness correlation. `min_iterations` is the maturity/confidence
  // threshold: total iterations a profile needs before it's trusted / crownable.
  correlation: {
    min_iterations: number;
    min_runs?: number;
    significant_change_pct?: number;
    crown_tie_min_margin?: number;
    crown_tie_iqr_fraction?: number;
  };
  experiment: ExperimentConfig;
  rubric_version: string;
  weights: Record<string, number>;
  thresholds: Record<string, Threshold>;
  [key: string]: unknown;
}

// A "test the current settings for X minutes" session — a time-boxed data-collection loop
// on the live profile (no firewall write). Chunked into <=5-iteration runs so partial
// completion keeps its data.
export interface CurrentTest extends QueuePlacement {
  id: number;
  status: "pending" | "running" | "complete" | "failed" | "cancelled" | null;
  label: string | null;
  duration_s: number;
  iterations_run: number;
  runs_created: number;
  run_ids: number[];
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  lock_owner?: string | null;
  /** Until its last round is done, estimated; null: not running, or nothing timed yet. */
  seconds_left?: number | null;
}

export interface BaselinePipeState {
  uuid: string | null;
  label: string | null;
  enabled: boolean;
}

export interface BaselineTest extends QueuePlacement {
  id: number;
  status: "pending" | "running" | "complete" | "failed" | "cancelled" | null;
  trigger: "manual" | "scheduled" | string;
  iterations: number;
  settle_s: number;
  iterations_run: number;
  runs_created: number;
  run_ids: number[];
  baseline: BaselinePipeState[];
  error: string | null;
  stage: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  lock_owner?: string | null;
}

export interface BaselineConfig {
  enabled: boolean;
  hour: number;
  minute: number;
  iterations: number;
  settle_seconds: number;
  // IANA zone the hour/minute are interpreted in (the browser zone captured on save);
  // "" = container-local fallback.
  timezone: string;
  next_run_at: string | null;
}

export interface ProviderHealth {
  provider: string;
  ok: boolean;
  [key: string]: unknown;
}

export interface DiscoverResponse {
  provider: string;
  pipes: FqCodelPipe[];
  snapshot_id: number | null;
}

export interface ConfigSnapshot {
  id: number;
  created_at: string;
  provider: string;
  label?: string | null;
  data: Record<string, unknown>;
}

export interface PluginInfo {
  name: string;
  description: string;
}

// One entry from the backend metric registry — the single source for display
// metadata (label/description/unit/direction), axis membership and rubric.
export interface MetricCatalogEntry {
  key: string;
  source_key: string;
  plugin: string;
  label: string;
  description: string;
  unit: string;
  axis: "sops" | "completion" | null;
  weight: number;
  best: number | null;
  worst: number | null;
  higher_is_better: boolean;
  // Chronological/logical display rank (lower = earlier in a page load).
  order: number;
}

export interface MetricsCatalog {
  metrics: MetricCatalogEntry[];
}

export interface ExperimentWindow {
  days: number[];
  start_hour: number;
  end_hour: number;
}

export interface ExperimentConfig {
  enabled: boolean;
  dry_run: boolean;
  auto_promote: boolean;
  window: ExperimentWindow;
  pipe_uuid: string;
  param: string;
  candidates: Array<number | string>;
  dwell_minutes: number;
  min_trials_per_value: number;
  improve_pct: number;
}

export interface ExperimentResult {
  medians: Record<string, number>;
  baseline_value: string;
  baseline_median: number | null;
  winner: string | null;
  winner_median: number | null;
  action: string;
  final_value: string;
}

export interface ExperimentSummary {
  id: number;
  created_at: string;
  finished_at: string | null;
  status: string;
  param: string;
  candidates: Array<number | string>;
  dry_run: boolean;
  baseline_value: string | null;
  trial_count: number;
  result: ExperimentResult | null;
}

export interface ExperimentTrial {
  id: number;
  created_at: string;
  value: string;
  sops: number | null;
  run_id: number | null;
  applied: boolean;
}

export interface ExperimentDetail extends ExperimentSummary {
  trials: ExperimentTrial[];
}

export interface ExperimentStatusInfo {
  enabled: boolean;
  dry_run: boolean;
  auto_promote: boolean;
  in_window: boolean;
  window: ExperimentWindow;
  param: string;
  candidates: Array<number | string>;
  active_experiment_id: number | null;
}

export interface ExperimentsResponse {
  status: ExperimentStatusInfo;
  experiments: ExperimentSummary[];
}

// ── Methodology layer (versioned interpretation) ──
export interface MethodologyAxis {
  key: string;
  label: string;
  role: string;
}

export interface MethodologyMetric {
  key: string;
  axis: string | null;
  plugin: string;
  source_key: string;
  label: string;
  description: string;
  unit: string;
  weight: number;
  best: number | null;
  worst: number | null;
  higher_is_better: boolean;
  required: boolean;
  order: number;
}

// The site list a methodology owns. Every browser metric is a mean over the pages loaded,
// so the list is part of the version's identity: a version that declares one quarantines
// runs measured against any other set. Absent on code-shipped versions that measure
// whatever Config says.
export interface MethodologyCollection {
  browser_urls: string[];
  http_urls: string[];
  site_set: string;
  // The declared client, absent on versions published before the client joined the
  // collection (those ignore the client stamp, as a version with no sites ignores the sites').
  client?: BrowserClient | null;
  client_set?: string | null;
}

// How a methodology builds the Overall from its metrics (v5+). Absent on older versions.
export interface MethodologyOverall {
  method: string; // e.g. "weighted"
  metrics: string[];
  required?: string[];
  weights?: Record<string, number>;
}

export interface MethodologyDefinition {
  axes: MethodologyAxis[];
  metrics: MethodologyMetric[];
  collection?: MethodologyCollection | null;
  overall?: MethodologyOverall | null;
}

export interface MethodologySummary {
  version: string;
  rubric_version: string;
  derivation_version: string;
  created_at: string | null;
  notes: string | null;
  is_current: boolean;
  axes: MethodologyAxis[];
  metric_count: number;
  scored_metric_count: number;
  required_metrics: string[];
  collection?: MethodologyCollection | null;
}

export interface MethodologyDetail extends MethodologySummary {
  definition: MethodologyDefinition;
}

export interface MethodologiesResponse {
  methodologies: MethodologySummary[];
  count: number;
  // Which version scores runs "at present", the version this build ships as latest, and the
  // config pin (null when unpinned → follows code_default). current_version < code_default ⇒
  // pinned to an older rubric.
  current_version?: string;
  code_default?: string;
  pinned?: string | null;
  // Code-shipped versions after code_default that were never recorded here (v18, v19):
  // what the "Score under" picker can switch to. Picking one is a publish.
  candidates?: MethodologyCandidate[];
}

export interface MethodologyCandidate {
  version: string;
  notes: string;
  pooled_read: "all" | "epochs";
  same_scale_as: string | null;
  crown_within_speed_budget?: boolean;
}

export type Comparability = "exact" | "partial" | "incomparable";

export interface RunScore {
  run_id: number;
  methodology_version: string;
  is_at_measure: boolean;
  comparability: Comparability;
  missing_metrics: string[];
  axis_scores: Record<string, number>;
  subscores: Record<string, number>;
  weights_used: Record<string, number>;
  metric_values: Record<string, number>;
  bands: Record<string, { stdev?: number; min?: number; max?: number }>;
  computed_at: string | null;
}

export interface RunScoresResponse {
  run_id: number;
  at_measure_version: string | null;
  scores: RunScore[];
}

export interface RegradeSummary {
  methodology: string;
  total: number;
  scored: number;
  exact: number;
  partial: number;
  incomparable: number;
  skipped: number;
}

// Returned by the heavy async endpoints (regrade/rescore/rederive): they kick off a
// background job and hand back its id; progress is tracked in the jobs feed.
export interface JobStart {
  job_id: string;
}

// One entry in the universal "running jobs" feed (GET /api/jobs).
export interface Job {
  id: string;
  kind: string; // regrade | rescore | rederive | run | run_series | sweep | profile_test | experiment
  label: string;
  status: "running" | "succeeded" | "failed";
  current: number | null;
  total: number | null;
  message: string | null;
  // The technical settings summary behind a job's call sign ("Download: 880Mbit q3550 t3
  // i60 ecn | …"). The row leads with the name, which is what identifies a profile at a
  // glance; this is the detail, shown on hover rather than wrapped over three lines.
  detail?: string | null;
  error: string | null;
  href: string | null;
  // When set, this job is a chunk nested under the broader job with this id (the parent line).
  parent_id?: string | null;
  // When set, POST here to cancel this job (a chunk cancels itself; a parent cancels the whole
  // operation). Absent → not cancellable.
  cancel_url?: string | null;
  // True once a cancel has been received and the job is stopping at its next seam: the X
  // gives way to "stopping…", so a second press isn't the only sign the first was heard.
  cancel_requested?: boolean;

  started_at: string;
  finished_at: string | null;
  // Milliseconds remaining as of this response — deliberately a duration, not a formatted
  // string (which can't be counted down) and not an absolute server timestamp (which would
  // be read against the browser's clock, putting any skew straight into the number). The
  // client anchors it to its own clock on arrival and ticks from there; each poll re-anchors.
  // null when the job genuinely can't be estimated — better than a fabricated countdown.
  eta_ms?: number | null;
  // How the estimate was reached: "scheduled" (a time-boxed job's real deadline),
  // "measured" (units left x measured unit cost), "observed" (this job's own rate so far),
  // "queued" (the job hasn't started — this is how much work it is, not how long is left).
  eta_basis?: "scheduled" | "measured" | "observed" | "queued" | null;
  // True while the job is still waiting on the coordination lock. Its clock hasn't started,
  // so `eta_ms` is a duration of work rather than a remaining time and must NOT be ticked
  // down — a queued job's finish time moves out for as long as it waits.
  queued?: boolean;
  // Expected duration of ONE unit of this job's work — an iteration, a sweep variant, a
  // profile. The same number the ETA is built from, so the bar and the countdown can't
  // form separate opinions about how fast the job is going. It lets the bar advance
  // *within* the unit in progress instead of standing still until the counter ticks;
  // null when the job has no units (a time-boxed window) or none has finished yet.
  unit_ms?: number | null;
  // The full length of a TIME-BOXED job's window (a duel session, a challenger race, "test
  // current for 20 minutes"), null for a job made of countable units. Those jobs have no
  // unit total at all, so the bar had nothing to draw but the indeterminate sweep — which
  // reads the same at minute one of a six-hour duel as at minute three hundred. With the
  // window, `eta_ms` (what's left) over this (what it's left of) is real, exact progress:
  // the share of the agreed window already spent, from the same deadline the countdown
  // beside it is anchored on.
  window_ms?: number | null;
  // How long this job has held the benchmark pipeline without reporting progress (null =
  // it is progressing, or isn't the holder). It replaces the countdown when set: a
  // time-boxed job past its deadline floors at "finishing…", which is precisely the
  // reading a wedged job gives for as long as it stays wedged.
  stalled_ms?: number | null;
}

// The gate every benchmark session queues on. A feed of "waiting" rows says everyone is
// waiting; this says what they are waiting on, and whether it is still alive.
export interface PipelineStatus {
  busy: boolean;
  owner: string | null;
  held_for_s: number | null;
  // Seconds since the holder last showed progress. Not the same question as held_for_s —
  // a duel window is meant to run for hours, so age proves nothing and silence is what
  // distinguishes a session from a wedge.
  stalled_for_s: number | null;
  stale_after_s: number;
  waiting: number;
  evictions: number;
  last_eviction: { owner: string; quiet_s: number; held_s: number; at: number } | null;
}

export interface JobsResponse {
  jobs: Job[];
  running: number;
  pipeline?: PipelineStatus;
}

// Consolidated raw export (GET /history/dump). The shape is intentionally loose —
// it's a debugging/analysis payload rendered as raw JSON, not a typed view model.
export interface DataDumpRun {
  id: number;
  created_at: string | null;
  status: string;
  label: string | null;
  iterations: number;
  settings_fingerprint: string | null;
  score: Record<string, unknown> | null;
  results: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface DataDump {
  generated_at: string;
  count: number;
  limit: number;
  runs: DataDumpRun[];
}

// Profile-centric AI export: each profile's tunable settings → runs → raw scoring metrics,
// plus the methodology objective and the shaper field model. Purpose-built to feed an LLM
// that suggests new (untested) profiles. Typed loosely — the payload is deeply nested and
// consumed as raw JSON (view / copy / download).
export interface OptimizerExport {
  generated_at: string;
  profile_count: number;
  runs_per_profile_limit: number;
  [key: string]: unknown;
}

// AI (OpenRouter) settings, as returned to the UI — the API key is masked to a hint.
export interface AiConfig {
  configured: boolean;
  key_hint: string;
  model: string;
  prompt: string;
  default_prompt: string;
}

export interface AiModel {
  id: string;
  name: string;
  context_length: number | null;
  prompt_price: string | null;
}

// One proposed profile from the model: a settings object (only the fields it's changing) +
// a rationale. `settings` shape is model-authored, so it's loosely typed.
export interface AiSuggestion {
  settings?: Record<string, unknown>;
  rationale?: string;
  [key: string]: unknown;
}

// One deterministic settings→outcome relationship computed server-side (Spearman ρ over the
// exported profiles): a writable field on a pipe vs a crown metric.
export interface FieldSensitivity {
  pipe: string;
  field: string;
  field_label: string;
  metric: string;
  metric_label: string;
  spearman: number | null;
  n: number;
  distinct_values: number;
  metric_direction: "increases" | "decreases" | "none";
  effect: "improves" | "worsens" | "none";
  summary: string;
}

// One lever's "what the top-Overall profiles share" contrast (top quartile vs the rest).
export interface LeverSignature {
  pipe: string;
  field: string;
  field_label: string;
  pattern: "higher" | "lower" | "sweet_spot" | "none";
  top_value: number;
  top_range: [number, number];
  field_range: [number, number];
  field_median: number;
  shift: number | null;
  concentration: number | null;
  cliffs_delta: number | null;
  top_n: number;
  rest_n: number;
  summary: string;
}

export interface TopProfileSignature {
  available?: boolean;
  reason?: string;
  top_profiles?: number;
  rest_profiles?: number;
  top_fraction?: number;
  levers?: LeverSignature[];
}

// One deterministic "collect more data here" recommendation: a lever with a promising but
// under-sampled signal, and the values to measure next.
export interface CoverageGap {
  pipe: string;
  field: string;
  field_label: string;
  distinct_values: number;
  measured_range: [number, number];
  overall_rho: number | null;
  pattern: "higher" | "lower" | "sweet_spot" | "none" | null;
  sweepable: boolean;
  action: "extend_lower" | "extend_higher" | "resolve";
  suggested_values: number[];
  rationale: string;
  priority: number | null;
}

// The model's own interpreted relationship (its read of the levers), separate from the
// deterministic map above.
export interface AiRelationship {
  pipe?: string;
  field?: string;
  metric?: string;
  direction?: "inverse" | "linear" | "none" | string;
  confidence?: string;
  evidence?: string;
  [key: string]: unknown;
}

export interface AiSuggestResult {
  model: string;
  raw: string;
  suggestions: AiSuggestion[];
  // The model's interpreted settings→metric relationships (may be empty if it omitted them).
  relationships?: AiRelationship[];
  // The model's data-collection requests (where it wants more data before trusting a signal).
  data_requests?: Record<string, unknown>[];
  // The deterministic relationships we computed and sent to the model.
  field_sensitivity?: FieldSensitivity[];
  // What the top-Overall profiles share, per lever (catches sweet spots correlations miss).
  top_profile_signature?: TopProfileSignature;
  // Deterministic "collect more data here" recommendations (promising but under-sampled levers).
  coverage_gaps?: CoverageGap[];
  usage: Record<string, number>;
  profiles_sent: number | null;
  // Size of the JSON payload sent to the model, so the UI can show how big the request was.
  payload_bytes?: number | null;
}

// One Server-Sent Event from the streaming suggest endpoint (/ai/suggest/stream).
export type AiStreamEvent =
  | {
      type: "meta";
      profiles_sent: number | null;
      payload_bytes: number;
      model: string;
      field_sensitivity?: FieldSensitivity[];
      top_profile_signature?: TopProfileSignature;
      coverage_gaps?: CoverageGap[];
    }
  | { type: "reasoning"; delta: string }
  | { type: "content"; delta: string }
  | {
      type: "done";
      model: string;
      raw: string;
      reasoning: string;
      suggestions: AiSuggestion[];
      relationships?: AiRelationship[];
      data_requests?: Record<string, unknown>[];
      usage: Record<string, number>;
    }
  | { type: "error"; error: string };

// ── Crown follower ("Follow best") ─────────────────────────────────────────────────

// What named a Verdict's crown: "ring" (every methodology, S20), or "pooled" on a fresh
// install before the ring has decided anything. When the desktop lab decides: "lab" (in front
// on the PC's pairs) or "lab_hold" (nothing compared yet). Older checks and Verdict rows may name a
// crowning policy that has since been removed ("fused", "duel", "math", "lcp_first",
// "fcp_first"), so the field stays a string.
export type CrownSource = "ring" | "pooled" | "lab" | "lab_hold" | string;

// One crown against the field's fastest median FCP and fastest median LCP, leg by leg
// (`pooled_field.leg_gaps`). Positive delta = slower. `clear` = the gap is past twice the
// noise of the two medians; otherwise it is noise, never a cost.
// The speed budget (`crowning.speed_budget`): Auto-apply will not follow a crown clearly
// slower than the field's fastest LCP / FCP by more than these percentages.
export interface SpeedBudget {
  enabled: boolean;
  lcp_pct: number;
  fcp_pct: number;
}
export interface SpeedBudgetCheck extends SpeedBudget {
  checked: boolean;
  within?: boolean;
  over?: { leg: "lcp" | "fcp"; pct: number; limit_pct: number; delta_ms: number }[];
  replaced?: { fingerprint: string; source: string } | null;
}

// The crown rule of a methodology that keeps it within the speed budget (v20).
export interface CrownBudget extends SpeedBudget {
  applied: boolean;
  none_within: boolean;
  passed_over: {
    fingerprint: string;
    name: string | null;
    over: { leg: "lcp" | "fcp"; pct: number; limit_pct: number; delta_ms: number }[];
  }[];
}

export interface LegGap {
  ms: number;
  fastest_ms: number;
  delta_ms: number;
  pct: number;
  bar_ms: number | null;
  clear: boolean;
  is_fastest: boolean;
  // Under a per-era methodology (v19): the instrument era both medians come from, the day it
  // started (null for the first era) and who holds that era's fastest median on this leg.
  era?: number;
  era_since?: string | null;
  fastest_name?: string | null;
}
export interface LegGaps {
  fcp?: LegGap;
  lcp?: LegGap;
}
export interface FastestLegHolder {
  fingerprint: string;
  name: string | null;
  label: string | null;
  ms: number;
  iterations: number;
}
export interface FastestLegs {
  profiles: number;
  fcp: FastestLegHolder;
  lcp: FastestLegHolder;
  // Per-era read (v19): the newest era's fastest is the top level; `since` is when it began.
  read?: "epochs";
  era?: number;
  since?: string | null;
}

export interface CrownFollowConfig {
  enabled: boolean;
  interval_minutes: number;
  // The LCP-first crown's band: a profile qualifies within this many percent of the best LCP.
  lcp_band_pct?: number;
  // The FCP-first crown's band: a profile qualifies within this many percent of the best FCP.
  fcp_band_pct?: number;
  speed_budget?: SpeedBudget;
  // Who decides the crown under the current methodology: the ring, always. source
  // "methodology": the version states every number, so the budget above does not crown.
  judgement?: CrownJudgement;
}

export interface CrownJudgement {
  version: string;
  source: "methodology" | "settings";
  crowned_by: "ring" | "policy";
  ring_crown_rule: string;
  ring_min_margin: number;
  tie_sigma: number;
  tie_min_margin: number;
  min_ring_rounds: number;
  speed_budget: SpeedBudget;
  budget_judged_on: "ring" | "pooled";
  allow_unshaped_crown: boolean;
  // What the overnight ring scores head to head: speed plus smoothness (the version's own
  // Overall) or fastest on paper (FCP and LCP only). Picked on the crown card.
  crown_measure: CrownMeasure;
}

export type CrownMeasure = "speed_smoothness" | "fastest_on_paper";

// The ring's latest fresh champion: the profile the Verdict crowns by.
export interface DuelChampion {
  fingerprint: string;
  label: string | null;
  // Call sign, resolved by fingerprint (absent on payloads built before naming).
  name?: string | null;
  duel_id: number;
  finished_at: string;
  decisive: boolean;
  // From the standings: consecutive sessions ended holding the belt, and whether the fit
  // behind it is still mostly prior.
  consecutive_sessions?: number;
  provisional?: boolean;
}

// The result of one crown-follower check (tracking + optional apply).
export interface CrownCheckResult {
  checked_at: string;
  enabled: boolean;
  crown_fingerprint: string | null;
  crown_label: string | null;
  // The profile's call sign ("Speedy Sloth"), resolved by fingerprint at read time so a
  // rename lands here too. The label beside it is the technical settings summary — every
  // view leads with the name and keeps the summary as the detail.
  crown_name?: string | null;
  crown_changed: boolean;
  // The Verdict this check acted on: "ring" (older checks name a removed crowning policy).
  policy?: string;
  governing_fingerprint?: string | null;
  governing_label?: string | null;
  governing_name?: string | null;
  governing_source?: CrownSource;
  governing_detail?: string;
  duel_champion?: DuelChampion | null;
  live_fingerprint: string | null;
  on_crown: boolean | null;
  applied: boolean;
  apply_skipped: string | null;
  error: string | null;
}

// Crown-churn statistics: how often the crowned best profile changes.
export interface CrownFollowStats {
  // Which history the churn is counted on: the Verdict's own (once it has one) or, until
  // then, the older pooled crown ledger.
  basis?: "verdict" | "pooled";
  tracked_since: string | null;
  total_changes: number;
  changes_24h: number;
  changes_7d: number;
  changes_30d: number;
  changes_per_day: number | null;
  distinct_crowns_30d: number;
  last_change_at: string | null;
  current_crown_fingerprint: string | null;
  current_crown_label: string | null;
  current_crown_name?: string | null;
  current_reign_hours: number | null;
  mean_reign_hours: number | null;
  median_reign_hours: number | null;
}

// ── The Verdict (GET /verdict) ───────────────────────────────────────────────────────
// The one answer to "which profile is the crown": the profile Auto-apply follows, who named
// it and why. Every view that marks a crown reads this, never a field of its own.
/** How far the winner is in front of the next profile. */
export interface Lead {
  runner_up: string;
  pct: number;
  /** The next one minus the winner, by measure, in its own unit (ms for FCP and LCP). */
  behind: Record<string, number>;
  profiles: number;
  pairs: number; // comparisons the winner rests on, light tests too
  unmet: number; // others it has not played a head-to-head with
}

export interface VerdictNow {
  policy: string;
  // null: with the PC deciding, it hasn't compared two profiles yet.
  fingerprint: string | null;
  lead?: Lead; // absent: the PC doesn't decide, or there is no other profile
  source: string;
  detail: string;
  duel_champion: DuelChampion | null;
  speed_budget: Record<string, unknown> | null;
  // The other judges' crowns read on the way (evidence, never acted on).
  fused?: unknown;
  math?: unknown;
  lcp_first?: unknown;
  fcp_first?: unknown;
}

// One past answer; a row is written only when the crown, its judge or the policy changed.
export interface VerdictHistoryEntry {
  decided_at: string | null;
  fingerprint: string | null;
  previous_fingerprint: string | null;
  source: string;
  policy: string;
  detail: string;
  methodology_version: string | null;
  speed_budget: Record<string, unknown> | null;
  evidence: Record<string, unknown> | null;
}

export interface VerdictOut {
  verdict: VerdictNow;
  history: VerdictHistoryEntry[];
}

// One crown-ledger row: a crown change, or a follower firewall apply.
export interface CrownEventOut {
  id: number;
  created_at: string | null;
  kind: "change" | "apply" | string;
  fingerprint: string;
  previous_fingerprint: string | null;
  label: string | null;
  previous_label: string | null;
  // Call signs for the same two fingerprints (see CrownCheckResult.crown_name).
  name?: string | null;
  previous_name?: string | null;
  overall: number | null;
  applied: boolean;
  error: string | null;
  detail: string | null;
}

export interface CrownFollowStatus {
  config: CrownFollowConfig;
  // The ring's latest fresh champion (or null), as the Verdict read it.
  duel_champion: DuelChampion | null;
  status: { last_check_at: string | null; last_result: CrownCheckResult | null };
  stats: CrownFollowStats;
  events: CrownEventOut[];
}

// ── Both crowns side by side (GET /settings/crowns) ─────────────────────────────────
// The pooled crown answers "best record across all history we've measured"; the duel
// champion answers "who beat whom, same weather, head to head". They can disagree — the
// Dashboard shows both and marks which one automation follows.

export interface PooledCrown {
  vs_paper?: PaperCost | null;
  vs_fastest?: LegGaps | null;
  fingerprint: string;
  label: string | null;
  name?: string | null;
  overall: number | null;
  since: string | null;
  reign_hours: number | null;
  // The crown's LIVE pooled Overall — the ledger `overall` above was recorded at
  // crowning time and can be days stale; this one shares a vintage with the duel side.
  overall_now?: number | null;
  overall_iterations?: number;
}

export interface DuelCrown {
  fingerprint: string;
  label: string | null;
  name?: string | null;
  duel_id: number;
  finished_at: string | null;
  consecutive_sessions: number;
  decisive: boolean;
  // False once the verdict ages past `freshness_days` — shown, but marked expired.
  fresh: boolean;
  freshness_days: number;
  wins: number;
  losses: number;
  draws: number;
  matchups: number;
  beaten: string[];
  // Which rule named it ("rating" = the standings' #1 by fitted rating, the default;
  // "lineal" = the belt) and whether it also holds the lineal title.
  rule?: string | null;
  holds_belt?: boolean;
  // The champion's LIVE pooled Overall (same scale and vintage as the pooled side's
  // overall_now) — the number that lets the two crowns be compared at all.
  overall_now?: number | null;
  overall_iterations?: number;
  vs_paper?: PaperCost | null;
  vs_fastest?: LegGaps | null;
}

// The mathematical crown: the confident profile with the lowest median FCP × median LCP in
// raw milliseconds. No perception curve, no weights; a reference that is never followed.
// What a verdict costs against the fastest on paper (positive = slower). `*_clear` says a
// leg's gap clears twice the noise of the two medians; `within_noise` that neither does.
export interface PaperCost {
  is_math: boolean;
  fcp_ms: number;
  lcp_ms: number;
  fcp_delta_ms: number;
  lcp_delta_ms: number;
  fcp_pct: number;
  lcp_pct: number;
  product_pct: number;
  fcp_bar_ms?: number | null;
  lcp_bar_ms?: number | null;
  fcp_clear?: boolean;
  lcp_clear?: boolean;
  within_noise: boolean;
}

export interface MathCrown {
  fingerprint: string;
  name: string | null;
  label: string | null;
  kind: "math";
  fcp_ms: number;
  lcp_ms: number;
  product: number;
  iterations: number;
  profiles: number;
  runner_up: { fingerprint: string; name: string | null; label: string | null; fcp_ms: number; lcp_ms: number } | null;
  vs_fastest?: LegGaps | null;
}

// The LCP-first crown: the fastest median FCP among confident profiles whose median LCP is
// within `band_pct` of the best. A candidate for the real crown; opt-in under Auto-apply.
export interface LcpFirstProfile {
  fingerprint: string;
  name: string | null;
  label: string | null;
  fcp_ms: number;
  lcp_ms: number;
  iterations: number;
}

export interface LcpFirstCrown extends LcpFirstProfile {
  kind: "lcp_first";
  band_pct: number;
  lcp_limit_ms: number;
  lcp_behind_pct: number;
  fcp_gain_ms: number;
  best_lcp: LcpFirstProfile;
  qualifiers: number;
  profiles: number;
  qualifying: LcpFirstProfile[];
  vs_paper?: PaperCost | null;
  vs_fastest?: LegGaps | null;
}

// The mirror: the fastest median LCP among confident profiles whose median FCP is within
// `band_pct` of the best. Opt-in under Auto-apply.
export interface FcpFirstCrown extends LcpFirstProfile {
  kind: "fcp_first";
  band_pct: number;
  fcp_limit_ms: number;
  fcp_behind_pct: number;
  lcp_gain_ms: number;
  best_fcp: LcpFirstProfile;
  qualifiers: number;
  profiles: number;
  qualifying: LcpFirstProfile[];
  vs_paper?: PaperCost | null;
  vs_fastest?: LegGaps | null;
}

export interface CrownsOut {
  math?: MathCrown | null;
  lcp_first?: LcpFirstCrown | null;
  fcp_first?: FcpFirstCrown | null;
  fastest?: FastestLegs | null;
  // "ring": the ring decides the crown.
  policy: string;
  pooled: PooledCrown | null;
  duel: DuelCrown | null;
  // The fused verdict (the Overall page's crown), whatever the policy.
  fused: FusedCrown | null;
  // Champion's live pooled Overall minus the crown's — how far apart the two verdicts
  // sit on the one scale they share. Null until both have a live Overall.
  overall_delta?: number | null;
  governing: {
    source: CrownSource;
    fingerprint: string | null;
    detail: string;
    speed_budget?: SpeedBudgetCheck | null;
  };
  agree: boolean;
  follow_enabled: boolean;
  on_crown: boolean | null;
  checked_at: string | null;
}

// ── The fight card: who fights whom if a duel started now ───────────────────────────

export interface DuelCardEntry {
  position: number;
  fingerprint: string;
  name: string | null;
  label: string | null;
  overall: number | null;
  iterations: number | null;
  confident: boolean | null;
  // Why it's in the queue: a contender near the crown, a limited-data/stale heir, or untested.
  reason: string;
  // What the RING says: its fitted head-to-head rating, the optimistic ceiling the queue is
  // ordered by, and the reason it sits where it does under the "ring" model.
  rating?: number | null;
  ceiling?: number | null;
  ring_why?: string | null;
  // Priority tier: 0 pooled crown, 1 contender, 2 untested. The ladder never gives the ring
  // to a lower tier while a higher one still has someone waiting.
  tier?: number;
  tier_name?: string;
  // Already decided against the champion within the rematch window. NOT a skip — the
  // cooldown only orders within a tier, so this bout still runs, just after its equals.
  on_cooldown: boolean;
}

export interface DuelCard {
  incumbent: {
    fingerprint: string;
    name: string | null;
    label: string | null;
    overall: number | null;
    iterations: number | null;
    // Why this profile defends: the reigning champion carrying its belt in, or the pooled
    // crown standing in because there's no fresh decisive champion.
    why?: string;
    is_duel_champion?: boolean;
    // Under the fused crowning policy the Overall ranking's #1 defends, and the queue leads
    // with the profiles the fit over both records cannot yet separate from it.
    is_overall_best?: boolean;
  } | null;
  queue: DuelCardEntry[];
  total?: number;
  contenders: "ring" | "leaders" | "heirs" | "levers" | "pc";
  top_n: number;
  rematch_hours?: number;
  champion_freshness_days?: number;
  rating_prior_pairs?: number;
  rank_sigma?: number;
  iterations_per_round?: number;
  // The belt-holder's own ring rating — the bar every ceiling is measured against.
  incumbent_rating?: number | null;
  contender_modes?: string[];
  // Set when there's nothing to race (e.g. no confident crown yet).
  reason: string | null;
}

// ── Duel ladder (head-to-head adjudication) ─────────────────────────────────────────

// What the stopping rule actually demands of a bout, computed server-side. A pair cap
// below the rule's reach makes every matchup a draw — invisible from the raw numbers.
export interface DuelDecisionCost {
  // Fastest possible verdict: the fewest consistently one-sided pairs that can decide.
  sweep_pairs: number | null;
  // The same thing in plain language: N wins in a row ends a bout on the spot.
  streak_pairs?: number | null;
  // Pair-wins rule only: the win COUNT needed at the cap (null under the margins rule,
  // which judges by how much each pair was won, not how many).
  wins_needed: number | null;
  win_rate_needed: number | null;
  // Margins rule only: the peek-corrected threshold actually applied, and the correction.
  nominal_alpha?: number;
  peek_penalty?: number;
  // True when the rule can mostly (or never) reach a verdict at these settings.
  restrictive: boolean;
}

export interface DuelPreset {
  key: "snap" | "quick" | "balanced" | "strict";
  label: string;
  alpha: number;
  min_pairs: number;
  max_pairs: number;
  streak_wins: number;
  // Measured consequences, not adjectives — what this choice actually does.
  summary: string;
  detail: string;
}

export interface DuelConfig {
  enabled: boolean;
  hour: number;
  minute: number;
  // The window's finish time, derived server-side from start + duration. The page edits
  // the schedule as a start/finish pair and PUTs both; `duration_minutes` stays the
  // canonical value the engine counts down.
  end_hour: number;
  end_minute: number;
  timezone: string;
  duration_minutes: number;
  min_pairs: number;
  max_pairs: number;
  min_margin: number;
  rematch_hours: number;
  champion_freshness_days: number;
  rank_sigma?: number;
  rating_prior_pairs?: number;
  // Seconds to let the link settle after writing a profile before measuring it. Applied
  // to both sides of every pair, so it never favours a side.
  settle_seconds: number;
  // The evidence bar: the edge worth detecting, and the false-positive rate.
  p1: number;
  alpha: number;
  // How a bout is judged: "margins" (paired signed-rank — uses HOW MUCH each pair was
  // won by) or "pair_wins" (the legacy sign test — counts winners, ignores margins).
  method: "margins" | "pair_wins";
  methods: ("margins" | "pair_wins")[];
  // The single dial that answers "how sure before calling a winner". Hand-editing any
  // derived field reads back as "custom" rather than pretending a preset is active.
  preset: "snap" | "quick" | "balanced" | "strict" | "custom";
  // An explicit "N wins in a row ends it" (0 = derived from the statistical threshold).
  streak_wins: number;
  // Run the ladder perpetually rather than once a night, and the pause between sessions.
  continuous: boolean;
  continuous_gap_minutes: number;
  // The exploration share: this fraction of every session's window (0–0.5) is spent
  // measuring Explore's top bet, `explore_iterations` each, so the ring keeps getting new
  // profiles to duel. 0 = off.
  explore_share?: number;
  explore_iterations?: number;
  // Who the champion fights: the profiles nearest the crown, or the exploring heirs order.
  contenders: "ring" | "leaders" | "heirs" | "levers";
  contender_top_n: number;
  // Which rule names the champion — the WINNER the ring reports, what the crowning policy
  // applies. "rating" (default) — the standings' #1 by fitted head-to-head rating,
  // measured to name the true best 7–11 points more often than the belt over a month of
  // nights. "lineal" — the title: you take the belt by beating its holder, provided your
  // whole shared record then favours you on BOTH matches and rounds. "rating_floor" —
  // the #1 by the conservative floor. Who DEFENDS is the belt-holder under every rule.
  crown_rule: "rating" | "lineal" | "rating_floor";
  crown_rules: string[];
  /** Benchmark iterations per leg of a round — divides the round's noise by sqrt(k). */
  iterations_per_round?: number;
  nas_iterations_with_pc?: number;
  // The ring's shape. `belt_every`: the belt's reference leg recurs every N legs (3, the
  // default = B C D B C D, a third more challenger legs per hour at up to two legs from the
  // belt; 2 = strict alternation B C B D…, every challenger leg flanked by belt legs). `seats`: how
  // many challengers fight at once, sharing the belt legs and the weather window.
  // `browser_only`: duel legs run the browser plugin alone (the crown is browser-derived).
  belt_every?: number;
  seats?: number;
  browser_only?: boolean;
  presets: DuelPreset[];
  decision: DuelDecisionCost;
}

/** GET /duel/weather-distance — how much the measured weather shifts between legs N apart. */
export interface DuelWeatherDistance {
  available: boolean;
  reason?: string;
  threshold: number;
  by_distance: {
    distance: number;
    pairs: number;
    median_shift: number | null;
    p75_shift: number | null;
    shifted_share: number | null;
  }[];
  sessions_analyzed: number;
  // Back-to-back stretches of legs the sessions were split into (a long gap — a zipper
  // yield, a stall — ends a stretch, so legs either side of it are never "adjacent").
  stretches?: number;
  legs_stamped?: number;
}

/** Where a match stands on the PC's back-to-back pairs, in words. */
export interface PcStanding {
  result: string;
  pairs: number;
  detail: string;
}

export interface DuelMatchup {
  // Set when the PC decided this match; the Overall fields are then the NAS's old reading.
  pc?: PcStanding;
  incumbent: string;
  challenger: string;
  // True when the side ahead took an undecided match (not statistically clear, still a win).
  narrow?: boolean;
  incumbent_label: string;
  challenger_label: string;
  // Call signs recorded at duel time (absent on bouts fought before naming existed).
  incumbent_name?: string | null;
  challenger_name?: string | null;
  // Why this challenger got the ring: "pooled crown", "contender", "untested", possibly
  // with ", re-raced (…)". Absent on bouts fought before matchmaking recorded it.
  challenger_why?: string | null;
  // The one lever this match was seated to measure (the ring's "levers" mode); null on an
  // ordinary match.
  lever?: DuelLever | null;
  // Per-round margins (challenger − reference) and the same margins split by crown leg —
  // where the margin lived. Absent on records written before the ring kept them.
  deltas?: number[] | null;
  median_crown_delta?: Record<string, number> | null;
  pairs: number;
  wins_incumbent: number;
  wins_challenger: number;
  median_delta: number | null;
  llr_incumbent: number;
  llr_challenger: number;
  /**
   * "aborted" means no result — the ladder could not measure this match. It is NOT a draw
   * (a verdict), and matches written before the distinction carry `verdict: "draw"` with an
   * aborted reason; read it through `matchOutcome`, never off this field directly.
   */
  verdict: "incumbent" | "challenger" | "draw" | "aborted";
  reason: string;
  /** How many rounds were discarded for having no Overall, and the causes. */
  unusable_rounds?: number;
  unusable_why?: Record<string, number> | null;
  // Per usable round, the weather-severity shift between its two legs (aligned with the
  // round margins; null = unstampable), plus the count over the threshold. Flag only —
  // a verdict decided across shifted rounds still stands. Absent on old records.
  weather_shifts?: (number | null)[];
  weather_shifted_rounds?: number;
  weather_max_shift?: number | null;
  weather_shift_threshold?: number;
  // The ring's design this match was fought under (absent on pair-engine records). Each
  // margin's challenger leg sat `leg_distances[i]` legs from the belt leg it was compared
  // against — 1 under strict alternation.
  design?: "ring";
  belt_every?: number;
  browser_only?: boolean;
  leg_distances?: number[];
  max_leg_distance?: number | null;
}

/** GET /duel/health — is the ladder measuring anything? */
export interface DuelHealth {
  matches: number;
  decided: number;
  drawn: number;
  aborted: number;
  aborted_share: number | null;
  unusable_rounds: number;
  diagnosed_matches: number;
  reasons: { reason: string; legs: number }[];
  // What ended each aborted match, biggest cause first: unusable rounds, a window that
  // closed with the match undecided (pre-carry-over sessions), or a carried match that
  // could not resume.
  abort_reasons?: { reason: string; matches: number }[];
  sessions_analyzed: number;
  // The banner is a condition, not an event — it stays true for weeks — so it carries the
  // means to be cleared. `signature` identifies the *situation* (which causes, with the
  // profile-specific parts folded away), never the counts, which move every session on a
  // continuously running ladder. `why` is set when a cleared alert comes back, because
  // "this is new" and "this got worse" are different answers.
  alert?: AlertState | null;
}

// ── Acknowledging a diagnostic banner (GET /alerts, POST|DELETE /alerts/{key}/ack) ───

export interface AlertState {
  key: string;
  acknowledged: boolean;
  signature: string;
  acked_at: string | null;
  why: string | null;
  // Whatever the alert needs in order to judge later that things got materially worse —
  // passed straight back when acknowledging, never interpreted by the client.
  state?: Record<string, unknown> | null;
}

export interface AlertAck {
  key: string;
  signature: string;
  state: Record<string, unknown>;
  acked_at: string | null;
  acked_by: string | null;
}

// ── The head-to-head league table (GET /duel/standings) ──────────────────────────────
// A ranking earned in the ring: decided matchups only, nothing pooled or averaged over
// history. Each row is one profile's record across every duel session in the ledger.

// When a profile was measured and whether the machine was slow while it was
// (GET /settings/profiles/{fp}/conditions). Hours are UTC; the page shifts them to local.
export interface ProfileConditions {
  fingerprint: string;
  runs: number;
  runs_with_reading: number;
  hours_utc: number[];
  median_ratio: number | null;
  field_median_ratio: number | null;
  slow_cutoff: number | null;
  slow_share: number | null;
  flag: boolean;
  sentence: string | null;
}

export interface DuelStanding {
  // Null for a provisional record (under 20 rounds or under 2 opponents): it is listed,
  // keeps its rating, and gets no rank number until it is established.
  rank: number | null;
  unranked?: boolean;
  fingerprint: string;
  label: string;
  // Call sign, resolved by fingerprint — so rows recorded before naming read correctly.
  name?: string;
  matchups: number;
  wins: number;
  losses: number;
  draws: number;
  // Match points: win 3 / draw 1. Kept as a readable ledger column — it is NOT the sort
  // any more, because it records how many you beat but not who.
  points: number;
  // Bradley-Terry strength fitted to every pair on the ledger, on the Elo scale (1500 =
  // middle of the field). This is what the standings rank on: beating a strong profile
  // moves it a lot, beating a weak one barely at all, and profiles that never met are
  // still comparable through shared opponents.
  rating: number | null;
  rating_se: number | null;
  // rating − 1 SE: what the record has DEMONSTRATED rather than what it suggests. This is
  // the default order — a five-pair record can fit a high rating, but its error bar is
  // wide, so it has to be measured before it can lead a table of forty-pair records.
  rating_floor: number | null;
  rating_pairs: number | null;
  // Too few pairs for the fit to say much — mostly the prior talking.
  rating_provisional: boolean;
  // The leader's rating does not clearly stand above this one: the gap is inside the
  // ring's own noise (`tie_sigma` x the pooled SE of the two ratings). A flag on a strict
  // order, never a shared rank — sharing one would say two profiles are equal when one of
  // them beat the other, and statistical ties are non-transitive so the table cannot
  // honestly be cut into bands. Same treatment the pooled crown gives `co_leaders`.
  tied_with_leader?: boolean;
  // Extra head-to-head pairs before that gap would clear the bar, if the ratings hold.
  // The actionable half of the flag: "race them N more rounds" beats "these are tied".
  // null when it is not the leader, not tied, or not reachable in a sane number of rounds.
  pairs_to_separate?: number | null;
  // Pairs the fit expected this profile to win against the opponents it actually faced.
  expected_pair_wins: number | null;
  // Share of *decided* matchups won (draws excluded); null with no decisive matchup.
  win_rate: number | null;
  pair_wins: number;
  pair_losses: number;
  pair_win_rate: number | null;
  // Median Overall-point margin signed from THIS profile's point of view (+ = better).
  median_margin: number | null;
  opponents: number;
  beaten: string[];
  lost_to: string[];
  // Sessions this profile ended as the ladder's final incumbent.
  championships: number;
  is_champion: boolean;
  last_dueled_at: string | null;
  last_duel_id: number | null;
  // The POOLED (all-history measured) Overall for this profile, so the ring record and
  // the raw record can be read against each other. Null when it has no comparable runs.
  overall?: number | null;
  pooled_iterations?: number;
}

export interface DuelHeadToHeadCell {
  wins: number;
  losses: number;
  draws: number;
  pairs: number;
  median_margin: number | null;
}

// The champion is the winner the ring NAMES. Under the default "rating" rule that is row
// 1 of the table (the fitted head-to-head rating), and the lineal belt — who DEFENDS — is
// reported beside it as `DuelStandings.belt`; the two may be different profiles, and the
// page says so. Under the lineal rule the champion IS the belt and can sit below row 1.
// Derived by replaying the ledger, not read from a stored per-session value.
export interface DuelBelt {
  fingerprint: string;
  name?: string | null;
  label?: string | null;
  rank?: number | null;
  is_champion?: boolean;
  defences?: number | null;
  drawn_defences?: number | null;
  survived_losses?: number | null;
  undecided_defences?: number | null;
  title_changes?: number | null;
  title_bouts?: number | null;
  took_it_from?: string | null;
}

export interface DuelChampionStanding {
  fingerprint: string;
  label: string | null;
  name?: string | null;
  // The most recent completed session it fought in (null if it has only fought in the
  // session currently running).
  duel_id: number | null;
  finished_at: string | null;
  // How many consecutive completed sessions have ended with this profile on top.
  consecutive_sessions: number;
  // Has it actually beaten (or lost to) anyone, or is its whole record draws?
  decisive: boolean;
  // Its rating still rests on too few pairs / too few opponents to be established.
  provisional?: boolean;
  // Where it sits on the OTHER verdict — the standings' proven-rating order.
  rank?: number | null;
  // Which rule named it: "rating" (the standings' #1), "lineal" (beat the holder) or
  // "rating_floor" (the #1 by conservative floor).
  rule?: string | null;
  // The rule's sentence for why this profile is champion.
  why?: string | null;
  // Whether the champion also holds the lineal title (always true under "lineal").
  holds_belt?: boolean;
  // Title bouts since it took the belt, counted by what actually happened. They were one
  // number, and on a ladder where most matches cannot reach a verdict that number said
  // something false: "57 defences" of which ~51 were draws is not a champion fighting off
  // 57 challengers, it is a champion nobody could be shown to have beaten.
  defences?: number | null;          // the holder won the bout
  drawn_defences?: number | null;    // a draw: the challenger did not take it, nor lose
  survived_losses?: number | null;   // the holder LOST but kept it on the shared record
  undecided_defences?: number | null; // drawn + survived: retained without winning
  title_changes?: number | null;
  title_bouts?: number | null;
  // The profile it took the title from.
  took_it_from?: string | null;
}

/** What margin the ring can currently call, measured from its own stored per-round
 *  margins. `min_margin` null means the ledger cannot yet say — never "nothing to see". */
export interface RingResolvingPower {
  sigma: number | null;
  max_pairs: number;
  min_margin: number | null;
  noise: { sigma: number; matchups: number; rounds: number; method: string } | null;
  verdict: string;
}

/** One queued bout, priced against that resolution. `verdict` is "yes" (worth racing),
 *  "below_resolution" (real, but this ladder cannot reach it), "cannot_differ" (structural
 *  — the two profiles cannot produce a different measurement) or "unknown" (nothing
 *  measured says how far apart they are, which is a reason to race them). */
export interface DecidabilityEntry {
  fingerprint: string;
  name?: string | null;
  label?: string | null;
  verdict: string;
  why: string;
  margin?: number | null;
  rounds_needed?: number | null;
  source?: string | null;
}

export interface DecidabilityReport {
  power: RingResolvingPower;
  iterations_per_round: number;
  // The same for a leg a PC is free to measure, when the PC decides the crown.
  nas_iterations_with_pc?: number;
  detect_sigma: number;
  card: {
    incumbent?: { fingerprint: string; name?: string | null; label?: string | null; why?: string } | null;
    entries?: DecidabilityEntry[];
    worth_racing?: string[];
    unknown?: string[];
    below?: string[];
    refused?: string[];
    verdict: string;
  } | null;
}

export interface DuelStandings {
  champion: DuelChampionStanding | null;
  // The lineal title-holder — who DEFENDS — reported beside the champion whatever the
  // rule, so the claims strip can say whether the two agree.
  belt?: DuelBelt | null;
  crown_rule?: string;
  standings: DuelStanding[];
  // head_to_head[a][b] = a's record against b.
  head_to_head: Record<string, Record<string, DuelHeadToHeadCell>>;
  sessions_analyzed: number;
  matchups_analyzed: number;
  decisive_matchups: number;
  generated_from: number;
  // What the default order means, and the pair count below which a rating is provisional.
  ranked_by?: string;
  // How many standard errors the default order subtracts from the fitted rating.
  rank_sigma?: number;
  // Fingerprints the leader does not clearly stand above. Information about the order,
  // never a change to it.
  co_leaders?: string[];
  // Standard errors of the difference a lead must clear to be called real.
  tie_sigma?: number;
  provisional_pairs?: number;
  rating_pairs_total?: number;
}

/** One bout on a profile's own tape, signed from that profile's side. */
export interface DuelProfileBout {
  duel_id: number;
  finished_at: string | null;
  session_status: string;
  // Which corner it fought from. The verdict doesn't depend on it (the lead alternates
  // within a bout), but "defended" and "challenged" are different stories about a record.
  role: "defended" | "challenged";
  opponent: string;
  opponent_label: string;
  opponent_name?: string | null;
  label: string;
  result: "win" | "loss" | "draw";
  // The side ahead took an undecided match: a win (or loss) that was not statistically clear.
  narrow?: boolean;
  pairs: number;
  pair_wins: number;
  pair_losses: number;
  // Median Overall-point margin from THIS profile's point of view (+ = it was better).
  margin: number | null;
  reason?: string | null;
  method?: string | null;
  p_value?: number | null;
  challenger_why?: string | null;
  lead_alternated?: boolean | null;
}

/** This profile's record against one opponent. */
export interface DuelProfileOpponent {
  fingerprint: string;
  name?: string | null;
  wins: number;
  losses: number;
  draws: number;
  pairs: number;
  median_margin: number | null;
  label?: string | null;
  /** The opponent's pooled Overall, and this profile's Overall minus theirs. */
  overall?: number | null;
  overall_delta?: number | null;
  duel_rank?: number | null;
  /** Did the ring decide anything here, or is the record all draws? */
  decisive: boolean;
}

/**
 * One profile's record in the ring (GET /duel/profile/{fingerprint}).
 *
 * The head-to-head verdict beside the pooled one the profile page already shows — what this
 * profile has BEATEN, not what it averaged. `record` is null for a profile that has never
 * fought, which is the ordinary case, not an error.
 */
export interface DuelProfileLedger {
  fingerprint: string;
  name?: string | null;
  label?: string | null;
  in_ring: boolean;
  record: DuelStanding | null;
  rank_of: number;
  champion: DuelChampion | null;
  is_champion: boolean;
  opponents: DuelProfileOpponent[];
  /** How this profile's ring record stands against the pooled Overall ranking. */
  versus_overall?: {
    beat_higher_overall: number;
    lost_to_lower_overall: number;
    decided_opponents: number;
    undecided_opponents: number;
    overall: number | null;
  };
  bouts: DuelProfileBout[];
  sessions_analyzed: number;
  matchups_analyzed: number;
  ranked_by?: string;
  rank_sigma?: number;
  provisional_pairs?: number;
}

/**
 * The bout in progress, as structured state rather than prose.
 *
 * A scoreline inside a sentence ("pair 4 (2-1)") can't say WHOSE wins those are, by how
 * much, or how near the bout is to a verdict — which is all anyone watching a duel wants.
 * Margins are challenger − incumbent in Overall points, so a positive number always means
 * the challenger is ahead. Null while a session is between bouts or finished.
 */
export interface DuelLive {
  // Set on a seat in a lever session: the one setting this match measures.
  lever?: DuelLever | null;
  // Median per-round margin split by crown leg so far (challenger − reference).
  crown_margins?: Record<string, number>;
  bout: number;
  pairs: number;
  incumbent: { fingerprint: string | null; name: string | null; label: string | null; wins: number };
  challenger: {
    fingerprint: string | null;
    name: string | null;
    label: string | null;
    wins: number;
    why: string;
  };
  leader: "incumbent" | "challenger" | "level";
  median_margin: number | null;
  last_margin: number | null;
  margins: number[];
  min_pairs: number;
  max_pairs: number;
  min_margin: number;
  p_value: number | null;
  alpha: number;
  streak: { length: number; side: "incumbent" | "challenger" | null; needed: number };
  // The shared-weather audit for this bout so far: each round's two legs are stamped with
  // their measured weather severity, and a round whose legs differ by ≥ threshold was
  // fought across a weather shift — its margin is less trustworthy. Flag only; the
  // verdict math never reads it. Absent on sessions recorded before the stamp existed.
  weather?: {
    shifted_rounds: number;
    last_shift: number | null;
    max_shift: number | null;
    threshold: number;
  } | null;
  // How this board stands against the belt and whether it is settled, computed by the
  // backend (`ring_reading.read_board`). Absent from an older backend; the page then reads
  // the board itself (`utils/ringReading.ts`).
  reading?: {
    standing: "ahead" | "behind" | "level" | "unmeasured";
    verdict: "called" | "too_early" | "unproven" | "inside_floor" | "nothing";
  } | null;
  // ── The ring (absent on sessions recorded by the pair engine) ──
  // Every seated match's own scoreboard (this same shape, without these ring fields), in
  // seat order; `measuring` marks the one whose leg is running. The top level mirrors the
  // seat being measured so one-match readers keep working.
  seats?: DuelLive[];
  measuring?: boolean;
  // Every session this match has been seated in; more than one = resumed from a previous
  // session with its rounds carried over.
  sessions?: number[];
  leg_distances?: number[];
  // The most recent legs in run order — the strip that shows the cadence.
  legs?: DuelLeg[];
  reference?: { fingerprint: string | null; name: string | null; label: string | null };
  // `pc_decides`: only the PC's pairs end these matches, so each seat's `pc` is the score.
  design?: { belt_every: number; seats: number; browser_only: boolean; pc_decides?: boolean };
  // On a seat: where the match stands on the PC's back-to-back pairs. Null before the first.
  pc?: PcStanding | null;
  stage?: string;
  // The leg in flight: which profile is on the firewall right now (the belt or a seat),
  // whether it is still being applied or already measuring, and — from the status route —
  // that run's live progress in the jobs feed's own shape. Null between legs.
  leg?: DuelLegInFlight | null;
}

/** The profile the ring is measuring at this moment, and how far its run has got. */
export interface DuelLegInFlight {
  fingerprint: string;
  name?: string | null;
  label?: string | null;
  role: "belt" | "challenger";
  // Seat index for a challenger leg; null for the belt.
  seat: number | null;
  run_id: number | null;
  // "applying": the profile is being written to the firewall and the link is settling;
  // "measuring": a benchmark run is in flight (its progress is in `run`).
  phase: "applying" | "measuring";
  // The run's progress as the jobs feed reports a chunk (current/total/eta/unit cost) while
  // it runs; a compact `{status: "finished" | "failed", current, total}` once it has landed;
  // null when no run exists yet.
  run?:
    | (Partial<Omit<Job, "status" | "current" | "total">> & {
        id: string;
        status: "running" | "finished" | "failed";
        current: number | null;
        total: number | null;
      })
    | null;
}

/** One leg of the ring, as the live strip shows it. */
export interface DuelLeg {
  index: number;
  fingerprint: string;
  name?: string | null;
  label?: string | null;
  role: "belt" | "challenger";
  position: number;
  overall: number | null;
  severity: number | null;
  run_id?: number | null;
  // Measured on the PC alone, so it has no Overall.
  pc_only?: boolean;
}

export interface DuelOpenMatch {
  challenger: string | null;
  incumbent: string | null;
  challenger_label?: string | null;
  challenger_name?: string | null;
  rounds: number;
  sessions: number[];
}

/** One Explore bet a duel session queued under its exploration share. */
export interface DuelExploreBet {
  // "bet" = Explore's untried candidate; "mature" = a top-up of a thin existing profile whose
  // posterior ceiling reaches the crown. The share alternates the two.
  kind?: "bet" | "mature";
  ceiling?: number | null;
  iterations_before?: number | null;
  test_id: number | null;
  // The profile the bet's runs were filed under: the firewall's reached fingerprint once the
  // test has verified, the predicted one until then (kept beside it as `predicted_fingerprint`).
  fingerprint: string | null;
  predicted_fingerprint?: string | null;
  label: string;
  summary?: string | null;
  predicted?: number | null;
  confidence_score?: number | null;
  clears_bar?: boolean | null;
  iterations: number;
  status?: string | null;
}

/** A session's exploration share: its budget, what the bets actually cost, and the bets. */
export interface DuelExplore {
  share: number;
  iterations: number;
  mature?: boolean;
  explored?: number;
  matured?: number;
  budget_s: number;
  spent_s: number;
  bets: DuelExploreBet[];
  note?: string | null;
}

export interface DuelSession extends QueuePlacement {
  id: number;
  status: "pending" | "running" | "complete" | "failed" | "cancelled" | null;
  stage: string | null;
  live?: DuelLive | null;
  explore?: DuelExplore | null;
  trigger: string;
  // The session's kind, fixed at start: "levers" for a lever session (the champion against
  // single-setting variants of itself), null/absent for the ladder's configured matchmaking.
  mode?: "ring" | "leaders" | "heirs" | "levers" | null;
  // The lever campaign this session ran under (lever sessions only).
  campaign_id?: number | null;
  duration_s: number;
  matchups: DuelMatchup[];
  iterations_run: number;
  run_ids: number[];
  // Matches still open on this session, carried to the next one with their rounds intact
  // instead of being recorded as undecided and restarted from zero.
  open_matches?: DuelOpenMatch[];
  champion_fingerprint: string | null;
  champion_label: string | null;
  // `matchups` is capped by the API to the most recent few; this is the true count.
  matchups_total?: number;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  lock_owner: string | null;
}


// ── The exploration landscape: the shaper's parameter space, its holes, and what to
//    measure next. Read-only — nothing here applies or runs anything.

export interface ExploreAxis {
  // "<pipe>::<field>" — the Download and Upload legs are separate levers throughout.
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  sweepable: boolean;
  values: number[];
  min: number;
  max: number;
  distinct: number;
  measured: number;
}

export interface ExploreCurvePoint {
  value: number;
  overall: number;
  best: number;
  profiles: number;
  // Measurement behind the point in whole-profile units (two settled profiles read 2.0, four
  // five-iteration ones ~0.6); `settled` = at least one settled profile-equivalent, which is
  // what a point needs to be named the lever's best value or offered as a transplant.
  // `trusted` is the members' pessimistic end (p25), the pick when nothing is settled.
  evidence?: number;
  trusted?: number;
  settled?: boolean;
}

export interface ExploreCurve {
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  sweepable: boolean;
  curve: ExploreCurvePoint[];
  spearman: number | null;
  best_value: number;
  best_overall: number;
  // The best value tested is the highest or lowest tried — the optimum isn't bracketed.
  best_at_edge: boolean;
  // False when no point on the curve has a settled profile-equivalent behind it, so the best
  // was picked on each point's pessimistic end rather than its median.
  best_settled?: boolean;
  shape: string;
  // Set when the best value is at the tested edge but nothing past it can be proposed: the
  // lever is at its declared maximum, at the last option the firewall offers, or is a select
  // whose option list the provider could not supply.
  edge_blocked?: string | null;
  // Curve points whose OTHER levers are systematically skewed — the point is measuring two
  // levers at once, which is how a marginal curve names a value best that isn't.
  imbalance?: {
    value: number;
    profiles: number;
    other: string;
    other_label: string;
    shift: number;
    detail: string;
  }[];
  confounded?: boolean;
}

// A controlled comparison found inside the observational record: profiles that differ in
// exactly ONE lever, so the difference in their Overall is that lever's effect with no
// confounding at all. This is the strongest evidence the measured field can give.
export interface ExploreMatchedPairs {
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  total_pairs: number;
  transitions: {
    from: number;
    to: number;
    pairs: number;
    median_delta: number;
    worst: number;
    best: number;
    // Every matched pair agreed on the sign — far stronger than a median over a mix.
    consistent: boolean;
  }[];
}

// The duel ring's book, keyed like the axes: every single-lever transition the ring has
// fought, pooled over its paired, interleaved, same-weather rounds. Controlled by design,
// where a matched pair is controlled by coincidence — the strongest evidence for a move.
export interface ExploreRingTransitions {
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  total_rounds: number;
  transitions: {
    from: number;
    to: number;
    // Median Overall margin of moving UP (higher value minus lower), in points.
    margin_up: number;
    rounds: number;
    paired_rounds: number;
    matches: number;
    sign_p: number | null;
    paired_p: number | null;
    margin_se: number | null;
    direction: string | null;
    // A direction at the ring's alpha over at least its minimum rounds.
    significant: boolean;
    // Enough rounds inside the no-effect floor: the ring says this move does nothing.
    null: boolean;
    // Under the minimum rounds — informs a prediction without steering it.
    thin: boolean;
  }[];
}

// The ring's word on a candidate's moves: per moved lever, the paired rounds, the margin
// signed for THIS move, and its state; the candidate's state is its least-measured leg.
export interface ExploreRingNote {
  legs: { key: string; rounds: number; margin: number; margin_se: number | null; state: string }[];
  rounds: number;
  margin: number;
  state: "measured" | "unsettled" | "thin" | "null";
}

// A lever's curve restricted to profiles that are otherwise like the reference — "what
// happens if I change THIS profile", rather than "how do profiles with this value score".
export interface ExploreConditionedCurve {
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  reference_value: number | null;
  curve: { value: number; overall: number; profiles: number; exact: boolean }[];
}

// A local maximum under one-lever moves: no measured sibling beats it. Several separated
// basins mean the levers are coupled and a one-lever-at-a-time search gets stuck.
export interface ExploreBasin {
  fingerprint: string;
  name: string | null;
  label: string;
  overall: number;
  iterations: number;
  siblings: number;
  levers_from_better: number | null;
  coords: Record<string, number>;
}

export interface ExploreInteraction {
  a: string;
  b: string;
  a_label: string;
  b_label: string;
  a_split: number;
  b_split: number;
  cells: { a_high: boolean; b_high: boolean; overall: number; profiles: number }[];
  contrast: number;
  // Spread between the four corners — the contrast is judged against it, so a pair isn't
  // called "interacting" on rounding noise.
  corner_spread: number;
  interacts: boolean;
  summary: string;
}

export interface ExploreGap {
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  // "gap" = a hole between two tested values (bracketed, one run settles it).
  // "edge" = the best value is the end of the range (not bracketed — look further out).
  kind: "gap" | "edge" | string;
  from: number;
  to: number;
  suggest: number;
  width_fraction: number | null;
  detail: string;
  // The profile that would fill the hole: the best measured one with this single lever
  // moved to `suggest`, priced exactly like a headline candidate so the row can post it.
  // Absent only when no measured profile carries this lever.
  candidate?: ExploreCandidate;
  // Set when the hole is real but the value to fill it cannot be checked to exist (a select
  // whose option list the provider did not supply) — reported, with no button.
  blocked?: string;
}

export interface ExploreCandidate {
  changes: {
    key: string;
    pipe: string;
    field: string;
    field_label: string;
    unit: string | null;
    from: number;
    to: number;
    why: string;
  }[];
  parent: { fingerprint: string; name: string | null; label: string; overall: number };
  coords: Record<string, number>;
  predicted: number;
  uncertainty: number;
  // What the parent's Overall was worth as a starting point after the winner's-curse
  // shrink (best-of-many-noisy-medians is biased high; the anchor slides toward the
  // settled field's median by what the parent's own error bar can't rule out). A
  // prediction below the parent's headline number is this correction, not a typo.
  anchor?: number;
  anchor_se?: number;
  // predicted - best_overall > the field's noise floor: this candidate proposes a
  // difference the field can actually express. Absent when no floor is computable.
  beats_noise?: boolean;
  // predicted + exploration_weight * uncertainty — "how good could this be?", which is the
  // question worth spending a night on, not "how good do we expect it to be?".
  upside: number;
  beats_best_by: number;
  nearest_measured: number;
  // How the prediction was arrived at, per changed lever: the ring beats a controlled
  // matched pair, which beats the marginal curve, and a number from the latter must never
  // read like a measurement.
  evidence: string[];
  // The ring's own word on these moves, when it has made any of them (null otherwise).
  ring?: ExploreRingNote | null;
  // Moves two levers at once — the prediction adds their effects, which the basin
  // structure shows they may not do. Its uncertainty is widened to say so.
  multi_lever: boolean;
  summary: string;
  // Per-pipe writable overrides, ready to POST to /settings/test-settings.
  settings: Record<string, unknown>[];
  // Only on a gap's variant: every candidate parent has already been to this value, so the
  // hole is closed. Flagged rather than dropped — "already measured" is a real answer.
  already_measured?: boolean;
}

export interface ExplorePoint {
  fingerprint: string;
  name: string | null;
  label: string;
  overall: number;
  iterations: number;
  confident: boolean;
  coords: Record<string, number>;
}

// ── The recommendation ledger ─────────────────────────────────────────────────────────
// Explore's output is a prediction, and a prediction nobody scores is a horoscope. The
// claim is written down before the test runs; the verdict is derived from the measured
// field on every read, so a re-grade or fresh runs move it.

export interface ExploreTestRequest {
  settings: unknown;
  label?: string;
  // Omitted → top up to the confidence minimum. A number → run exactly that many.
  iterations?: number;
  // The profile the candidate branches from: the levers are applied to ITS stored settings,
  // not to whatever the firewall is currently on, so the test measures what was proposed.
  parent_fingerprint?: string;
  parent_overall?: number;
  // The shrunk starting point the prediction was built on, so the ledger can grade the
  // claimed margin over the parent rather than an absolute number.
  anchor?: number;
  changes?: unknown;
  evidence?: string[];
  multi_lever?: boolean;
  predicted?: number;
  uncertainty?: number;
  upside?: number;
  best_overall?: number | null;
  summary?: string;
}

// Where a just-submitted job landed. EVERY start endpoint returns this block — manual run,
// sweep, race, refresh, duel, baseline, current test, profile test — so "did anything
// happen?" has one answer whichever button was pressed.
export interface QueuePlacement {
  // Something has to finish first — the pipeline is held, or jobs are already waiting.
  queued?: boolean;
  // Set when the job is held as a queue ticket (rather than self-queued as its own row).
  ticket_id?: number | null;
  // 1 = next up. Null when it starts immediately.
  queue_position?: number | null;
  // How many things are ahead of it (the holder plus anything queued).
  queue_ahead?: number;
  // What is in the way, in words ("a duel session"), not a lock label.
  blocked_by?: string | null;
}

// One job waiting to run, from either queueing layer.
export interface QueuedJob {
  ticket_id: number | null;
  kind: string;
  // Present for self-queued work (a profile test's or a run's own row id).
  id?: number;
  label: string;
  queue_position: number | null;
  submitted_at: string | null;
  state: string;
}

// What holds the pipeline and everything waiting behind it — the "can I start?" read.
export interface QueueStatus {
  busy: boolean;
  blocked_by: string | null;
  owner: string | null;
  held_for_s: number | null;
  queue_depth: number;
  pending: QueuedJob[];
  // Queued jobs whose validation only failed when their turn came.
  recent_failures: { ticket_id: number; kind: string; label: string; error: string | null }[];
}

export interface ExploreTestResult extends QueuePlacement {
  id: number;
  fingerprint: string;
  iterations: number;
  label: string | null;
  existing_iterations?: number;
  recommendation_id: number | null;
  // Set when the measurement is not a faithful reproduction of the proposal.
  note: string | null;
}

// One profile test in the queue (or the one currently running).
export interface QueuedProfileTest {
  id: number;
  status: string;
  fingerprint: string;
  label: string | null;
  iterations: number;
  stage: string | null;
  queued: boolean;
  queue_position?: number;
  created_at: string | null;
  started_at: string | null;
}

// The read behind "Busy now — queue this?": what holds the pipeline and who is waiting.
export interface ProfileTestQueue {
  busy: boolean;
  owner: string | null;
  owner_label: string | null;
  held_for_s: number | null;
  waiting: number;
  running: QueuedProfileTest | null;
  pending: QueuedProfileTest[];
  queue_depth: number;
}

// "pending" = nothing measured yet; "incomparable" = proposed under another methodology, so
// the prediction and the measurement aren't on the same scale; otherwise the claim is graded
// against its own stated band.
export type ExploreVerdict =
  | "pending"
  | "incomparable"
  | "unscored"
  | "on_target"
  | "better"
  | "worse"
  // The firewall never held the full proposal (a field it can't write, or a value its
  // selects don't offer, was dropped before benchmarking) — the benchmark measured the
  // closest reachable profile, not the claim, so grading it would charge a plumbing
  // failure to the model's evidence class. Excluded from calibration.
  | "unreachable";

export interface ExploreRecommendation {
  id: number;
  created_at: string | null;
  fingerprint: string;
  name: string | null;
  label: string | null;
  summary: string | null;
  parent: {
    fingerprint: string | null;
    name: string | null;
    overall: number | null;
    overall_now: number | null;
  };
  changes: ExploreCandidate["changes"];
  evidence: string[];
  // Weakest-link: a candidate priced part from a matched pair and part from a confounded
  // curve is scored as confounded.
  evidence_kind: string;
  evidence_label: string;
  multi_lever: boolean;
  predicted: number | null;
  uncertainty: number | null;
  upside: number | null;
  best_overall: number | null;
  methodology_version: string | null;
  iterations_requested: number;
  profile_test_id: number | null;
  note: string | null;
  actual: number | null;
  iterations: number;
  verdict: ExploreVerdict;
  band: number;
  error: number | null;
  provisional: boolean;
  stale_methodology: boolean;
  beat_best: boolean | null;
  beat_parent: boolean | null;
  // One sentence joining the miss to the kind of evidence it was priced from.
  why: string;
  // How many times this same proposal was tested. The rows are collapsed to one per
  // proposal: two attempts resolve to the same profile and the same measurement, so
  // counting them separately would say the model had been checked twice when it was
  // checked once.
  attempts: number;
  attempt_ids: number[];
  first_proposed_at: string | null;
  other_predictions?: number[];
}

export interface ExploreCalibration {
  recorded: number;
  graded: number;
  pending: number;
  incomparable: number;
  // Claims whose test never measured the proposal (see the "unreachable" verdict) —
  // reported so they're visible, never counted in the calibration.
  unreachable?: number;
  on_target: number;
  better: number;
  worse: number;
  mean_error: number | null;
  mean_abs_error: number | null;
  hit_rate: number | null;
  beat_best: number | null;
  beat_best_claimed: number | null;
  by_evidence: {
    kind: string;
    label: string;
    graded: number;
    on_target: number;
    mean_error: number | null;
    mean_abs_error: number | null;
  }[];
}

export interface ExploreLedger {
  recommendations: ExploreRecommendation[];
  // Raw claim count before collapsing duplicates — nothing is hidden, just not double-counted.
  attempts_recorded?: number;
  summary: ExploreCalibration;
  methodology_version: string;
  min_iterations: number;
  quick_iterations: number;
}

// ── Leaders per crown leg ───────────────────────────────────────────────────
// For each crown metric (whatever the methodology corners over right now): who leads it,
// where the best profile stands on it, and the lever moves that would take the best
// profile toward what the leaders do — each already measured (named) or runnable.

export interface ExploreLegLeader {
  fingerprint: string;
  name: string | null;
  label: string | null;
  value: number;
  overall: number;
  iterations: number;
  confident: boolean;
  is_reference: boolean;
}

export interface ExploreLegMove {
  key: string;
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  from: number;
  to: number;
  direction: "up" | "down";
  // Share of the compared leaders sitting on this side of the best profile's value.
  agreement: number;
  leaders_on_side: number;
  leaders_compared: number;
  why: string;
  // The best profile with this lever moved already exists in the field — with its Overall
  // and the gap to the reference, so "that direction was tried" is a real answer.
  existing?: {
    fingerprint: string;
    name: string | null;
    label: string;
    overall: number;
    iterations: number;
    confident: boolean;
    delta: number;
  };
  // Benchmarked before via the ledger but the firewall settled elsewhere.
  already_measured?: boolean;
  // Untested: the priced, runnable proposal.
  candidate?: ExploreCandidate;
}

export interface ExploreCrownLeg {
  key: string;
  label: string;
  unit: string;
  higher_is_better: boolean;
  leaders: ExploreLegLeader[];
  reference: {
    value: number | null;
    rank: number | null;
    of: number;
    percentile: number | null;
    leads: boolean;
  };
  confident_only: boolean;
  moves: ExploreLegMove[];
  // Every runnable move applied at once — the leaders' whole signature — when untested.
  combined: ExploreCandidate | null;
}

export interface ExploreCrownLegs {
  reference: { fingerprint: string; name: string | null; label: string; overall: number };
  legs: ExploreCrownLeg[];
  // The leg on which the reference stands lowest in the field.
  weakest: string;
  leaders_per_leg: number;
  agreement: number;
}

export interface ExploreLandscape {
  axes: ExploreAxis[];
  crown_legs?: ExploreCrownLegs | null;
  points: ExplorePoint[];
  curves: ExploreCurve[];
  interactions: ExploreInteraction[];
  gaps: ExploreGap[];
  candidates: ExploreCandidate[];
  matched_pairs: ExploreMatchedPairs[];
  // The ring's transitions on the levers the axes carry — shown beside the matched pairs.
  ring_transitions?: ExploreRingTransitions[];
  conditioned_curves: ExploreConditionedCurve[];
  basins: ExploreBasin[];
  reference: { fingerprint: string; name: string | null; label: string; overall: number } | null;
  condition_max_other_changes?: number;
  best_overall: number | null;
  profiles_modelled: number;
  confident_only: boolean;
  exploration_weight?: number;
  // The Overall gap two settled profiles need before they're distinguishable at all
  // (2σ × pooled SE of two medians — the same machinery as the crown-tie check). Null
  // when the field carries no spread information.
  noise_floor?: number | null;
  // False when candidates exist but none of them predicts an edge over the best measured
  // profile bigger than the noise floor — the honest state of a packed field, where the
  // right next measurement is the coverage gaps, not a refinement.
  candidates_clear_noise?: boolean | null;
  // The same candidates re-ranked as *bets*: scored at the pessimistic end of a band
  // widened by what that evidence class has actually missed by. Exploring is drawn to
  // what we don't know; betting is the opposite question over the same list.
  bets?: ExploreBet[];
  calibration?: Record<string, ExploreCalibration>;
  confidence_sigma?: number;
  reason: string | null;
}

// What one evidence class has actually been worth on this link — the ledger's track record.
export interface ExploreCalibration {
  kind: string;
  label: string | null;
  graded: number;
  mean_abs_error: number | null;
  hit_rate: number | null;
  // False below the minimum graded claims: reported, but not allowed to steer the ranking.
  trusted: boolean;
}

// A candidate scored as something to back rather than something to look at.
export interface ExploreBet extends ExploreCandidate {
  // predicted − sigma × band. What this is worth if the model is wrong by its usual amount.
  confidence_score: number;
  // The band actually used: the wider of the model's stated one and the class's measured miss.
  confidence_band: number;
  confidence: "high" | "medium" | "low";
  evidence_kind: string;
  // Whether that floor still beats the best measured profile — the strong claim.
  clears_bar: boolean | null;
  // Which band was used, so a track-record-backed number never reads like a self-assessed one.
  calibration_basis: string;
  calibration_graded: number;
}

// One press queueing the top N bets.
export interface ExploreBatchResult {
  queued: (ExploreTestResult & {
    summary?: string | null;
    predicted?: number | null;
    uncertainty?: number | null;
    confidence_score?: number | null;
    confidence?: string | null;
    clears_bar?: boolean | null;
  })[];
  skipped: { label: string; reason: string }[];
  requested: number;
  iterations: number | null;
  rank: string;
  best_overall: number | null;
  calibration: Record<string, ExploreCalibration>;
}

// ── Portable (away) test ────────────────────────────────────────────────────
// A plain-browser instrument (synthetic CDN waterfall + stream + round trips) that any
// device can run; compared ONLY "vs home" on the same device + recipe. Never on the
// methodology's Overall scale.

export interface PortableRecipeResource {
  id: string;
  url: string;
  bytes: number;
  after: string | null;
  mode: string; // "cors" | "no-cors"
}

export interface PortableMetricMeta {
  key: string;
  label: string;
  unit: string;
  lower_is_better: boolean;
  scored: boolean;
  // Dominated by connection setup (DNS/TCP/TLS on each origin's first fetch): comparable
  // across two runs only when both opened their connections the same way.
  setup_bound?: boolean;
}

// How warm a run's connections were, and over what transport (per side of a comparison).
export interface PortableWarmth {
  tao_resources?: number;
  reused?: number;
  reused_share: number | null;
  protocols?: Record<string, number>;
  protocol: string | null;
  family?: string;
  engine?: string;
  runs_with_warmth?: number;
}

export interface PortableWarmthCompare {
  away: PortableWarmth;
  home: PortableWarmth;
  comparable: boolean;
  note: string | null;
}

export interface PortableRecipe {
  resources: PortableRecipeResource[];
  stream: { url: string; bytes?: number; max_seconds?: number };
  rtt: { url: string; samples?: number };
  iterations: number;
  min_home_runs: number;
  instrument_version: string;
  derivation_version: string;
  metrics: PortableMetricMeta[];
  rubric: Record<string, { weight: number; best: number; worst: number }>;
}

export interface PortableRawEntry {
  startTime: number;
  fetchStart: number;
  domainLookupStart: number;
  domainLookupEnd: number;
  connectStart: number;
  secureConnectionStart: number;
  connectEnd: number;
  requestStart: number;
  responseStart: number;
  responseEnd: number;
  transferSize: number;
  encodedBodySize: number;
  nextHopProtocol: string;
}

export interface PortableRawResource {
  id: string;
  url: string;
  bytes: number;
  ok: boolean;
  error: string | null;
  t_start: number;
  t_end: number | null;
  entry: PortableRawEntry | null;
}

export interface PortableRawIteration {
  waterfall: { resources: PortableRawResource[] };
  stream: {
    url: string;
    ok: boolean;
    partial: boolean;
    start: number;
    end: number | null;
    bytes: number;
    chunks: { t: number; bytes: number }[];
    error?: string | null;
  };
  rtt: { url: string; samples_ms: number[] };
}

export interface PortableRaw {
  iterations: PortableRawIteration[];
}

export interface PortableRunCreate {
  device_id: string;
  device_label?: string | null;
  venue?: string | null;
  // null = detect: the device's public egress (`egress_ip`) vs the home WAN address.
  is_home: boolean | null;
  egress_ip?: string | null; // the device's public IPv4 egress, when known
  egress_ip_v6?: string | null; // ...and its IPv6 egress; either family may decide
  instrument_version: string;
  tz_offset_minutes?: number | null;
  client?: Record<string, unknown> | null;
  raw: PortableRaw;
  notes?: string | null;
}

export interface PortableCompareMetric {
  away: number;
  home_median: number;
  home_p25: number | null;
  home_p75: number | null;
  delta: number;
  pct: number | null;
  n: number;
  lower_is_better: boolean;
  verdict: "better" | "worse" | "within" | "incomparable";
  setup_bound?: boolean;
  comparable?: boolean;
}

// One "vs home" block against one pool of home samples.
export interface PortableReference {
  available: boolean;
  reason: string | null;
  provenance: {
    // "device" = the same device's own home runs; "server" = PathBrain's wired readings.
    reference?: "device" | "server";
    reference_label?: string;
    note?: string;
    device_id: string;
    instrument_version: string;
    min_home_runs: number;
    home_runs_on_device: number;
    profile?: { fingerprint: string; summary: string | null } | null;
    profile_note?: string;
    warmth?: PortableWarmthCompare;
    time_rung?: string;
    time_rung_label?: string;
    common_resources?: string[];
    dropped_resources?: string[];
    home_runs_used?: number;
    home_runs_dropped?: number;
  };
  metrics?: Record<string, PortableCompareMetric>;
  per_origin?: Record<string, Record<string, PortableCompareMetric>>;
  score?: {
    away: number;
    home_median: number;
    home_p25: number | null;
    home_p75: number | null;
    delta: number;
    n: number;
  } | null;
}

// The top-level fields mirror the `headline` reference (device when available, else server).
export interface PortableCompare extends PortableReference {
  headline: "device" | "server" | null;
  references: { device: PortableReference; server: PortableReference | null };
}

// GET /portable/standings — what each device measured at home under each firewall profile,
// ranked, and whether that ranking agrees with the pooled crown (the mission's own check).
export interface PortableStandingProfile {
  fingerprint: string;
  name: string | null;
  summary: string | null;
  runs: number;
  confident: boolean;
  score: number | null;
  score_p25: number | null;
  score_p75: number | null;
  metrics: Record<string, number>;
  pooled_overall: number | null;
  pooled_iterations: number;
  is_crown: boolean;
  last_seen: string | null;
  rank: number | null;
}

export interface PortableStandingDevice {
  device_id: string;
  device_label: string | null;
  is_server: boolean;
  runs: number;
  profiles: PortableStandingProfile[];
  confident_profiles: number;
  best: { fingerprint: string; name: string | null; score: number | null; runs: number } | null;
  agreement: {
    rho: number | null;
    profiles_compared: number;
    agree: boolean;
    crown_rank_on_device: number | null;
    crown_runs_on_device: number;
    crown_score_on_device: number | null;
    verdict: string;
  };
}

export interface PortableStandings {
  instrument_version: string;
  min_home_runs: number;
  crown: { fingerprint: string; name: string | null; label: string | null } | null;
  devices: PortableStandingDevice[];
  note: string;
}

// Who owns the network a run was taken on, looked up server-side from the egress address.
export interface PortableNetwork {
  isp: string | null;
  org: string | null;
  asn: number | null;
  city: string | null;
  region: string | null;
  country: string | null;
  source?: string | null;
  looked_up_at?: string | null;
}

export interface PortableRun {
  id: number;
  created_at: string | null;
  device_id: string;
  device_label: string | null;
  venue: string | null;
  is_home: boolean;
  home_detection: "ip4" | "ip6" | "manual" | "server" | null;
  egress_ip: string | null;
  home_ip: string | null;
  instrument_version: string;
  client: Record<string, unknown>;
  tz_offset_minutes: number | null;
  settings_fingerprint: string | null;
  settings_summary: string | null;
  network: PortableNetwork | null;
  metrics: Record<string, number>;
  per_origin: Record<string, Record<string, number>>;
  coverage: {
    resources_ok: string[];
    resources_failed: Record<string, string>;
    origins: string[];
    iterations: number;
  };
  score: number | null;
  subscores: Record<string, number>;
  notes: string | null;
  source_run_id?: number | null;
  iterations: number;
  compare?: PortableCompare;
}

// ── The location map: every place measured, as one dot each beside home ──
export interface PortableLocationMetric {
  key: string;
  label: string;
  unit: string;
  lower_is_better: boolean;
  scored: boolean;
  // First/largest/waterfall complete + byte earliness: comparable across two pools only
  // when their connection warmth matches (see `setup_comparable` on a location).
  setup_bound: boolean;
}

export interface PortableLocation {
  key: string;
  label: string;
  // `home`: phones/laptops at home on the home profile; `home_server`: PathBrain's own wired
  // Chromium on it (a different device class, so a separate dot); `away`: one venue.
  kind: "home" | "home_server" | "away";
  runs: number;
  confident: boolean;
  score: number | null;
  score_p25: number | null;
  score_p75: number | null;
  // The crown stand-in score: the methodology's own weights over the portable subscores of
  // each crown leg's stand-in (see `PortableLocationMap.crown`). Null unless every leg has
  // a scored stand-in.
  crown_score: number | null;
  metrics: Record<string, number>;
  devices: { device_id: string; label: string | null; runs: number }[];
  // The ISP seen most often at this place ("Comcast Cable · Denver, Colorado"), and every one seen.
  isp: string | null;
  isps: { name: string; runs: number }[];
  networks: number;
  first_seen: string | null;
  last_seen: string | null;
  warmth: { reused_share: number | null; runs_with_warmth: number; protocol: string | null; engine: string | null };
  // Whether this pool's setup-bound metrics may be read against the phone-class home dot;
  // null when either side predates the warmth stamp.
  setup_comparable: boolean | null;
  setup_note: string | null;
}

// The methodology's crown translated onto this instrument: one leg per crown metric and the
// portable reading that stands in for it (a browser tab can't read a real page's FCP/LCP).
export interface PortableCrownLeg {
  crown_metric: string;
  crown_label: string;
  portable_metric: string | null;
  portable_label: string | null;
  weight: number;
  scored: boolean;
}

export interface PortableLocationMap {
  instrument_version: string;
  crown: { methodology: string | null; method: string | null; legs: PortableCrownLeg[]; complete: boolean };
  home_profile: { fingerprint: string | null; name: string | null; summary: string | null; source: "live" | "crown" | "any" };
  min_home_runs: number;
  min_location_runs: number;
  metrics: PortableLocationMetric[];
  locations: PortableLocation[];
  excluded: { older_version: number; home_other_profiles: number };
  note: string;
}

export interface PortableDevice {
  device_id: string;
  label: string | null;
  runs: number;
  home_runs: number;
  away_runs: number;
  last_seen: string | null;
}

// What "home" looks like from the internet, for detecting home vs away.
export interface PortableHome {
  home_ip: string | null; // home WAN IPv4
  home_ip_v6: string | null; // home WAN IPv6 (a host address in the home prefix)
  source: "config" | "lookup" | null;
  checked_at: number | null;
  errors: Record<string, string>;
  lookup_url: string | null;
  lookup_url_v6: string | null;
  v6_prefix: number;
  request_ip: string | null;
  request_ip_public: boolean;
  // Present when the device's egress addresses were passed: the server's own verdict, from
  // the same rule the upload applies.
  detected: boolean | null;
  detected_by: "ip4" | "ip6" | null;
  reason: string | null;
  // What this network was called last time anyone tested from it, matched on the egress
  // address (IPv4 exactly, IPv6 by prefix). A suggestion the page pre-fills, never a
  // decision — the user can type over it.
  venue: PortableVenueRecall | null;
  // Who owns the network the passed egress address is on — "away, on Comcast in Denver".
  network: PortableNetwork | null;
}

export interface PortableVenueRecall {
  venue: string;
  matched_on: "ip4" | "ip6";
  last_seen: string | null;
  // How many runs here carry this same label — "you have tested here 4 times" reads very
  // differently from a single stray spelling.
  runs: number;
  from_this_device: boolean;
}

// One scheduled source: when it next fires, or why it has no time (disarmed, or a cadence
// rather than a clock). Disarmed entries are listed and marked — "the duel is off" and "the
// duel is six hours away" are different answers.
export interface ScheduledJob {
  kind: string;
  label: string;
  enabled: boolean;
  at: string | null;
  detail: string | null;
}

export interface ScheduleStatus {
  next: ScheduledJob | null;
  upcoming: ScheduledJob[];
}

// The browser's post-load idle wait, audited off stored raw (read-only).
export interface IdleAuditSite {
  url: string;
  loads: number;
  with_lcp: number;
  lcp_after_load: number;
  lcp_after_load_share: number | null;
  max_lag_ms: number;
  p95_lag_ms: number;
  median_idle_wait_ms: number | null;
  mean_idle_wait_ms: number | null;
}

export interface IdleAudit {
  runs: number;
  loads: number;
  sites: IdleAuditSite[];
  worst_lcp_after_load_ms: number;
  mean_idle_wait_ms: number | null;
  current_networkidle_timeout_s: number | null;
  recommended_networkidle_timeout_s: number | null;
  estimated_saving_ms_per_load: number | null;
  verdict: string | null;
}

export type DriftVerdict =
  | "instrument"
  | "pooled_instruments"
  | "unexplained_step"
  | "unattributed"
  | "network"
  | "overhead"
  | "idle"
  | "mix"
  | "published"
  | "browser_failed"
  | "stable"
  | "insufficient";

export interface DriftTrend {
  n: number;
  rho: number | null;
  z: number;
  early: number;
  late: number;
  delta: number;
  shift_pct: number | null;
  direction: "up" | "down" | "flat";
  drifts: boolean;
}

export interface DriftFinding {
  key: string;
  severity: "bad" | "warn" | "info" | "ok";
  text: string;
  // The cohort a step landed on (boundary findings), and seconds a wall-clock finding adds
  // to a browser iteration (idle / overhead / mix), so the headline can rank by magnitude.
  at?: string;
  impact_ms?: number;
}

// The largest day-over-day change in one quantity, with what else changed at that boundary.
export interface DriftStep {
  key: string;
  at: string;
  from_cohort: string;
  before: number;
  after: number;
  shift_pct: number | null;
  direction: "up" | "down";
  version_from: string | null;
  version_to: string | null;
  version_changed: boolean;
  client_from: string | null;
  client_to: string | null;
  client_changed: boolean;
}

export interface DriftCohort {
  key: string;
  runs: number;
  iterations: number;
  kinds: Record<string, number>;
  methodology_versions: Record<string, number>;
  version: string | null;
  clients: Record<string, number>;
  client: string | null;
  methodology_only_share: number | null;
  browser_failed_share: number | null;
  medians: Record<string, number | null>;
}

export interface DriftProcesses {
  available: boolean;
  drivers?: number;
  chrome?: number;
  node?: number;
  zombies?: number;
  stray_chrome?: number;
  self_rss_mb?: number;
  children_rss_mb?: number;
}

// GET /methodologies/instrument-drift — three clocks per run plus the ledger's client-role
// metrics, trended over a window, so "the run got bigger" is told apart from "the
// measurement got slower" and the answer says whether a graded number moved.
export interface InstrumentDrift {
  window: { days: number; bucket: "day" | "hour"; runs: number; from: string | null; to: string | null; min_samples: number };
  // Which runs the trends were computed over: the version in force when it has enough runs.
  scope: { methodology: string | null; runs: number; within_version: boolean };
  verdict: DriftVerdict;
  grading_at_risk: boolean;
  headline: string;
  findings: DriftFinding[];
  trends: Record<string, DriftTrend | null>;
  steps: DriftStep[];
  quantities: Record<string, { label: string; unit: string; family: string }>;
  cohorts: DriftCohort[];
  // Per methodology version in the window: does it declare a browser client?
  version_clients: Record<string, boolean>;
  processes: DriftProcesses | null;
  leaked_processes: number;
  stale_derivations: number | null;
  derivation_version: string;
}

// GET /methodologies/warm-agreement — do the first-visit and repeat-visit instruments rank
// the profiles alike? Each profile's cold and warm Overall on the methodology's own yardstick.
export interface WarmAgreementRow {
  fingerprint: string;
  name: string | null;
  runs: number;
  is_crown: boolean;
  cold: { overall: number; medians: Record<string, number>; subscores: Record<string, number> };
  warm: { overall: number; medians: Record<string, number>; subscores: Record<string, number> };
  warm_minus_cold: number;
  cold_rank: number;
  warm_rank: number;
}

export interface WarmAgreement {
  verdict: "insufficient" | "agree" | "same_top" | "disagree";
  text: string;
  rho: number | null;
  profiles: number;
  thin_profiles: number;
  min_runs: number;
  agree_top: boolean;
  top_cold: { fingerprint: string; name: string | null } | null;
  top_warm: { fingerprint: string; name: string | null } | null;
  crown: { fingerprint: string | null; cold_rank?: number; warm_rank?: number } | null;
  rows: WarmAgreementRow[];
  crown_metrics: string[];
  methodology: string;
  runs_with_warm_reading: number;
}

// ── Crown agreement: two versions, one field (GET /methodologies/crown-agreement) ──
export interface CrownAgreementRow {
  fingerprint: string;
  name: string | null;
  runs: number;
  is_crown: boolean;
  medians: Record<string, number>;
  a: { overall: number; subscores: Record<string, number> };
  b: { overall: number; subscores: Record<string, number> };
  // On different scales when the crowns differ: read the direction, not the size.
  b_minus_a: number;
  a_rank: number;
  b_rank: number;
}

export interface CrownAgreementRead {
  a_read: "all" | "epochs";
  b_read: "all" | "epochs";
  rubric_alike: boolean;
  verdict: "insufficient" | "agree" | "same_top" | "disagree";
  text: string;
  rho: number | null;
  profiles: number;
}

export interface CrownAgreementRing {
  version: string;
  fingerprint: string | null;
  name: string | null;
  source: string;
  detail: string;
  current_crown: string | null;
  verdict: "insufficient" | "agree" | "disagree";
  text: string;
}

export interface CrownAgreement {
  verdict: "insufficient" | "agree" | "same_top" | "disagree";
  text: string;
  // Set when the two versions read the pooled record differently (v17 vs v19).
  read?: CrownAgreementRead | null;
  // Set when either version's crown is decided by the ring (v21): who it would crown today.
  ring?: CrownAgreementRing | null;
  rho: number | null;
  profiles: number;
  thin_profiles: number;
  min_runs: number;
  agree_top: boolean;
  a: string;
  b: string;
  a_crown_metrics: string[];
  b_crown_metrics: string[];
  top_a: { fingerprint: string; name: string | null } | null;
  top_b: { fingerprint: string; name: string | null } | null;
  crown: { fingerprint: string | null; a_rank?: number; b_rank?: number } | null;
  movers: { fingerprint: string; name: string | null; a_rank: number; b_rank: number }[];
  rows: CrownAgreementRow[];
  methodology: string;
  runs_compared: number;
  // Every code-shipped version, oldest first — what the pickers offer.
  versions: string[];
}

// ── Where a win lives (GET /settings/profiles/{fp}/why) ────────────────────────
export interface WhySide {
  fingerprint: string;
  name: string;
  label: string | null;
  overall: number | null;
  iterations: number;
  runs: number;
}

export interface WhyLeg {
  metric: string;
  label: string;
  unit: string;
  weight: number;
  share_of_weight: number;
  required: boolean;
  a: { subscore: number | null; n: number; raw: number | null; raw_se: number | null };
  b: { subscore: number | null; n: number; raw: number | null; raw_se: number | null };
  delta_subscore: number | null;
  delta_raw: number | null;
  raw_clear: boolean | null;
  // Overall points, signed from this profile's side (positive = this profile ahead).
  points: number | null;
  se: number | null;
  clear: boolean | null;
  missing: boolean;
}

export interface WhyPhase {
  metric: string;
  label: string;
  a: { median: number | null; se: number | null; n: number };
  b: { median: number | null; se: number | null; n: number };
  delta: number | null;
  se: number | null;
  clear: boolean | null;
}

export interface WhySiteLeg {
  metric: string;
  label: string;
  a: number | null;
  b: number | null;
  delta: number | null;
  se: number | null;
  clear: boolean | null;
  points: number | null;
}

export interface WhySitePhase {
  metric: string;
  label: string;
  a: number | null;
  b: number | null;
  delta: number | null;
  se: number | null;
  clear: boolean | null;
}

export interface WhySite {
  url: string;
  host: string;
  runs_a: number;
  runs_b: number;
  points: number | null;
  legs: WhySiteLeg[];
  phases: WhySitePhase[];
  top_phase: WhySitePhase | null;
}

export interface WhyBurstMetric {
  key: string;
  label: string;
  unit: string;
  higher_is_better: boolean;
  a: number | null;
  b: number | null;
  delta: number | null;
  se: number | null;
  clear: boolean | null;
  n_a: number;
  n_b: number;
}

export interface WhyBurstDevice {
  device_id: string;
  label: string;
  is_server: boolean;
  runs_a: number;
  runs_b: number;
  metrics: WhyBurstMetric[];
}

export interface WhyBurst {
  instrument_version: string;
  min_runs: number;
  devices: WhyBurstDevice[];
  note: string;
}

export interface ProfileWhy {
  fingerprint: string;
  methodology: string;
  method: string;
  exact: boolean;
  sigma: number;
  reference: { why: "sqm_off" | "crown" | "chosen" | "best_other" };
  a: WhySide;
  b: WhySide;
  gap: { points: number | null; se: number | null; clear: boolean | null };
  legs: WhyLeg[];
  phases: WhyPhase[];
  sites: WhySite[];
  site_run_limit: number;
  site_runs: { a: number; b: number };
  // The round-robin mechanism per device, from the portable recipe's burst-fairness metrics.
  burst: WhyBurst;
  verdict: string;
  notes: string[];
}

// ── Levers: what moving one setting does (GET /explore/levers) ─────────────────
export interface DuelLever {
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  from: number | string | boolean | null;
  to: number | string | boolean | null;
}

export interface LeverEvidence {
  matches: number;
  rounds: number;
  wins_higher: number;
  wins_lower: number;
  // Median Overall-point margin of moving the lever UP (higher value minus lower).
  median_margin_up: number | null;
  sign_p: number | null;
  paired_p: number | null;
  paired_rounds: number;
  crown_margin_up: Record<string, number>;
  direction: "higher" | "lower" | "none" | "thin";
  seated_as_lever: number;
}

export interface LeverTransition extends LeverEvidence {
  from: number;
  to: number;
  from_shown: string | number;
  to_shown: string | number;
}

export interface LeverRow extends LeverEvidence {
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  prediction: "null" | "interior" | "conditional" | "unknown";
  mechanism: string;
  unsaturated: string;
  agreement: "as_predicted" | "surprise" | "consistent" | "flat_here" | "measured" | "untested";
  agreement_why: string;
  transitions: LeverTransition[];
}

export interface LeverLedger {
  levers: LeverRow[];
  sessions_analyzed: number;
  matches_used: number;
  matches_skipped: number;
  matches_aborted: number;
  min_rounds: number;
  alpha: number;
  note: string;
}

// ── Lever campaigns (GET/POST /levers/campaigns) ───────────────────────────────
export interface LeverBase {
  fingerprint: string;
  label: string;
  name: string | null;
  overall: number | null;
  iterations: number;
}

export interface LeverCampaign {
  id: number;
  status: "open" | "closed";
  base_fingerprint: string;
  base_label: string | null;
  base_name: string | null;
  created_at: string | null;
  updated_at: string | null;
  sessions: number[];
  carried_open: number;
  notes: string | null;
}

export interface CampaignTransition {
  to: number | null;
  to_shown: string | number;
  from_shown: string | number;
  matches: number;
  rounds: number;
  wins_variant: number;
  wins_base: number;
  // Variant minus base, Overall points.
  margin: number | null;
  sign_p: number | null;
  paired_p: number | null;
  crown_margin: Record<string, number>;
  state: "better" | "worse" | "null" | "open";
}

export interface CampaignLever {
  pipe: string;
  field: string;
  field_label: string;
  unit: string | null;
  from_shown: string | number;
  state: "improves" | "no_gain" | "open";
  rounds: number;
  matches: number;
  best: { to_shown: string | number; margin: number | null } | null;
  direction: "higher" | "lower" | "none" | "thin";
  prediction: string;
  agreement: string;
  agreement_why: string;
  transitions: CampaignTransition[];
}

export interface LeverCampaignStatus {
  campaign: LeverCampaign;
  levers: CampaignLever[];
  untested: { pipe: string; field: string; field_label: string; prediction: string }[];
  rounds: number;
  matches: number;
  improves: number;
  no_gain: number;
  open: number;
  sessions_run: number;
  carried_open: number;
  min_rounds: number;
  null_rounds: number;
  null_margin: number;
  alpha: number;
  note: string;
}


// ── The firewall guard (firewall_guard.py): every write ledgered, paced, budgeted, refusable ──
export interface FirewallWriteRow {
  id: number;
  at: string | null;
  op: "apply" | "apply_many" | "set_pipe_enabled" | string;
  owner: string | null;
  pipe_uuid: string | null;
  field: string | null;
  value: string | null;
  changes: Record<string, unknown>[] | null;
  reconfigures: number;
  outcome: "ok" | "verified" | "failed" | "refused";
  error: string | null;
  latency_ms: number | null;
  /** What this write cost the household, from the link watch: the worst continuous ping gap
   *  in the window around it. **null means nothing was watching**, which is not zero. */
  gap_ms: number | null;
  /** The firewall's own address going quiet — the box was busy. */
  box_gap_ms: number | null;
  /** Traffic through the firewall stopping while the box answered — a queue rebuild. */
  through_gap_ms: number | null;
  watch: {
    window: { start: number; end: number };
    targets: Record<string, LinkWatchWindow>;
    verdict: string;
  } | null;
  git_sha: string | null;
}

// ── Link watch (GET|POST /firewall/watch) ────────────────────────────────────
//
// The continuous ping beside every write. The reading that matters is the SPLIT: of the
// gaps seen, how many had a write in flight. A count of gaps alone says the link is
// unstable; only the split says whether PathBrain is why.

export interface LinkWatchWindow {
  sent: number;
  lost: number;
  loss_pct: number | null;
  worst_gap_ms: number | null;
  rtt_median_ms: number | null;
  rtt_max_ms: number | null;
  gaps?: { started_at: number; duration_ms: number; open: boolean }[];
}

export interface LinkWatchTarget {
  address: string;
  error: string | null;
  sent_total: number;
  lost_total: number;
  last_minute: LinkWatchWindow;
}

export interface LinkWatchStatus {
  running: boolean;
  error: string | null;
  hz: number | null;
  retain_s: number;
  min_gap_ms: number;
  window: { pre_s: number; post_s: number };
  started_at: number | null;
  targets: Record<string, LinkWatchTarget>;
}

export interface LinkGapRow {
  id: number;
  at: string | null;
  target: "firewall" | "through" | string;
  duration_ms: number;
  /** The write in flight at the time, or null — the control. */
  write_id: number | null;
  op: string | null;
  owner: string | null;
}

export interface LinkWatchResponse {
  status: LinkWatchStatus;
  summary: {
    hours: number;
    gaps: number;
    during_a_write: number;
    unattributed: number;
    worst_ms: number;
    worst_during_a_write_ms: number;
  };
  gaps: LinkGapRow[];
}

/** The write path as a reading. Every field here describes what PathBrain has written;
 *  none of them is a limit. It used to carry `hands_off`, the build last armed, the
 *  reachability the outage cooldown was measured from, and a `config` block of rate
 *  settings — a valve built on the theory that the write *rate* was the hazard, which the
 *  ledger below it disproved (one field, not the rate). Nothing is armed any more. */
export interface FirewallGuardStatus {
  build_sha: string | null;
  reconfigures_last_hour: number;
  reconfigures_last_24h: number;
  refused_last_hour: number;
  last_reconfigure_at: string | null;
  writes: FirewallWriteRow[];
}


// ── Write and ping (GET|POST /firewall/write-probe) ──────────────────────────
//
// What one firewall write cost the network. `worst_gap_ms` is the headline rather than a
// loss rate: twenty scattered drops and two seconds of nothing are the same percentage and
// only the second is an outage.

export interface WriteProbeTarget {
  sent: number;
  lost: number;
  loss_pct: number | null;
  worst_gap_ms: number | null;
  gap_started_at: number | null;
  rtt_median_ms: number | null;
  rtt_max_ms: number | null;
}

export interface WriteProbeStep {
  step: string;
  label: string;
  // Present on a sweep's steps only: which field this step moved, which way round (the
  // step or the revert) and its position in the sweep — position being what the verdict
  // checks before it dares name a field as the expensive one.
  param?: string;
  phase?: "set" | "revert";
  index?: number;
  from?: unknown;
  to?: unknown;
  how?: string;
  started_at: number;
  acted_at: number;
  ended_at: number;
  action_ms: number;
  failed: string | null;
  // "firewall" = the box's own address; "through" = a target beyond it. The pair is the
  // diagnosis: box silent means wedged, through-only means forwarding broke.
  targets: Record<string, WriteProbeTarget>;
}

export interface WriteProbe {
  id: number;
  status: "running" | "complete" | "failed" | "cancelled";
  // "single" — one write split into its field-write and reload halves; "sweep" — every
  // sweepable field stepped and reverted in turn. Rows predating the sweep carry "single".
  mode: "single" | "sweep";
  stage: string | null;
  changes: { pipe_uuid?: string | null; param: string; value: unknown }[];
  firewall_target: string | null;
  through_target: string | null;
  steps: WriteProbeStep[];
  verdict: string | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  samples?: Record<string, { t: number; rtt_ms: number | null }[]>;
}

/** One field's proposed minimal step, computed server-side from the live pipe. */
export interface WriteProbeProposal {
  param: string;
  label: string;
  from: unknown;
  to: unknown;
  how: string;
  /** False for a field this module never proposes stepping (the flow table). */
  steppable: boolean;
}

/** The pipes and each writable field's smallest real step. Read-only; writes nothing.
 *
 *  This replaced `WriteSweepPlan`, which also priced an automated pass that stepped every
 *  field of a live firewall in turn. That pass is gone — its question ("which field's write
 *  is expensive?") was answered, and re-asking it meant writing to everything. */
export interface WriteProbeFields {
  pipe_uuid: string | null;
  proposals: Record<string, WriteProbeProposal>;
  pipes: { uuid: string; label: string }[];
}


// ── Can this profile exist? (GET /methodologies/reachability, /settings/profiles/{fp}/settings)
//
// A profile differing from the live firewall in a field PathBrain never writes (`flows`,
// `scheduler`, `queues`, `upload_bandwidth`) can't be applied — so the duel, the challenger
// race and the heirs card skip it, silently. These two payloads are that silence made
// visible: the field-wide audit, and the per-profile answer.

export interface ReachabilityDiff {
  label: string;              // the pipe
  field: string;
  field_label: string;
  from: unknown;              // what the firewall is on
  to: unknown;                // what this profile wants
  reason?: string;
}

export interface ReachabilityProfile {
  fingerprint: string;
  name: string | null;
  label: string;
  overall: number | null;
  runs: number;
  /** Measurement *spent* — read from the runs, not the scored rollup, so a profile whose
   *  runs a publish quarantined still prices its own loss honestly. */
  iterations: number;
  is_live: boolean;
  /** `field` — a non-writable field differs. `pipe` — the planner can't address the pipe. */
  cause: "field" | "pipe";
  diffs: ReachabilityDiff[];
  reason: string | null;
  /** Head-to-head rounds already fought on it, which can no longer be extended. */
  ring_pairs: number | null;
}

/** One set of unreachable profiles and the firewall setup they were measured on.
 *
 *  Deliberately NOT "the change that would bring them back", which is what this was: the
 *  fields involved are unwritable because writing them took the link down, so a computed,
 *  ranked list of firewall changes is a recommendation the platform should not be making.
 *  Same grouping, stated about the past. */
export interface ReachabilityGroup {
  changes: ReachabilityDiff[];
  describe: string;
  profiles: number;
  iterations: number;
  best_overall: number | null;
  examples: Array<{ fingerprint: string; name: string | null; label: string; overall: number | null }>;
}

export interface ReachabilityAudit {
  live: {
    fingerprint: string;
    label: string;
    non_writable: Array<{ label: string; field: string; field_label: string; value: unknown }>;
  };
  checked: number;
  reachable: number;
  unreachable: number;
  iterations_unreachable: number;
  by_field: Array<{ field: string; field_label: string; profiles: number; iterations: number }>;
  /** Unreachable profiles grouped by the firewall setup they were measured on, biggest
   *  first — a description of the record, never a change to make. */
  measured_at: ReachabilityGroup[];
  profiles: ReachabilityProfile[];
  truncated: number;
  verdict: string;
}

export interface ProfileSettingsField {
  field: string;
  label: string;
  kind: string;
  unit: string | null;
  writable: boolean;
  value: unknown;
  live: unknown;
  /** Formatted by the registry's own formatter — a CoDel target is stored as the bare
   *  option key, so a component appending the unit itself renders "5msms". */
  display: string;
  live_display: string;
  differs: boolean;
}

export interface ProfileSettingsView {
  fingerprint: string;
  label: string;
  is_live: boolean;
  pipes: Array<{ label: string; on_firewall: boolean; fields: ProfileSettingsField[] }>;
  blocked: ReachabilityDiff[];
  dropped: ReachabilityDiff[];
  can_exist: boolean;
  verdict: string;
}


// ── The Overall page: one ranking from both kinds of evidence ───────────────────────
// `GET /overall`. Every profile's Overall fitted from its pooled median AND every
// head-to-head round it fought, with an error bar from both. The crown it names is what
// the "fused" crowning policy acts on.

export interface FusedCrown {
  vs_paper?: PaperCost | null;
  vs_fastest?: LegGaps | null;
  fingerprint: string;
  name: string | null;
  label: string | null;
  fused: number;
  fused_se: number;
  lead: number | null;
  clear: boolean | null;
  tied_count: number | null;
  computed_at?: string | null;
}

export interface OverallProfile {
  fingerprint: string;
  name: string | null;
  label: string | null;
  // The fused Overall and its standard error (both records, covariance included).
  fused: number;
  fused_se: number;
  // The pooled median and its SE (IQR/√n); null for a profile the field never scored.
  pooled: number | null;
  pooled_se: number | null;
  // Under the per-era read (v19): the whole-record median and the shift taken off it.
  pooled_all?: number | null;
  era_shift?: number | null;
  iterations: number;
  // Ring evidence: rounds fought and distinct opponents.
  rounds: number;
  opponents: number;
  // fused − pooled: how far the ring moved this profile. Null without a pooled median.
  ring_pull: number | null;
  // What the ring alone would say (τ → ∞); null for a profile the ring never fought.
  ring_only: number | null;
  confident: boolean;
  is_sqm_off: boolean;
  eligible: boolean;
  pooled_rank: number | null;
  fused_rank: number | null;
  // pooled_rank − fused_rank: positive = climbed once the ring was heard.
  moved: number | null;
  tied_with_leader?: boolean;
  gap_to_leader?: number;
  gap_se?: number;
  rounds_to_separate?: number | null;
}

export interface OverallCorner {
  fingerprint: string;
  name: string | null;
  label: string | null;
  kind: "pooled" | "ring" | "fused";
  fused: number;
  pooled: number | null;
  iterations: number;
  rounds: number;
  rating?: number | null;
  rating_se?: number | null;
  // Ring corner only: rounds behind the rating across every methodology (``rounds`` counts
  // this methodology's alone), and whether the firewall can be set to it (null = unknown).
  ledger_rounds?: number;
  raceable?: boolean | null;
  vs_paper?: PaperCost | null;
  vs_fastest?: LegGaps | null;
}

export interface OverallSlack {
  tau: number;
  pairs: number;
  // Measured from the ledger, or the stated default under the pair minimum. Never set by hand.
  basis: "measured" | "default";
  excess_var: number | null;
  expected_var: number | null;
  needed_pairs: number;
}

export interface OverallInputs {
  pooled_profiles: number;
  pooled_iterations: number;
  ring_rounds: number;
  ring_matches: number;
  ring_sessions: number;
  ring_profiles: number;
  excluded_other_methodology: number;
  unstamped_matches: number;
  weather_shifted_rounds: number;
  sigma_round: number;
  sigma_basis: "measured" | "fallback";
  noise: { sigma: number; matchups: number; rounds: number; method?: string } | null;
  slack: OverallSlack;
}

export interface OverallBacktest {
  sessions: number;
  matches: number;
  rounds: number;
  mae: { pooled: number; ring: number; fused: number };
  best: "pooled" | "ring" | "fused";
  // best = the fit predicts at least as well as either parent; close = within the check's
  // own noise of the better parent; worse = a clear loss, said so on the page.
  standing: "best" | "close" | "worse";
  sentence: string;
}

export interface OverallEras {
  applied: boolean;
  reason: string | null;
  boundaries?: string[];
  offsets?: Record<string, { offset: number; se: number; reference: boolean }>;
  profiles_shifted?: number;
  largest_shifts?: { fingerprint: string; shift: number }[];
}

export interface OverallOut {
  methodology: string;
  overall_method: string;
  // How the pooled record was read: one median over everything, or per instrument era (v19).
  pooled_read?: "all" | "epochs";
  published_read?: "all" | "epochs";
  preview?: boolean;
  // v20: the crown is kept within the speed budget; who was passed over for it.
  crown_within_budget?: boolean;
  published_crown_within_budget?: boolean;
  crown_budget?: CrownBudget | null;
  eras?: OverallEras | null;
  min_iterations: number;
  tie_sigma: number;
  best: OverallProfile | null;
  runner_up: OverallProfile | null;
  lead: number | null;
  noise_bar: number | null;
  clear: boolean | null;
  tied: OverallProfile[];
  tied_count: number;
  rounds_to_settle: number | null;
  vs_sqm_off: number | null;
  sqm_off_overall: number | null;
  speed_budget?: SpeedBudgetCheck | null;
  live: OverallProfile | null;
  on_firewall: boolean | null;
  confident_profiles: number;
  verdict: string;
  profiles: OverallProfile[];
  inputs: OverallInputs | Record<string, never>;
  corners: {
    pooled: OverallCorner | null;
    ring: OverallCorner | null;
    fused: OverallCorner | null;
    math?: MathCrown | null;
    math_note?: string | null;
    lcp_first?: LcpFirstCrown | null;
    lcp_first_note?: string | null;
    fcp_first?: FcpFirstCrown | null;
    fcp_first_note?: string | null;
    fastest?: FastestLegs | null;
    agree: boolean;
  } | Record<string, never>;
  movers: OverallProfile[];
  backtest: OverallBacktest | null;
  computed_at: string;
}

// The kernel's account of one run's window: pressure-stall shares (percent of wall time)
// for the host and the container, the host's CPU busy share, the CPU this container used,
// and who the busy CPU belonged to. Recorded only — nothing grades on it.
export interface HostPressure {
  wall_s: number;
  cpus: number;
  host_psi_pct?: Record<string, number> | null;
  container_psi_pct?: Record<string, number> | null;
  host_cpu_pct?: number | null;
  container_cpu_cores?: number | null;
  container_share_of_busy?: number | null;
  load1?: number | null;
  load5?: number | null;
  mem_available_mb?: number | null;
  swap_used_mb?: number | null;
  swap_growth_mb?: number | null;
  attribution?: "host" | "pathbrain" | "quiet" | null;
}

/** GET /lab/loads — every page load of one site under one profile, for one metric. */
export interface LabSiteSpread {
  site: string;
  fingerprint: string;
  name: string;
  loads: { run_id: number; at: string; value: number; outlier: boolean; forced: boolean }[];
  median: number | null;
  fastest: number | null;
  slowest: number | null;
  quarter: number | null;
  three_quarters: number | null;
  outliers: number;
  unmeasured: number;
  left_out: { reason: string; loads: number }[];
}

export interface LabLoads {
  days: number;
  metric: string;
  unit: "ms" | "score" | "count";
  metrics: string[];
  condition: string | null;
  rows: LabSiteSpread[];
  profiles: { fingerprint: string; name: string; loads: number; left_out: { reason: string; loads: number }[] }[];
}

/** A measure name from `Ranking.options`; the server decides which there are. */
export type RankMeasure = string;

export interface RankOption {
  measure: RankMeasure;
  label: string;
  unit: "ms" | "score" | "count";
  combines: boolean;
}

export interface RankRow {
  fingerprint: string;
  name: string;
  sqm_off: boolean;
  place: number;
  pairs: number; // light tests too
  duels: number; // those of them that were head-to-heads
  behind_pct: number;
  behind: { measure: RankMeasure; gap: number | null }[];
  against_best: "loses" | "wins" | "even" | null; // null: they never met, or this is the best
  against_best_pairs: number;
  beat: string[];
  lost_to: string[];
}

/** GET /lab/grade-rule — who would win if these measures picked the winner. */
export interface GradePreview {
  measures: RankMeasure[]; // empty: the standard rule
  label: string;
  in_use: boolean;
  winner: { fingerprint: string; name: string } | null;
  now: { fingerprint: string; name: string } | null;
  detail: string;
  days: number;
  auto_apply: boolean;
  refused: string | null; // null: it can be used
}

/** GET /lab/ranking — profiles ordered by any measure, from the stored back-to-back pairs. */
export interface Ranking {
  measures: RankMeasure[];
  label: string;
  decides_by: RankMeasure[]; // the rule that picks the winner. Empty: the standard rule
  decides_days: number; // how far back that rule counts pairs. 0: all of them
  options: RankOption[];
  days: number;
  condition: string | null;
  pairs: number;
  rows: RankRow[];
}

/** GET /lab/status — what the test desktop is doing right now. */
/** One measure of one matchup. Gaps are b minus a, so positive means a was better. */
export interface LabMetricMatch {
  metric: string;
  pairs: number;
  a_wins: number;
  b_wins: number;
  gap_pct: number | null;
  gap: number | null;
  call: "a" | "b" | "unclear";
}

export interface LabHeadToHead {
  a: string;
  b: string;
  grade: string[]; // the chosen grading rule. Empty: the standard one
  judged_on: string[];
  pairs: number;
  leader: "a" | "b" | null; // ahead by any margin. null: exactly level
  metrics: LabMetricMatch[];
}

/** Every two profiles that met back to back on a PC, over the days the crown is decided from. */
export interface LabMatchups {
  days: number;
  matchups: LabHeadToHead[];
  names: Record<string, string>;
}

export interface LabStatus {
  state: "no_token" | "off" | "never_seen" | "gone" | "in_use" | "off_hours" | "ready" | "measuring";
  enabled: boolean;
  check_in: {
    at: string;
    device: string | null;
    idle: string | null;
    version: string | null;
    clock_skew_s: number | null;
  } | null;
  last_round: { at: string; window_id: number; loads: number; expected: number; device: string | null } | null;
  clock_skewed: boolean;
  decides_crown: boolean;
  sites: string[];
  extension_version: string | null;
}

/** What "Start a test" would do for one length, as things stand now. */
export interface TestPlan {
  minutes: number;
  start: "session" | "quick" | "confirm" | "unavailable";
  device: string | null;
  loads: number | null; // null: not known yet
  seconds: number | null; // about how long it all takes; null: unknown
  what: string;
}

/** The latest Force test now since PathBrain started. */
export interface ForcedTest {
  device: string | null;
  minutes: number | null; // null: one full round
  round: number;
  state: "queued" | "starting" | "measuring" | "done" | "stopped" | "failed";
  message: string;
  asked_at: string;
  page: number;
  pages: number;
  /** Estimated from that PC's own past rounds. While queued: how long it takes once it starts. */
  seconds_left: number | null;
}

/** A PC's latest finished forced test; never compared with idle results. */
export interface ForcedResult {
  run_id: number;
  title: string;
  at: string;
  note: string;
  sites: { site: string; loads: number; timings: { label: string; ms: number }[] }[];
}

/** One page load from the PC. A null timing means the page never reported it. */
export interface LabArrival {
  id: number;
  at: string;
  device: string | null;
  run_id: number;
  site: string;
  fingerprint: string | null;
  profile: string | null;
  sqm_off: boolean;
  first_paint: number | null;
  largest_paint: number | null;
  smoothness: number | null;
  state: "counted" | "waiting" | "left_out";
  reason: string | null;
  live: boolean; // its round is still going
  forced: boolean; // from a forced test or quick check, so in no head-to-head
  any_time: boolean; // someone may have been using the PC
  under_load: boolean;
}

/** GET /lab/arrivals: the newest page loads from the PC, and what it is doing. */
export interface LabArrivals {
  status: LabStatus;
  testing: boolean;
  testing_profile: string | null;
  round_loads: number;
  loads_today: number;
  smoothness_metric: string | null;
  smoothness_unit: "ms" | "score" | "count";
  arrivals: LabArrival[];
}

/** One machine that can run tests: the server itself, or a PC with the extension. */
/** Where a PC stands among those that have reported their specs, and what that rests on. */
export interface PcRank {
  device: string | null;
  place: number;
  of: number;
  score: number;
  why: string[];
  looks: PcLink | null; // how it seems to be connected, a guess
}

export type PcLink = "wired" | "wifi";

/** Hours a PC may measure in, on the days they begin (0 is Monday). An end at or before the start
 *  is on the next day. */
export interface TestingWindow {
  days: number[];
  start: string; // "09:00"
  end: string;
  /** false: also while someone is using the PC. */
  needs_idle: boolean;
}

export interface TestingHours {
  windows: TestingWindow[];
  timezone: string;
}

export interface AlldayProfile {
  fingerprint: string;
  name: string;
}

/** GET /allday: testing the live settings against good profiles, a pair at a time. */
export interface AlldayView {
  enabled: boolean;
  state: "off" | "paused" | "testing" | "restoring" | "waiting";
  says: string;
  paused_until: string | null;
  automatic: boolean; // PathBrain picked the profiles
  profiles: AlldayProfile[];
  pairs_today: number;
}

/** GET /allday/detail: what it found so far and the profiles that can be chosen, best first. */
export interface AlldayDetail {
  live: AlldayProfile | null; // null: the firewall could not be read
  duels: { a: AlldayProfile; b: AlldayProfile; pairs: number; says: string; in_use: boolean; winner: "a" | "b" | null }[];
  results: { rival: AlldayProfile; pairs: number; says: string; in_use: boolean; winner: "live" | "rival" | null }[];
  choices: AlldayProfile[];
}

/** GET /night: a light test of every untried profile, then head-to-heads among the fastest. */
export interface NightView {
  state: "off" | "race" | "booked" | "waiting" | "testing" | "restoring" | "stopped";
  says: string;
  light_first: boolean; // false: the old race has the night
  starts_at: string | null; // null: no night is scheduled
  ends_at: string | null;
  tested: number;
  untried: number; // with tested 0 too: not looked up yet tonight
  playing: AlldayProfile[]; // the fastest so far: a hint, not a winner
}

/** GET /first-look/plan: what a press would test. */
export interface FirstLookPlan {
  choices: { profile: AlldayProfile; why: string; can: "any_time" | "untimed"; settings: string[] }[];
  already: number;
  never: number;
  turn_seconds: [number, number]; // with 1 load per site, and with 2
  night_from: string | null; // null: no race is scheduled
  night_to: string | null;
}

export interface FirstLookNeighbor {
  profile: AlldayProfile;
  first_paint_ms: number | null; // above 0: the row's profile was faster
  largest_paint_ms: number | null;
}

export interface FirstLookRow {
  profile: AlldayProfile;
  tests: number;
  loads: number;
  first_paint_ms: number | null;
  largest_paint_ms: number | null;
  ahead_pct: number | null; // null: no neighbor yet
  neighbors: FirstLookNeighbor[];
}

/** GET /first-look: one PC test each for the top profiles, each against the next, with no crown. */
export interface FirstLookView {
  state: "none" | "booked" | "waiting" | "testing" | "restoring" | "done" | "stopped";
  says: string;
  done: number;
  total: number;
  rows: FirstLookRow[]; // furthest ahead of its neighbors first
  skipped: string[];
  seconds_left: number | null;
}

/** What one device did on the NAS trial's nights. */
export interface TrialSide {
  device: "nas" | "pc";
  loads: number;
  usable: number;
  left_out: { reason: string; loads: number }[];
  same_pairs: number;
  first_paint_ms: number | null; // null: no pair of one profile against itself yet
  largest_paint_ms: number | null;
}

export type TrialCall = "same" | "opposite" | "unclear";

/** How the PC's winner did on one measure, over one device's pairs. */
export interface TrialGap {
  ms: number | null; // above 0: it was faster. null: not measured
  wins: number;
}

/** Two profiles that were far apart on the PC, run again on both. */
export interface TrialMatch {
  winner: AlldayProfile;
  loser: AlldayProfile;
  pairs: number;
  enough: boolean;
  nas_says: TrialCall;
  pc_says: TrialCall;
  nas_first_paint: TrialGap;
  nas_largest_paint: TrialGap;
  pc_first_paint: TrialGap;
  pc_largest_paint: TrialGap;
}

/** GET /nas-trial: the NAS's Edge beside the PC, on the same profiles. */
export interface NasTrialView {
  state: "none" | "booked" | "testing" | "waiting" | "done";
  says: string;
  night_from: string | null; // null: it can't be booked, and `cannot` says why
  night_to: string | null;
  cannot: string | null;
  unfinished: number;
  sides: TrialSide[];
  matches: TrialMatch[];
  same_target: number;
}

export interface TestDevice {
  kind: "server" | "pc";
  name: string | null;
  state: "measuring" | "ready" | "in_use" | "off_hours" | "gone" | "idle" | "waiting";
  joins_next_test: boolean;
  seconds_left: number | null; // while it measures: until it is done, estimated
  /** What one full round takes on this PC, and what that rests on; null: the server. */
  round: { seconds: number; rounds: number; basis: "own" | "others" | "guess" } | null;
  forced_seconds: number | null; // what Force test now takes; null: the server
  last_seen: string | null;
  last_measured: string | null;
  tests: number;
  pages: number | null;
  measures: string[];
  extension_version: string | null;
  /** Can its extension install new versions itself? null: the server, not heard from, or too old to say. */
  updates: "on" | "ask" | "none" | null;
  cannot_force: string | null;
  last_forced: ForcedResult | null;
  has_key: boolean; // connected with "Connect this browser", so it can be disconnected
  trial: boolean; // being tried out: only Force test now uses it, and its loads count for no profile
  link: PcLink | null; // as set by a person; null: the server, or not set
  hours: TestingHours | null; // null: the server, or any time it is idle
  opens_at: string | null; // when its next hours begin; null: they are on, or it has none
  rank: PcRank | null; // null: the server, or it has not reported its specs yet
  /** Can its browser measure while it is locked? null: not known yet. */
  locked_ok: boolean | null;
  clock_skew_s: number | null;
}

/** GET /devices — every machine that can run tests. */
export interface DevicesView {
  devices: TestDevice[];
  pc_testing_on: boolean;
  token_set: boolean; // is any PC let in
  chosen: string | null;
  sites: string[];
  decides_crown: boolean;
  extension_version: string | null;
  forced: ForcedTest | null;
  plans: TestPlan[];
}

// ── The results table (GET /results-table) ──────────────────────────────────────────────
export type ResultsMeasure = "first_paint" | "largest_paint" | "smoothness" | "wait_after_first_paint" | "longest_freeze";
/** Where the loads were measured: the test PC, or PathBrain's own browser. */
/** The profile the firewall is on. While a test holds the firewall, none is named. */
export interface OnFirewall {
  testing: boolean;
  fingerprint: string | null; // null: a test holds it, or the firewall didn't answer
  name: string | null;
  is_sqm_off: boolean;
}

export type ResultsSource = "desktop" | "nas";

/** `value` is the plain median. `vs_off` is the gap to SQM off on the days both were tested,
 *  and `call` says whether it clears the noise; both are null with too few tests to say. */
export interface ResultsReading {
  value: number | null;
  vs_off: number | null;
  call: "better" | "worse" | "unclear" | null;
}

export interface ResultsSite {
  site: string;
  loads: number;
  forced_loads: number;
  readings: Record<ResultsMeasure, ResultsReading>;
  spread: number | null;
  fastest: number | null;
  slowest: number | null;
}

export interface ResultsProfile {
  fingerprint: string;
  name: string;
  label: string;
  is_sqm_off: boolean;
  loads: number;
  forced_loads: number;
  tests: number;
  readings: Record<ResultsMeasure, ResultsReading>;
  spread: number | null;
  record: { won: number; lost: number; unsettled: number };
  /** Its place on the scale that picks the winner, and FCP and LCP on it, corrected for the hour. null: never compared on a PC. */
  on_scale: { place: number; pairs: number; first_paint: number; largest_paint: number } | null;
  sites: ResultsSite[];
}

export interface ResultsRunning {
  run_id: number;
  fingerprint: string | null;
  name: string | null;
  done: number;
  total: number;
  desktop_loads: number;
}

export interface ResultsTable {
  source: ResultsSource;
  sources: ResultsSource[];
  days: number;
  sites: string[];
  smoothness_label: string | null;
  smoothness_unit: "ms" | "score" | "count";
  rows: ResultsProfile[];
  unread_tests: number;
  running: ResultsRunning | null;
}

/** One of the front profiles, with the shape its tests make around its dot (GET /lab/test-spread). */
export interface TestSpread {
  fingerprint: string;
  name: string;
  place: number;
  tests: number;
  stripped: number;
  shape: { fcp_ms: number; lcp_ms: number }[]; // empty: too few tests for one
  slow_test_place: number | null; // the place its slowest test in the shape matches. null: too few tests
  best_place: number; // the places its dot could still move to with more tests
  worst_place: number;
}

export interface TestSpreads {
  profiles: number; // how many have a place
  kept_share: number; // the share of its tests a shape covers
  rows: TestSpread[]; // best first
}

export type StaggerMeasure = "first_paint" | "largest_paint" | "wait_after_first_paint" | "longest_freeze";

/** One measure on one site, over every profile and round, in ms. */
export interface StaggerSite {
  site: string;
  measure: StaggerMeasure;
  pairs: number;
  one_at_a_time: number;
  /** Below 0: faster staggered. */
  slower_staggered: number;
  scatter_one_at_a_time: number;
  scatter_staggered: number;
}

/** One measure on one profile against SQM off, in ms. Above 0: slower than SQM off. */
export interface StaggerProfile {
  fingerprint: string;
  measure: StaggerMeasure;
  one_at_a_time: number;
  staggered: number;
}

export interface StaggerTrialView {
  state: "none" | "waiting" | "testing" | "done";
  says: string;
  cannot: string | null;
  devices: string[];
  trial: { device: string; started_at: string; finished_at: string | null; pairs: unknown[] } | null;
  names: Record<string, string>;
  pairs_planned: number;
  sites: StaggerSite[];
  profiles: StaggerProfile[];
  loads: { staggered: boolean; loads: number; usable: number }[];
}

/** GET /line-up: very different profiles that all race each other, in rounds. */
export interface LineUpView {
  state: "none" | "waiting" | "testing" | "stopped" | "done";
  says: string;
  round: number;
  rounds: number;
  matchups: number; // done in this round
  matchups_planned: number; // in a round
  entrants: {
    name: string;
    fingerprint: string;
    what: string; // its settings in words
    compared: number;
    gaps: { measure: "first_paint" | "largest_paint"; faster_ms: number; faster_in: number }[];
    skipped: string; // why it no longer races
  }[];
}

/** GET /sqm-off-match: SQM off against the profiles in front. */
export interface OffMatchView {
  state: "none" | "waiting" | "testing" | "done";
  says: string;
  pairs: number;
  pairs_planned: number;
  compared: number; // comparisons the gaps rest on, earlier matches included
  gaps: { measure: "first_paint" | "largest_paint"; slower_ms: number; faster_in: number }[];
}

/** GET/PUT /testing-time — how testing time on a PC is shared out. Shares are parts of the time. */
export interface TestingTime {
  rest_hours: number; // the same two profiles meet at most once in this many hours
  top: number; // profiles in the top group; the others are challengers
  day: { top: number; challengers: number };
  night: { top: number; challengers: number; untested: number };
}
