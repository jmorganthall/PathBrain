// What the Dashboard's parts agree on: who a profile is on this page, and how a number is said.
import type { ResultsMeasure, ResultsProfile, ResultsTable } from "../../api/types";
import { COLORS } from "../../theme";

/** The three profiles the page keeps pointing at. */
export type Role = "best" | "firewall" | "off";

export const ROLE_COLOR: Record<Role, string> = { best: COLORS.accent, firewall: COLORS.amber, off: COLORS.magenta };

export interface Cast {
  /** The winner the Verdict names. null: none yet. */
  best: string | null;
  /** What the firewall is on. null: a test holds it, or it isn't known. */
  firewall: string | null;
  /** SQM off's fingerprint, when a PC has measured it. */
  off: string | null;
}

export function roleOf(fingerprint: string, cast: Cast): Role | null {
  if (fingerprint === cast.off) return "off";
  if (fingerprint === cast.best) return "best";
  return fingerprint === cast.firewall ? "firewall" : null;
}

export type Unit = ResultsTable["smoothness_unit"];

export const unitOf = (measure: ResultsMeasure, table: ResultsTable): Unit => (measure === "smoothness" ? table.smoothness_unit : "ms");

/** A measured value with its unit: "528 ms". Unmeasured is a dash, never 0. */
export function say(v: number | null | undefined, unit: Unit = "ms"): string {
  if (v == null) return "–";
  if (unit === "ms") return `${Math.round(v).toLocaleString()} ms`;
  return unit === "score" ? v.toFixed(3) : String(Math.round(v));
}

export const rowOf = (table: ResultsTable | null, fingerprint: string | null): ResultsProfile | null =>
  (fingerprint && table?.rows.find((r) => r.fingerprint === fingerprint)) || null;

export const count = (n: number, word: string, many = `${word}s`) => `${n.toLocaleString()} ${n === 1 ? word : many}`;

export const MEASURES: { key: ResultsMeasure; label: string }[] = [
  { key: "first_paint", label: "FCP" },
  { key: "largest_paint", label: "LCP" },
  { key: "smoothness", label: "Smoothness" },
];
