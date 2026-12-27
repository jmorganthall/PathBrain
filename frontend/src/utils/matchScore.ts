// The running score of a match nobody has won yet: how many back-to-back pairs each side took
// on each measure that decides it. The measures are never blended, so when they disagree the
// words say so. Who won, and how many pairs that takes, come from the server.
import type { LabHeadToHead } from "../api/types";

const LABELS: Record<string, string> = {
  first_paint: "FCP", largest_paint: "LCP", first_paint_slowest: "slowest FCP", largest_paint_slowest: "slowest LCP",
};

export const listed = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

/** A chosen rule is named by the server. In the standard one, what isn't a paint is the smoothness measure. */
const labelOf = (h: LabHeadToHead, metric: string) => (h.grade.length ? metric : LABELS[metric] ?? "smoothness");

/** What the matches are scored on: "FCP × LCP", or "FCP, LCP and smoothness, each by itself". */
export function scoredOn(h: LabHeadToHead): string {
  const on = listed(h.judged_on.map((m) => labelOf(h, m)));
  return h.judged_on.length > 1 ? `${on}, each by itself` : on;
}

export interface MatchScore {
  /** This side's standing. "split": ahead on one measure and behind on another. */
  state: "ahead" | "behind" | "split" | "even";
  measures: { label: string; won: number; lost: number }[];
  /** At least this many more pairs before it can be decided. 0 once there are enough. */
  more: number;
}

/** The score so far, told from `fingerprint`'s side. */
export function scoreOf(h: LabHeadToHead, fingerprint: string): MatchScore {
  const isA = h.a === fingerprint;
  const measures = h.judged_on.flatMap((k) => h.metrics.filter((m) => m.metric === k && m.pairs > 0)).map((m) => ({
    label: labelOf(h, m.metric), won: isA ? m.a_wins : m.b_wins, lost: isA ? m.b_wins : m.a_wins,
  }));
  // A chosen rule needs pairs that measured all of it.
  const had = h.grade.length ? h.metrics.find((m) => h.judged_on.includes(m.metric))?.pairs ?? 0 : h.pairs;
  const ahead = measures.some((m) => m.won > m.lost);
  const behind = measures.some((m) => m.won < m.lost);
  return { state: ahead && behind ? "split" : ahead ? "ahead" : behind ? "behind" : "even", measures, more: Math.max(0, h.enough_pairs - had) };
}

/** Kept on one line: "2–0" must not break at the dash. */
const tally = (won: number, lost: number) => `${won}\u2060–\u2060${lost}`;
/** Measures some pair went one way on. A 0–0 (no layout shift on either side) says nothing. */
const played = (s: MatchScore) => s.measures.filter((m) => m.won + m.lost > 0);

/** "Quirky Inlet leads 2–0 on FCP and LCP", or who leads on which when they disagree. */
export function scoreSentence(s: MatchScore, me: string, other: string): string {
  const leads = (name: string, mine: boolean) => {
    const on = played(s).filter((m) => (mine ? m.won > m.lost : m.lost > m.won))
      .map((m) => ({ label: m.label, score: mine ? tally(m.won, m.lost) : tally(m.lost, m.won) }));
    if (!on.length) return "";
    return on.every((m) => m.score === on[0].score)
      ? `${name} leads ${on[0].score} on ${listed(on.map((m) => m.label))}`
      : `${name} leads ${listed(on.map((m) => `${m.score} on ${m.label}`))}`;
  };
  const even = played(s).filter((m) => m.won === m.lost).map((m) => `${tally(m.won, m.lost)} on ${m.label}`);
  if (s.state === "even") return `Even so far${even.length ? `: ${listed(even)}` : ""}`;
  return [leads(me, true), leads(other, false), even.length ? `even at ${listed(even)}` : ""].filter(Boolean).join("; ");
}

/** "FCP 2–0, LCP 2–0": the pairs won and lost on each measure. */
export const scoreLine = (s: MatchScore) => played(s).map((m) => `${m.label} ${tally(m.won, m.lost)}`).join(", ");

/** What still has to happen, never as a promise: the pairs must also all point one way. */
export const toGo = (s: MatchScore) => (s.more > 0 ? `at least ${s.more} more to decide` : "still too close to decide");
