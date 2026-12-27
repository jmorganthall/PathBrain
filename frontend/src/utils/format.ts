// Formatting helpers for numbers and timestamps.
import type { RunEstimate } from "../api/types";

export function fmtMs(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return "—";
  return `${value.toFixed(1)} ms`;
}

export function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value == null || Number.isNaN(value)) return "—";
  return value.toFixed(digits);
}

export function fmtScore(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return "—";
  return Math.round(value).toString();
}

// Backend timestamps are UTC but may arrive without a timezone designator
// (SQLite drops tzinfo). Treat a bare timestamp as UTC so the browser renders it
// in the viewer's own local timezone instead of assuming it's already local.
export function parseApiDate(iso: string): Date {
  const hasTz = /([zZ])$|([+-]\d{2}:?\d{2})$/.test(iso.trim());
  return new Date(hasTz ? iso : `${iso}Z`);
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = parseApiDate(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function fmtTimeShort(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = parseApiDate(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

// How long ago, for a thing that just happened ("2 min ago"); its date once it is a day old.
export function fmtAgo(iso: string | null | undefined): string {
  if (!iso) return "—";
  const minutes = Math.floor((Date.now() - parseApiDate(iso).getTime()) / 60_000);
  if (Number.isNaN(minutes) || minutes >= 24 * 60) return fmtTimeShort(iso);
  if (minutes < 1) return "just now";
  return minutes < 60 ? `${minutes} min ago` : `${Math.floor(minutes / 60)} h ago`;
}

export function metricValue(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "—";
  return Number.isInteger(v) ? v.toString() : v.toFixed(1);
}

// Human-friendly duration from milliseconds, e.g. "850 ms", "12s", "2m 05s".
export function fmtDuration(ms: number | null | undefined): string {
  if (ms == null || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const totalSeconds = ms / 1000;
  if (totalSeconds < 60) return `${totalSeconds.toFixed(totalSeconds < 10 ? 1 : 0)}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = Math.round(totalSeconds % 60);
  return `${minutes}m ${seconds.toString().padStart(2, "0")}s`;
}

// How long a run of this many iterations takes: the NAS's passes, plus one turn of the PC
// that would join for each run it is split into. Null when nothing was timed yet.
export function runTotalMs(
  estimate: RunEstimate | null | undefined,
  iterations: number | null | undefined,
): number | null {
  if (estimate?.per_iteration_ms == null) return null;
  const n = Math.max(iterations || 1, 1);
  return n * estimate.per_iteration_ms + Math.ceil(n / estimate.chunk_iterations) * (estimate.pc_turn_ms ?? 0);
}

// An estimate in words, rounded so it doesn't look more exact than it is: "about 40 seconds".
export function aboutTime(seconds: number): string {
  if (seconds < 10) return "a few seconds";
  if (seconds < 90) return `about ${Math.round(seconds / 10) * 10} seconds`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 90) return `about ${minutes} minutes`;
  const rest = minutes % 60;
  return `about ${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ""}`;
}

// Estimated time remaining for an in-progress run, in ms (may be negative when
// the run is overdue). Returns null when we can't estimate.
export function runRemainingMs(
  startedAt: string | null | undefined,
  iterations: number | null | undefined,
  estimate: RunEstimate | null | undefined,
  now: number,
): number | null {
  const total = runTotalMs(estimate, iterations);
  if (!startedAt || total == null) return null;
  const started = parseApiDate(startedAt).getTime();
  if (Number.isNaN(started)) return null;
  return total - (now - started);
}
