// Small typed API client for the PathBrain backend. Uses plain fetch.
import type {
  SpeedBudget,
  CrownMeasure,
  FastestLegs,
  FrozenTool,
  LegGaps,
  ProfileConditions,
  AxisSeriesResponse,
  BaselineConfig,
  BaselineTest,
  BenchmarkConfig,
  DevicesView,
  ForcedTest,
  PcLink,
  LabArrivals,
  LabLoads,
  Ranking,
  RankMeasure,
  GradePreview,
  QueuePlacement,
  LabMatchups,
  NightView,
  TestingTime,
  LabStatus,
  AlldayDetail,
  AlldayView,
  FirstLookPlan,
  FirstLookView,
  NasTrialView,
  StaggerTrialView,
  LineUpView,
  OffMatchView,
  TestingHours,
  BrowserClient,
  ConfigSnapshot,
  DiscoverResponse,
  ExperimentDetail,
  ExperimentsResponse,
  Health,
  MetricsCatalog,
  MonitoringStatus,
  PluginInfo,
  ProviderHealth,
  RollingScore,
  RunBaseline,
  CurrentTest,
  RunDetail,
  RunEstimate,
  RunSummary,
  ScoreOut,
  SeriesResponse,
  SettingsDiagnostics,
  ApplyProfileResult,
  MethodologiesResponse,
  MethodologyDetail,
  JobStart,
  JobsResponse,
  RunScoresResponse,
  ChallengerRace,
  CrownCheckResult,
  CrownFollowConfig,
  CrownFollowStatus,
  DuelConfig,
  DuelSession,
  DuelCard,
  DuelProfileLedger,
  AlertAck,
  WriteProbe,
  WriteProbeFields,
  DuelHealth,
  DuelWeatherDistance,
  DuelStandings,
  CrownsOut,
  OnFirewall,
  ResultsRunning,
  ResultsSource,
  ResultsTable,
  TestSpreads,
  VerdictOut,
  AiConfig,
  AiModel,
  AiStreamEvent,
  AiSuggestResult,
  DataDump,
  OptimizerExport,
  ProfilePauseRollup,
  DerivationAudit,
  ProfileTest,
  ProfileTestStart,
  ProfileRefresh,
  ProfileRefreshPreview,
  RaceStart,
  SettingsImpact,
  VersionInfo,
  UpdateMode,
  UpdateTriggerResult,
  BuildChanges,
  DeploymentReport,
  UpdateConfig,
  UpdateConnectionTest,
  UpdateLog,
  ExploreLandscape,
  ExploreLedger,
  ExploreTestRequest,
  ExploreBatchResult,
  ExploreTestResult,
  ProfileTestQueue,
  QueueStatus,
  ScheduleStatus,
  RefreshStart,
  TestSettingsStart,
  SettingsProfilesResponse,
  WeatherSensitivity,
  Sweep,
  SweepField,
  SweepPipe,
  SweepPreview,
  SweepSpec,
  TestApplyResult,
  TrendHeatmapResponse,
  TrendRelativeResponse,
  WeightsResponse,
  IdleAudit,
  InstrumentDrift,
  ProfileSettingsView,
  ReachabilityAudit,
  WarmAgreement,
  CrownAgreement,
  PortableDevice,
  PortableStandings,
  PortableLocationMap,
  FirewallGuardStatus,
  LinkWatchResponse,
  LinkWatchStatus,
  PortableHome,
  PortableRecipe,
  PortableRun,
  PortableRunCreate,
  ProfileWhy,
  LeverLedger,
  LeverBase,
  LeverCampaign,
  LeverCampaignStatus,
  DecidabilityReport,
  OverallOut,
} from "./types";

// Minutes to add to UTC to reach the viewer's local time. getTimezoneOffset()
// returns local-behind-UTC minutes, so negate it.
export const tzOffsetMinutes = () => -new Date().getTimezoneOffset();

const BASE = "/api";

// Fired whenever a call starts a background job (test to minimum, run, race, sweep, …) so the
// jobs badge can refresh immediately instead of waiting out its idle poll interval.
export const JOBS_REFRESH_EVENT = "pathbrain:jobs-refresh";
export const notifyJobsChanged = () => {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(JOBS_REFRESH_EVENT));
};

// Wrap a job-starting request so a successful start nudges the jobs badge to poll now.
function startingJob<T>(p: Promise<T>): Promise<T> {
  return p.then((r) => {
    notifyJobsChanged();
    return r;
  });
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

async function request<T>(
  path: string,
  init?: RequestInit,
  opts?: { timeoutMs?: number },
): Promise<T> {
  // Optional client-side timeout so a slow/oversized request fails with a useful message
  // instead of the browser's opaque "Load failed" after some intermediary drops it.
  const controller = opts?.timeoutMs ? new AbortController() : null;
  const timer = controller
    ? setTimeout(() => controller.abort(), opts!.timeoutMs)
    : null;
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      headers: { "Content-Type": "application/json" },
      signal: controller?.signal,
      ...init,
    });
  } catch (e) {
    // fetch() rejects (TypeError "Load failed" / "Failed to fetch") only when NO HTTP response
    // arrived: an abort/timeout, a dropped connection, or an oversized request. Translate it
    // into something actionable rather than surfacing the raw browser text.
    if (controller?.signal.aborted) {
      throw new ApiError(
        0,
        `Request timed out after ${Math.round((opts!.timeoutMs || 0) / 1000)}s. ` +
          "The payload may be too large — try fewer profiles or runs per profile.",
      );
    }
    // No hint about payload size here: most calls that land in this branch are ordinary
    // reads that the server simply took too long to answer (a field-wide recompute, or a
    // duel holding the process), and blaming an export knob the page doesn't have sends
    // the reader looking for a setting that isn't there.
    throw new ApiError(
      0,
      "Couldn't reach the server — the connection dropped before it answered. " +
        "It may be busy with a long computation; try again in a moment.",
    );
  } finally {
    if (timer) clearTimeout(timer);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {
      /* ignore parse errors */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export interface ResearchExportEstimate {
  runs: number;
  browser_results: number;
  duels: number;
  per_site_seconds: number | null;
  per_site_basis: string;
}

export interface ResearchExportFile {
  name: string;
  bytes: number;
  created_at: string;
}

function researchQuery(since?: string, until?: string, perSite?: boolean): string {
  const q = new URLSearchParams();
  if (since) q.set("since", since);
  if (until) q.set("until", until);
  if (perSite) q.set("per_site", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const api = {
  health: () => request<Health>("/health"),

  // Runs
  triggerRun: (body: { label?: string; notes?: string; iterations?: number }) =>
    startingJob(request<RunDetail>("/run", { method: "POST", body: JSON.stringify(body) })),
  runEstimate: () => request<RunEstimate>("/runs/estimate"),
  cancelRun: (id: number) => request<RunDetail>(`/runs/${id}/cancel`, { method: "POST" }),

  // "Test current for X minutes": time-boxed collection on the live profile.
  currentTestStart: (minutes: number) =>
    startingJob(
      request<CurrentTest>("/current/test", { method: "POST", body: JSON.stringify({ minutes }) }),
    ),
  currentTestStatus: () => request<CurrentTest>("/current/test"),
  currentTestCancel: () =>
    request<{ cancelled: boolean; status: string | null }>("/current/test/cancel", { method: "POST" }),

  // Baseline (SQM off) test: disable shaping on every pipe, settle, benchmark, restore.
  baselineConfig: () => request<BaselineConfig>("/baseline/config"),
  baselineConfigSave: (body: Partial<Omit<BaselineConfig, "next_run_at">>) =>
    request<BaselineConfig>("/baseline/config", { method: "PUT", body: JSON.stringify(body) }),
  baselineTestStart: (body: { iterations?: number; settle_seconds?: number }) =>
    startingJob(
      request<BaselineTest>("/baseline/test", { method: "POST", body: JSON.stringify(body) }),
    ),
  baselineTestStatus: () => request<BaselineTest>("/baseline/test"),
  baselineTestCancel: () =>
    request<{ cancelled: boolean; status: string | null }>("/baseline/test/cancel", { method: "POST" }),

  // Duel ladder (head-to-head adjudication)
  duelConfig: () => request<DuelConfig>("/duel/config"),
  duelConfigSave: (body: Partial<DuelConfig>) =>
    request<DuelConfig>("/duel/config", { method: "PUT", body: JSON.stringify(body) }),
  // `contenders` fixes this session's kind ("levers" = a lever session); omitted = the
  // ladder's configured matchmaking.
  duelStart: (
    durationMinutes?: number,
    contenders?: "levers",
    campaign?: { campaign_id?: number; base_fingerprint?: string },
  ) =>
    startingJob(
      request<DuelSession>("/duel/start", {
        method: "POST",
        body: JSON.stringify({
          duration_minutes: durationMinutes ?? null,
          ...(contenders ? { contenders } : {}),
          ...(campaign ?? {}),
        }),
      })
    ),
  duelStatus: () => request<DuelSession>("/duel/status"),
  duelCancel: () =>
    request<{ cancelled: boolean; status: string | null }>("/duel/cancel", { method: "POST" }),
  duelHistory: (limit = 10) => request<{ duels: DuelSession[] }>(`/duel/history?limit=${limit}`),
  duelCard: (limit = 12, contenders?: "levers", base?: string) =>
    request<DuelCard>(
      `/duel/card?limit=${limit}${contenders ? `&contenders=${contenders}` : ""}${base ? `&base=${encodeURIComponent(base)}` : ""}`,
    ),
  // What margin the ring can currently settle, measured from its own stored margins.
  // Without `card` it is one ledger query — cheap enough for page load; with it, every
  // queued bout is priced against that number, which costs a profile-ranking pass.
  duelDecidability: (card = false, limit = 40) =>
    request<DecidabilityReport>(`/duel/decidability?card=${card}&limit=${limit}`),
  // The base picker for a new campaign: every stored profile by call sign with its pooled
  // Overall, off the cached profile list and the rollup — never a field pass.
  leverBases: () => request<{ bases: LeverBase[] }>("/levers/bases"),
  // Lever campaigns: one base profile, measured one setting at a time across sessions.
  leverCampaigns: () => request<{ campaigns: LeverCampaign[]; open_ids: number[] }>("/levers/campaigns"),
  leverCampaignCreate: (baseFingerprint: string) =>
    request<LeverCampaign>("/levers/campaigns", { method: "POST", body: JSON.stringify({ base_fingerprint: baseFingerprint }) }),
  leverCampaignStatus: (id: number) => request<LeverCampaignStatus>(`/levers/campaigns/${id}`),
  leverCampaignClose: (id: number) => request<LeverCampaign>(`/levers/campaigns/${id}/close`, { method: "POST" }),
  // Prices raising `belt_every`: severity shift between legs 1–4 apart, from recent duel
  // sessions' own runs. Stamps every leg on demand, so it gets a generous fuse.
  duelWeatherDistance: (sessions = 10, legs = 400) =>
    request<DuelWeatherDistance>(
      `/duel/weather-distance?sessions=${sessions}&legs=${legs}`,
      undefined,
      { timeoutMs: 120_000 },
    ),
  duelHealth: (sessions = 50) =>
    request<DuelHealth>(`/duel/health?sessions=${sessions}`, undefined, { timeoutMs: 30_000 }),

  // Clearing a diagnostic banner. The signature the caller passes back is the one it was
  // shown, so acknowledging a reading that has since moved records what the person actually
  // read and the next poll shows them what changed.
  // Write and ping: measure what one firewall write costs the network.
  writeProbeStatus: () =>
    request<{
      current: WriteProbe | null;
      recent: WriteProbe[];
      // The firewall address PathBrain is already configured with — the page fills it in
      // rather than asking for something the application knows.
      defaults?: { firewall_target: string | null; through_target: string };
    }>("/firewall/write-probe"),
  startWriteProbe: (body: {
    changes: { pipe_uuid?: string | null; param: string; value: unknown }[];
    firewall_target?: string;
    through_target?: string;
    baseline_s?: number;
    settle_s?: number;
  }) =>
    request<{ id: number; status: string }>("/firewall/write-probe", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  writeProbeFields: (pipe_uuid?: string) =>
    request<WriteProbeFields>(
      `/firewall/write-probe/fields${pipe_uuid ? `?pipe_uuid=${encodeURIComponent(pipe_uuid)}` : ""}`,
    ),
  cancelWriteProbe: () =>
    request<{ cancelled: boolean }>("/firewall/write-probe/cancel", { method: "POST" }),

  alertAcks: () => request<{ acks: AlertAck[] }>("/alerts"),
  ackAlert: (key: string, signature: string, state?: Record<string, unknown> | null) =>
    request<AlertAck>(`/alerts/${encodeURIComponent(key)}/ack`, {
      method: "POST",
      body: JSON.stringify({ signature, state: state ?? null }),
    }),
  unackAlert: (key: string) =>
    request<{ key: string; cleared: boolean }>(`/alerts/${encodeURIComponent(key)}/ack`, {
      method: "DELETE",
    }),
  // A bounded wait, because the alternative is worse than a slow page: with no timeout the
  // Duels card spins on "Loading the ladder…" forever when a request is lost, and the
  // failure is indistinguishable from an empty ledger. Measured at ~0.4s on a real-sized
  // ledger, so 30s is a long way past "slow" and firmly into "not coming back".
  duelStandings: (sessions = 50) =>
    request<DuelStandings>(`/duel/standings?sessions=${sessions}`, undefined, {
      timeoutMs: 30_000,
    }),
  // One profile's head-to-head record — its standings row, opponents and bout tape, all
  // signed from that profile's own side (for the Profile Detail page's ring card).
  duelProfile: (fingerprint: string, sessions = 50) =>
    request<DuelProfileLedger>(
      `/duel/profile/${encodeURIComponent(fingerprint)}?sessions=${sessions}`,
    ),

  // Results
  latestResult: () => request<RunDetail>("/results/latest"),
  result: (id: number) => request<RunDetail>(`/results/${id}`),
  resultBaseline: (id: number) => request<RunBaseline>(`/results/${id}/baseline`),

  // History
  history: (limit = 50, offset = 0, fingerprint?: string) =>
    request<RunSummary[]>(
      `/history?limit=${limit}&offset=${offset}` +
        (fingerprint ? `&fingerprint=${encodeURIComponent(fingerprint)}` : "")
    ),
  historyCount: (fingerprint?: string) =>
    request<{ count: number }>(
      "/history/count" + (fingerprint ? `?fingerprint=${encodeURIComponent(fingerprint)}` : "")
    ),
  historySeries: (limit = 100, includeLegacy = false) =>
    request<SeriesResponse>(`/history/series?limit=${limit}&include_legacy=${includeLegacy}`),

  // Score
  weights: () => request<WeightsResponse>("/score/weights"),
  scorePreview: (body: Record<string, Record<string, number>>) =>
    request<ScoreOut>("/score/preview", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  score: (id: number) => request<ScoreOut>(`/score/${id}`),
  rollingScore: (hours = 24, fingerprint?: string) =>
    request<RollingScore>(
      `/score/rolling?hours=${hours}` + (fingerprint ? `&fingerprint=${encodeURIComponent(fingerprint)}` : "")
    ),
  axisSeries: (limit = 100, fingerprint?: string) =>
    request<AxisSeriesResponse>(
      `/score/axis-series?limit=${limit}` + (fingerprint ? `&fingerprint=${encodeURIComponent(fingerprint)}` : "")
    ),
  // Methodology layer (versioned interpretation)
  methodologies: () => request<MethodologiesResponse>("/methodologies"),
  methodologyCurrent: () => request<MethodologyDetail>("/methodologies/current"),
  idleAudit: (limit = 200) => request<IdleAudit>(`/methodologies/idle-audit?limit=${limit}`),
  instrumentDrift: (days = 14) => request<InstrumentDrift>(`/methodologies/instrument-drift?days=${days}`),
  warmAgreement: (minRuns = 5) => request<WarmAgreement>(`/methodologies/warm-agreement?min_runs=${minRuns}`),
  // Two methodology versions, one field: did the publish change who wins? `a` defaults to the
  // registry version before `b`, `b` to the current one.
  crownAgreement: (a?: string, b?: string, minRuns = 5) => {
    const q = new URLSearchParams({ min_runs: String(minRuns) });
    if (a) q.set("a", a);
    if (b) q.set("b", b);
    return request<CrownAgreement>(`/methodologies/crown-agreement?${q.toString()}`);
  },
  reachabilityAudit: () => request<ReachabilityAudit>(`/methodologies/reachability`),
  profileConditions: (fp: string) =>
    request<ProfileConditions>(`/settings/profiles/${encodeURIComponent(fp)}/conditions`),
  profileSettingsView: (fp: string) =>
    request<ProfileSettingsView>(`/settings/profiles/${encodeURIComponent(fp)}/settings`),
  methodology: (version: string) =>
    request<MethodologyDetail>(`/methodologies/${encodeURIComponent(version)}`),
  runScores: (id: number) => request<RunScoresResponse>(`/score/${id}/methodologies`),
  // Profile-level roll-up of the "Where's the pause?" diagnostic across the profile's runs.
  profilePauses: (fingerprint: string) =>
    request<ProfilePauseRollup>(`/results/profile/${encodeURIComponent(fingerprint)}/pauses`),
  // Where a win lives: what the Overall gap between this profile and a reference is made of
  // (per crown leg, per navigation phase, per site), each delta with its noise bar.
  profileWhy: (fingerprint: string, vs?: string | null, limit?: number) => {
    const q = new URLSearchParams();
    if (vs) q.set("vs", vs);
    if (limit != null) q.set("limit", String(limit));
    const qs = q.toString();
    return request<ProfileWhy>(
      `/settings/profiles/${encodeURIComponent(fingerprint)}/why${qs ? `?${qs}` : ""}`,
    );
  },
  // Read-only data-integrity audit: re-derive a profile's oldest + newest runs from raw and
  // report whether the stored metrics reproduce (are old and new runs like-for-like?).
  verifyProfileDerivation: (fingerprint: string) =>
    request<DerivationAudit>(
      `/settings/profiles/${encodeURIComponent(fingerprint)}/verify-derivation`,
    ),
  regradeHistory: () => startingJob(request<JobStart>("/score/regrade", { method: "POST" })),
  // Fork the current methodology, re-anchor one metric's `best`. Re-grades onto it when
  // `regrade` is true; when false, publishes only (batch several re-anchors, then re-grade once).
  reanchorMetric: (metricKey: string, best: number, regrade = true) =>
    request<{ version: string; job_id: string | null; regrade_deferred?: boolean }>(
      "/methodologies/reanchor",
      {
        method: "POST",
        body: JSON.stringify({ metric_key: metricKey, best, regrade }),
      },
    ),
  // Change the sites the benchmark measures — published as a new methodology version that
  // owns the list, so runs against another set are quarantined rather than pooled.
  // `client` is the browser client the pages are loaded as (headless mode, user agent,
  // viewport, locale, timezone) — the other half of the collection; omitted, the config's
  // current client is declared.
  publishSites: (browserUrls: string[], httpUrls: string[], regrade = true, client?: BrowserClient) =>
    request<{
      version: string;
      changed: boolean;
      added: string[];
      removed: string[];
      client_changes: string[];
      job_id: string | null;
      regrade_deferred?: boolean;
    }>("/methodologies/sites", {
      method: "POST",
      body: JSON.stringify({ browser_urls: browserUrls, http_urls: httpUrls, regrade, client }),
    }),
  // Pick which published methodology scores runs "at present" (the config pin). Pass null to clear
  // the pin and follow the shipped latest. Re-grades history under the choice (background job).
  setCurrentMethodology: (version: string | null) =>
    startingJob(
      request<{ version: string; job_id: string | null }>("/methodologies/set-current", {
        method: "POST",
        body: JSON.stringify({ version }),
      }),
    ),

  // Background jobs feed (powers the top-right "running jobs" dropdown)
  jobs: () => request<JobsResponse>("/jobs"),
  // Cancel a job by the cancel_url the feed provides (a chunk's own run, or a parent's
  // whole-operation cancel). The url is a server-provided /api path; response shape varies.
  cancelJob: (cancelUrl: string) => request<Record<string, unknown>>(cancelUrl, { method: "POST" }),

  // Monitoring
  monitoring: () => request<MonitoringStatus>("/monitoring"),
  // Everything scheduled to run, soonest first — not just the monitoring cadence.
  schedule: () => request<ScheduleStatus>("/schedule"),

  // Settings correlation
  settingsProfiles: (completeOnly = true) =>
    request<SettingsProfilesResponse>(
      `/settings/profiles?complete_only=${completeOnly}&tz_offset=${tzOffsetMinutes()}`
    ),
  settingsImpact: (completeOnly = true) =>
    request<SettingsImpact>(`/settings/impact?complete_only=${completeOnly}`),
  settingsBackfill: () =>
    request<{ updated: number; fingerprint: string }>("/settings/backfill", { method: "POST" }),
  // Recompute every run's settings fingerprint from its own captured settings — collapses all
  // "SQM off" runs into one profile (keeps the data, just re-keys the grouping).
  settingsRefingerprint: () =>
    request<{ scanned: number; rekeyed: number }>("/settings/refingerprint", { method: "POST" }),
  settingsDiagnostics: () => request<SettingsDiagnostics>("/settings/diagnostics"),
  // Weather ↔ crown correlation diagnostic (per-covariate × crown-metric Spearman ρ,
  // pooled + within-profile). Heavy (scans all comparable runs) — fetch on demand only.
  weatherSensitivity: () => request<WeatherSensitivity>("/settings/weather-sensitivity"),
  // Write a stored profile to the firewall. preview=true returns the planned
  // field changes without writing, so the UI can confirm an exact diff first.
  // runBenchmark (default true) kicks a single-iteration benchmark on the applied profile.
  applyProfile: (fingerprint: string, preview = false, runBenchmark = true) =>
    request<ApplyProfileResult>("/settings/apply-profile", {
      method: "POST",
      body: JSON.stringify({ fingerprint, preview, run_benchmark: runBenchmark }),
    }),
  // Benchmark a stored profile: apply it, run it, restore the prior settings. `iterations`
  // omitted tops it up to the confidence minimum (refused once it's already confident — there
  // is nothing to top up); an explicit count runs exactly that many, which is how an already
  // confident profile gets re-measured.
  testProfile: (fingerprint: string, iterations?: number) =>
    startingJob(
      request<ProfileTestStart>("/settings/test-profile", {
        method: "POST",
        body: JSON.stringify({ fingerprint, iterations: iterations ?? null }),
      }),
    ),
  profileTestCurrent: () =>
    request<{ test: ProfileTest | null }>("/settings/test-profile/current"),

  // Challenger race: adaptively test promising limited-data profiles one iteration at
  // a time within a time budget, eliminating any that can't overtake the best.
  startRace: (timeBudgetMinutes: number, autoPromote: boolean) =>
    startingJob(
      request<RaceStart>("/settings/race", {
        method: "POST",
        body: JSON.stringify({ time_budget_minutes: timeBudgetMinutes, auto_promote: autoPromote }),
      }),
    ),
  raceCurrent: () => request<{ race: ChallengerRace | null }>("/settings/race"),
  cancelRace: () => request<{ cancelled: boolean }>("/settings/race/cancel", { method: "POST" }),

  // The Overall page: one ranking fitted over the pooled record and the ring together.
  // Nothing to set — the pooled slack is measured from the ledger, never chosen.
  // `backtest` off skips the held-out predictive check for a quicker read (the Dashboard card).
  overall: (opts?: { backtest?: boolean }) =>
    request<OverallOut>(`/overall${opts?.backtest === false ? "?backtest=false" : ""}`),

  // The Verdict: the crown Auto-apply follows, who named it and why, and its history.
  verdict: (history = 20) => request<VerdictOut>(`/verdict?history=${history}`),

  // Crown follower ("Follow best"): status + churn stats, config toggle, and a manual sync.
  crowns: () => request<CrownsOut>("/settings/crowns"),
  profileRename: (fingerprint: string, name: string) =>
    request<{ fingerprint: string; name: string }>(
      `/settings/profiles/${encodeURIComponent(fingerprint)}/name`,
      { method: "PUT", body: JSON.stringify({ name }) }
    ),
  crownFollow: () => request<CrownFollowStatus>("/settings/crown-follow"),
  fastestGaps: (fps: string[]) =>
    request<{ fastest: FastestLegs | null; gaps: Record<string, LegGaps> }>(
      `/settings/fastest-gaps?${fps.map((f) => `fp=${encodeURIComponent(f)}`).join("&")}`
    ),
  crownFollowUpdate: (body: {
    enabled?: boolean;
    interval_minutes?: number;
    lcp_band_pct?: number;
    fcp_band_pct?: number;
    speed_budget?: Partial<SpeedBudget>;
  }) =>
    request<{ config: CrownFollowConfig }>("/settings/crown-follow", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  // Whether SQM off may hold the crown: publishes the current methodology with that one
  // judgement number changed, as a version on the same scale (scores carry over).
  publishUnshapedCrown: (allow: boolean) =>
    request<{ changed: boolean; version: string; allow_unshaped_crown: boolean; job_id: string | null }>(
      "/methodologies/unshaped-crown",
      { method: "POST", body: JSON.stringify({ allow }) },
    ),
  // What the overnight ring scores head to head: publishes the current methodology with its
  // Overall set to the measure, as a version of its own (a new scale, so runs re-grade).
  publishCrownMeasure: (measure: CrownMeasure) =>
    request<{ changed: boolean; version: string; crown_measure: CrownMeasure; job_id: string | null }>(
      "/methodologies/crown-measure",
      { method: "POST", body: JSON.stringify({ measure }) },
    ),
  crownFollowSync: () =>
    request<{ result: CrownCheckResult }>("/settings/crown-follow/sync", { method: "POST" }),

  // Re-run stored profiles: apply each, run a chosen number of iterations, restore the
  // baseline at the end. `refreshPreview` estimates time before committing. `top` (optional)
  // re-runs only the top-N profiles, winner-first by their Overall under the prior methodology.
  // `fingerprints` re-runs exactly those profiles (the "Re-run outliers" scope) and overrides `top`.
  refreshPreview: (iterations: number, top?: number, fingerprints?: string[]) =>
    request<ProfileRefreshPreview>(
      `/settings/refresh/preview?iterations=${iterations}` +
        (fingerprints?.length
          ? `&fingerprints=${encodeURIComponent(fingerprints.join(","))}`
          : top
            ? `&top=${top}`
            : ""),
    ),
  startRefresh: (iterations: number, top?: number, fingerprints?: string[]) =>
    startingJob(
      request<RefreshStart>(
        "/settings/refresh",
        {
          method: "POST",
          body: JSON.stringify(
            fingerprints?.length ? { iterations, fingerprints } : top ? { iterations, top } : { iterations },
          ),
        },
      ),
    ),
  refreshCurrent: () => request<{ refresh: ProfileRefresh | null }>("/settings/refresh"),
  cancelRefresh: () => request<{ cancelled: boolean }>("/settings/refresh/cancel", { method: "POST" }),

  // Build identity + best-effort "newer build available to pull" check.
  version: () => request<VersionInfo>("/version"),
  // Force a fresh upstream check now, bypassing the 1-hour cache (the "Check now" button).
  refreshVersion: () => request<VersionInfo>("/version/refresh", { method: "POST" }),

  // One-click self-update: ask Watchtower to pull the newer image and recreate this container.
  triggerUpdate: (mode: UpdateMode) =>
    request<UpdateTriggerResult>(`/update/trigger?mode=${mode}`, { method: "POST" }),
  cancelWaitingUpdate: () => request<{ cancelled: boolean }>("/update/waiting", { method: "DELETE" }),
  // Merged changes in the build waiting to be pulled, or (since) what this build added.
  buildChanges: (since?: string) =>
    request<BuildChanges>(`/update/changes${since ? `?since=${encodeURIComponent(since)}` : ""}`),
  updateDeployment: () => request<DeploymentReport>("/update/deployment"),
  // Watchtower integration: config state (no network) + a reachability test (no update triggered).
  selfUpdateConfig: () => request<UpdateConfig>("/update/config"),
  testUpdateConnection: () =>
    request<UpdateConnectionTest>("/update/test", { method: "POST" }),
  // The exploration landscape: lever response curves, interactions, coverage gaps and the
  // candidate profiles worth measuring next. Costs a compute_profiles pass, so it's
  // fetched on demand rather than on page load.
  exploreLandscape: (suggestions = 3, confidentOnly = true) =>
    request<ExploreLandscape>(
      `/explore/landscape?suggestions=${suggestions}&confident_only=${confidentOnly}`,
    ),
  // Measure one recommendation — and record the claim it made first, so the ledger below
  // can grade it later. `iterations` omitted = top up to the confidence minimum.
  exploreTest: (body: ExploreTestRequest) =>
    startingJob(
      request<ExploreTestResult>("/explore/test", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    ),
  // Queue the top N recommendations at M iterations each — "run the smartest bets".
  // `rank: "confidence"` ranks by the pessimistic end of a ledger-calibrated band (what to
  // back); `"upside"` keeps the page's exploring order (what to go and look at).
  exploreTestBatch: (body: {
    count: number;
    iterations?: number | null;
    rank?: "confidence" | "upside";
  }) =>
    startingJob(
      request<ExploreBatchResult>("/explore/test-batch", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    ),

  // What holds the pipeline and what is already queued — asked before spending a
  // benchmark, so a busy pipeline can be a "queue this?" question instead of a surprise.
  // The universal read: covers every engine, not just profile tests.
  jobQueue: () => request<QueueStatus>("/queue"),
  cancelQueuedJob: (ticketId: number) =>
    request<{ cancelled: boolean }>(`/queue/${ticketId}/cancel`, { method: "POST" }),
  profileTestQueue: () => request<ProfileTestQueue>("/settings/test-profile/queue"),

  // The recommendation ledger: every claim Explore made, graded against what the link
  // actually did. Two indexed queries, so unlike the landscape it's cheap to fetch on load.
  // The lever ledger: every single-lever duel match pooled per lever, beside the mechanism
  // prediction for an unsaturated link.
  leverLedger: (sessions = 50) => request<LeverLedger>(`/explore/levers?sessions=${sessions}`),
  exploreRecommendations: (limit = 50) =>
    request<ExploreLedger>(`/explore/recommendations?limit=${limit}`),

  // The self-update ledger: every attempt and whether the build actually changed.
  updateLog: (limit = 10) => request<UpdateLog>(`/update/log?limit=${limit}`),

  // The Profiles table's page-load columns: one row per profile, opening to its sites
  resultsTable: (source: ResultsSource | null) =>
    request<ResultsTable>(`/results-table${source ? `?source=${source}` : ""}`),
  testSpread: () => request<TestSpreads>("/lab/test-spread"),
  onFirewall: () => request<OnFirewall>("/settings/on-firewall"),
  resultsRunning: () => request<ResultsRunning | null>("/results-table/running"),

  // The test desktop (the lab extension)
  devices: () => request<DevicesView>("/devices"),
  forceTest: (device: string | null, minutes: number | null = null) =>
    startingJob(
      request<{ test: ForcedTest } & QueuePlacement>("/devices/force", { method: "POST", body: JSON.stringify({ device, minutes }) }),
    ),
  setPcLink: (device: string | null, link: PcLink | null) =>
    request<void>("/devices/link", { method: "PUT", body: JSON.stringify({ device, link }) }),
  setPcHours: (device: string | null, hours: TestingHours) =>
    request<void>("/devices/hours", { method: "PUT", body: JSON.stringify({ device, hours }) }),
  firstLook: () => request<FirstLookView>("/first-look"),
  firstLookPlan: (top: number) => request<FirstLookPlan>(`/first-look/plan?top=${top}`),
  startFirstLook: (ask: { top: number; loads: number; untimed: boolean; tonight: boolean }) =>
    request<FirstLookView>("/first-look", { method: "POST", body: JSON.stringify(ask) }),
  stopFirstLook: () => request<FirstLookView>("/first-look/stop", { method: "POST" }),
  nasTrial: () => request<NasTrialView>("/nas-trial"),
  bookNasTrial: () => request<NasTrialView>("/nas-trial", { method: "POST" }),
  stopNasTrial: () => request<NasTrialView>("/nas-trial/stop", { method: "POST" }),
  staggerTrial: () => request<StaggerTrialView>("/stagger-trial"),
  startStaggerTrial: (device: string) => request<StaggerTrialView>(`/stagger-trial?device=${encodeURIComponent(device)}`, { method: "POST" }),
  lineUp: () => request<LineUpView>("/line-up"),
  startLineUp: () => request<LineUpView>("/line-up", { method: "POST" }),
  stopLineUp: () => request<LineUpView>("/line-up/stop", { method: "POST" }),
  offMatch: () => request<OffMatchView>("/sqm-off-match"),
  startOffMatch: () => request<OffMatchView>("/sqm-off-match", { method: "POST" }),
  stopOffMatch: () => request<OffMatchView>("/sqm-off-match/stop", { method: "POST" }),
  stopStaggerTrial: () => request<StaggerTrialView>("/stagger-trial/stop", { method: "POST" }),
  testingTime: () => request<TestingTime>("/testing-time"),
  setTestingTime: (t: TestingTime) => request<TestingTime>("/testing-time", { method: "PUT", body: JSON.stringify(t) }),
  night: () => request<NightView>("/night"),
  setNight: (light_first: boolean) => request<NightView>("/night", { method: "PUT", body: JSON.stringify({ light_first }) }),
  stopNight: () => request<NightView>("/night/stop", { method: "POST" }),
  allday: () => request<AlldayView>("/allday"),
  alldayDetail: () => request<AlldayDetail>("/allday/detail"),
  setAllday: (change: { enabled?: boolean; profiles?: string[] }) =>
    request<AlldayView>("/allday", { method: "PUT", body: JSON.stringify(change) }),
  pauseAllday: () =>
    request<AlldayView>("/allday/pause", { method: "POST", body: JSON.stringify({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }) }),
  resumeAllday: () => request<AlldayView>("/allday/resume", { method: "POST" }),
  disconnectPc: (device: string) => request<void>("/devices/disconnect", { method: "POST", body: JSON.stringify({ device }) }),
  forceTestStop: () => request<ForcedTest | null>("/devices/force/stop", { method: "POST" }),
  labStatus: () => request<LabStatus>("/lab/status"),
  /** `against`: only that profile's. */
  labMatchups: (against?: string) => request<LabMatchups>(`/lab/matchups${against ? `?against=${encodeURIComponent(against)}` : ""}`),
  labArrivals: () => request<LabArrivals>("/lab/arrivals"),
  labLoads: (days: number, metric: string | null) =>
    request<LabLoads>(`/lab/loads?days=${days}${metric ? `&metric=${encodeURIComponent(metric)}` : ""}`),
  /** `days`: how far back pairs count (0: all). null: as far as the rule that picks the winner. */
  labRanking: (measures: RankMeasure[], days: number | null) =>
    request<Ranking>(`/lab/ranking?${measures.map((m) => `measure=${m}`).join("&")}${days == null ? "" : `&days=${days}`}`),
  gradePreview: (measures: RankMeasure[], days: number) =>
    request<GradePreview>(`/lab/grade-rule?days=${days}${measures.map((m) => `&measure=${m}`).join("")}`),
  useGradeRule: (measures: RankMeasure[], days: number, winner: string | null) =>
    request<GradePreview>("/lab/grade-rule", { method: "POST", body: JSON.stringify({ measures, days, winner }) }),
  labExtensionUrl: () => `${BASE}/lab/extension.zip`,

  // Config
  config: () => request<BenchmarkConfig>("/config"),
  updateConfig: (partial: Record<string, unknown>) =>
    request<BenchmarkConfig>("/config", {
      method: "PUT",
      body: JSON.stringify(partial),
    }),
  frozenTools: () => request<{ tools: FrozenTool[] }>("/config/frozen"),
  resetConfig: () => request<BenchmarkConfig>("/config/reset", { method: "POST" }),
  adoptRubric: () => request<BenchmarkConfig>("/config/adopt-rubric", { method: "POST" }),
  rescoreHistory: () => startingJob(request<JobStart>("/score/rescore", { method: "POST" })),
  rederiveHistory: () => startingJob(request<JobStart>("/score/rederive", { method: "POST" })),
  providerHealth: () => request<ProviderHealth>("/config/provider"),
  discover: () => request<DiscoverResponse>("/config/discover", { method: "POST" }),
  testApply: () => request<TestApplyResult>("/config/test-apply", { method: "POST" }),

  // Shotgun Sweep
  sweepPipes: () => request<{ pipes: SweepPipe[] }>("/sweep/pipes"),
  sweepFields: () => request<{ fields: SweepField[] }>("/sweep/fields"),
  sweepPreview: (body: { spec: SweepSpec; iterations: number; dwell_minutes: number }) =>
    request<SweepPreview>("/sweep/preview", { method: "POST", body: JSON.stringify(body) }),
  startSweep: (body: {
    spec: SweepSpec;
    iterations: number;
    dwell_minutes: number;
    dry_run: boolean;
    pipe_uuid?: string | null;
  }) =>
    startingJob(
      request<Sweep>(`/sweep?tz_offset=${tzOffsetMinutes()}`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    ),
  sweepCurrent: () =>
    request<{ sweep: Sweep | null }>(`/sweep/current?tz_offset=${tzOffsetMinutes()}`),
  cancelSweep: (id: number) =>
    request<{ cancelling: boolean }>(`/sweep/${id}/cancel`, { method: "POST" }),
  applySweepBest: (id: number) =>
    request<{ ok: boolean; applied: Record<string, unknown>; run_id: number | null; sops: number | null }>(
      `/sweep/${id}/apply-best`,
      { method: "POST" }
    ),
  snapshots: () => request<ConfigSnapshot[]>("/config/snapshots"),

  // Consolidated raw export of the last N runs.
  dataDump: (limit: number) => request<DataDump>(`/history/dump?limit=${limit}`),
  optimizerExport: (runsPerProfile: number, profileLimit?: number) =>
    request<OptimizerExport>(
      `/settings/export/optimizer?runs_per_profile=${runsPerProfile}` +
        (profileLimit ? `&profile_limit=${profileLimit}` : ""),
      undefined,
      { timeoutMs: 120_000 },
    ),

  // Research export (docs/plan-learning-engine.md, phase 1): a streamed .zip built by a job.
  researchExportEstimate: (since?: string, until?: string) =>
    request<ResearchExportEstimate>(`/export/research/estimate${researchQuery(since, until)}`, undefined, {
      timeoutMs: 120_000,
    }),
  researchExportStart: (since?: string, until?: string, perSite = false) =>
    request<{ job_id: string }>(
      `/export/research${researchQuery(since, until, perSite)}`,
      { method: "POST" },
    ),
  researchExports: () => request<{ exports: ResearchExportFile[]; keep: number }>("/export/research"),
  researchExportUrl: (name: string) => `${BASE}/export/research/${encodeURIComponent(name)}`,

  // AI (OpenRouter)
  aiConfig: () => request<AiConfig>("/ai/config"),
  aiSaveConfig: (body: { api_key?: string; model?: string; prompt?: string }) =>
    request<AiConfig>("/ai/config", { method: "PUT", body: JSON.stringify(body) }),
  aiClearKey: () => request<AiConfig>("/ai/config/key", { method: "DELETE" }),
  aiModels: () => request<{ models: AiModel[] }>("/ai/models"),
  aiSuggest: (body: {
    model?: string;
    prompt?: string;
    runs_per_profile?: number;
    profile_limit?: number | null;
  }) =>
    request<AiSuggestResult>(
      "/ai/suggest",
      { method: "POST", body: JSON.stringify(body) },
      // The server blocks on OpenRouter (its own 180s cap); allow headroom past that so a
      // slow model returns rather than the browser aborting with an opaque error.
      { timeoutMs: 240_000 },
    ),
  // Streaming variant: the model's reasoning + answer arrive token-by-token as Server-Sent
  // Events, so a long request never times out and the UI shows progress live. `onEvent` fires
  // for each event; the promise resolves when the stream closes. Pass a signal to cancel.
  aiSuggestStream: async (
    body: { model?: string; prompt?: string; runs_per_profile?: number; profile_limit?: number | null },
    onEvent: (evt: AiStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> => {
    let res: Response;
    try {
      res = await fetch(`${BASE}/ai/suggest/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal,
      });
    } catch (e) {
      if (signal?.aborted) return;
      throw new ApiError(0, "Couldn't reach the server to start the stream.");
    }
    if (!res.ok || !res.body) {
      let detail = res.statusText;
      try {
        const b = await res.json();
        if (b && typeof b.detail === "string") detail = b.detail;
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      // SSE events are separated by a blank line.
      let sep: number;
      while ((sep = buf.indexOf("\n\n")) !== -1) {
        const block = buf.slice(0, sep);
        buf = buf.slice(sep + 2);
        for (const line of block.split("\n")) {
          const t = line.replace(/^\s+/, "");
          if (!t.startsWith("data:")) continue;
          const data = t.slice(5).trim();
          if (!data) continue;
          try {
            onEvent(JSON.parse(data) as AiStreamEvent);
          } catch {
            /* skip a partial/garbled line */
          }
        }
      }
    }
  },
  // Apply arbitrary settings (e.g. an AI suggestion) to the firewall PERMANENTLY. preview=true
  // returns the exact planned writes (for the confirm dialog); commit writes + optional benchmark.
  applySettings: (body: {
    settings: unknown;
    label?: string;
    preview?: boolean;
    run_benchmark?: boolean;
  }) =>
    startingJob(
      request<ApplyProfileResult>("/settings/apply-settings", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    ),
  // Apply arbitrary settings (e.g. an AI suggestion) onto the live profile and test to minimum.
  testSettings: (body: { settings: unknown; label?: string; iterations?: number }) =>
    startingJob(
      request<TestSettingsStart>(
        "/settings/test-settings",
        { method: "POST", body: JSON.stringify(body) },
      ),
    ),

  // Plugins
  plugins: () => request<PluginInfo[]>("/plugins"),

  // Metric registry (single source of truth for metric metadata)
  metrics: () => request<MetricsCatalog>("/metrics"),

  // Historical trends (day-of-week × hour-of-day baselines + relative reading)
  trendsHeatmap: (metric: string, days?: number) =>
    request<TrendHeatmapResponse>(
      `/trends/heatmap?metric=${encodeURIComponent(metric)}&tz_offset=${tzOffsetMinutes()}` +
        (days != null ? `&days=${days}` : "")
    ),
  trendsRelative: (windowHours?: number, days?: number) =>
    request<TrendRelativeResponse>(
      `/trends/relative?tz_offset=${tzOffsetMinutes()}` +
        (windowHours != null ? `&window_hours=${windowHours}` : "") +
        (days != null ? `&days=${days}` : "")
    ),

  // Experiment engine
  experiments: () => request<ExperimentsResponse>("/experiments"),
  experiment: (id: number) => request<ExperimentDetail>(`/experiments/${id}`),
  abortExperiment: () => request<{ aborted: boolean }>("/experiments/abort", { method: "POST" }),

  // Portable (away) test: a plain-browser instrument any device can run, compared only
  // "vs home" on the same device + recipe (its own table; never the pooled ledger).
  portableRecipe: () => request<PortableRecipe>("/portable/recipe"),
  // `device_id` only steers which spelling of a remembered venue is suggested first (your
  // own, when this device has named the place before) — never what is compared.
  portableHome: (egress?: {
    egress_ip?: string | null;
    egress_ip_v6?: string | null;
    device_id?: string | null;
  }) => {
    const q = new URLSearchParams();
    if (egress?.egress_ip) q.set("egress_ip", egress.egress_ip);
    if (egress?.egress_ip_v6) q.set("egress_ip_v6", egress.egress_ip_v6);
    if (egress?.device_id) q.set("device_id", egress.device_id);
    const qs = q.toString();
    return request<PortableHome>(`/portable/home${qs ? `?${qs}` : ""}`);
  },
  portableUpload: (body: PortableRunCreate) =>
    request<PortableRun>("/portable/runs", { method: "POST", body: JSON.stringify(body) }, { timeoutMs: 60_000 }),
  portableRuns: (deviceId?: string, limit = 50) =>
    request<PortableRun[]>(
      `/portable/runs?limit=${limit}` + (deviceId ? `&device_id=${encodeURIComponent(deviceId)}` : ""),
    ),
  portableRun: (id: number) => request<PortableRun>(`/portable/runs/${id}`),
  portableDelete: (id: number) => request<void>(`/portable/runs/${id}`, { method: "DELETE" }),
  portableDevices: () => request<PortableDevice[]>("/portable/devices"),
  portableStandings: () => request<PortableStandings>("/portable/standings"),
  portableLocations: () => request<PortableLocationMap>("/portable/locations"),
  firewallGuard: (limit = 25) => request<FirewallGuardStatus>(`/firewall/guard?limit=${limit}`),
  linkWatch: (limit = 100, hours = 24) =>
    request<LinkWatchResponse>(`/firewall/watch?limit=${limit}&hours=${hours}`),
  setLinkWatch: (enabled: boolean) =>
    request<LinkWatchStatus>("/firewall/watch", { method: "POST", body: JSON.stringify({ enabled }) }),
  portableDeviceRename: (deviceId: string, label: string | null) =>
    request<{ device_id: string; label: string | null }>(
      `/portable/devices/${encodeURIComponent(deviceId)}`,
      { method: "PUT", body: JSON.stringify({ label }) },
    ),
};
