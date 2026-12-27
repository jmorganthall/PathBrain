import type { ResultsTable, SettingsProfile } from "../api/types";

/** The profiles list plus any that only a PC has measured. The NAS's ranking doesn't know those,
 *  so without this their page loads would show nowhere. */
export function withPcOnly(profiles: SettingsProfile[], table: ResultsTable | null): SettingsProfile[] {
  if (!table || table.source !== "desktop") return profiles;
  const known = new Set(profiles.map((p) => p.fingerprint));
  return [
    ...profiles,
    ...table.rows.filter((r) => !known.has(r.fingerprint)).map((r): SettingsProfile => ({
      fingerprint: r.fingerprint, label: r.label || r.fingerprint.slice(0, 8), name: r.name, is_sqm_off: r.is_sqm_off,
      // Nothing from the NAS: no runs and no scores.
      settings: null, count: 0, iterations: 0, confident: false, first_seen: "", last_seen: "",
      median: 0, p25: 0, p75: 0, min: 0, max: 0, speed: null, completion: null, completion_metrics: {},
      relative_sops: null, scores: {}, crown_scores: {}, crown_norm: {}, overall: null, overall_p25: null, overall_p75: null,
      pct_vs_sqm_off: null, weather_adjusted_overall: null, relative_overall: null, weather_relative: null,
      weather_severity: null, weather_beater: false, overall_recent: null, recent_iterations: 0, recent_scores: {},
      overall_shrunk: null, overall_shrunk_se: null, overall_se: null, optimistic: null, optimistic_p75: null,
      overall_host_adjusted: null, host_adjusted_runs: 0, host_adjustment: null, form: null, metrics: {},
    })),
  ];
}
