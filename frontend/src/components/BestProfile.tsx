// The answer the standings page opens with: which profile is best, and how it did back to back
// against each profile it met, in milliseconds. The crown is the Verdict's, never worked out here.
import { useState } from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Link from "@mui/material/Link";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router-dom";

import type { LabHeadToHead, LabMatchups, VerdictNow } from "../api/types";
import { listed as list, scoredOn, scoreOf, scoreSentence, toGo, type MatchScore } from "../utils/matchScore";
import { SqmOffChip } from "./SqmOff";

interface Props {
  /** undefined while it is being read, null when it couldn't be. */
  verdict: VerdictNow | null | undefined;
  /** The PC's matches: undefined while they are being read, null when they couldn't be. */
  met: LabMatchups | null | undefined;
  /** What to call a profile the matches don't name, or null when this page doesn't know it. */
  nameOf: (fingerprint: string) => string | null;
  isOff: (fingerprint: string) => boolean;
  /** What the firewall is on, or null when a test has it on something else for now. */
  running: string | null;
}

/** Rows shown before "Show all". */
const FIRST = 4;
const PAINTS = [{ metric: "first_paint", label: "FCP" }, { metric: "largest_paint", label: "LCP" }];
const OTHERS: Record<string, string> = {
  layout_shift: "layout shift", blocking_time: "blocking time", long_task_time: "long task time", long_task_count: "long tasks",
  wait_after_first_paint: "wait after FCP", longest_freeze: "longest freeze",
  time_to_first_byte: "time to first byte", first_paint: "FCP", largest_paint: "LCP",
  first_paint_slowest: "slowest FCP", largest_paint_slowest: "slowest LCP",
};

export type Call = "better" | "worse" | "unclear";
export const GAP_COLOR: Record<Call, string> = { better: "success.main", worse: "error.main", unclear: "text.secondary" };

export interface Gap { size: string; word: string; call: Call }
export interface Match { other: string; pairs: number; result: "won" | "lost" | "split" | "open" | "early"; gaps: (Gap | null)[]; also: string[]; score: MatchScore; enough: number }

const count = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

/** One matchup, told from `best`'s side. */
export function toMatch(h: LabHeadToHead, best: string): Match {
  const side = h.a === best ? "a" : "b";
  const sign = side === "a" ? 1 : -1;
  const callOf = (c: "a" | "b" | "unclear"): Call => (c === "unclear" ? c : c === side ? "better" : "worse");
  const gaps = PAINTS.map(({ metric }): Gap | null => {
    const m = h.metrics.find((x) => x.metric === metric);
    if (!m || m.gap_pct == null) return null;
    const pct = m.gap_pct * sign;
    const ms = (m.gap ?? 0) * sign;
    // The percent is what was judged. The two medians can point opposite ways; then show the percent.
    const size = ms * pct > 0 && Math.abs(ms) >= 0.5 ? `${Math.round(Math.abs(ms)).toLocaleString()} ms` : `${Math.abs(pct).toFixed(1)}%`;
    return { size: pct === 0 ? "even" : size, word: pct === 0 ? "" : pct > 0 ? "faster" : "slower", call: callOf(m.call) };
  });
  // Anything else that was settled decided the match too, so it is said. A chosen grading rule is
  // the only thing judged, so the result already says it.
  const also = h.metrics
    .filter((m) => !h.grade.length && h.judged_on.includes(m.metric) && !PAINTS.some((p) => p.metric === m.metric) && m.call !== "unclear")
    .map((m) => `${callOf(m.call)} ${OTHERS[m.metric] ?? m.metric}`);
  if (h.outcome === "trade_off") {
    // A site it is worse on refuses the win, so name it, unless that measure is already shown as worse overall.
    const overall = new Set(h.metrics.filter((m) => callOf(m.call) === "worse").map((m) => m.metric));
    for (const metric of new Set(h.site_calls.filter((c) => c.better !== side && !overall.has(c.metric)).map((c) => c.metric))) {
      also.push(`worse ${OTHERS[metric] ?? metric} on ${list(h.site_calls.filter((c) => c.better !== side && c.metric === metric).map((c) => c.site))}`);
    }
  }
  const result = h.winner ? (h.winner === side ? "won" : "lost") : h.outcome === "trade_off" ? "split" : h.outcome === "unclear" ? "open" : "early";
  return { other: h.a === best ? h.b : h.a, pairs: h.pairs, result, gaps, also, score: scoreOf(h, best), enough: h.enough_pairs };
}

export const RESULT: Record<Match["result"], string> = { won: "Won", lost: "Lost", split: "Split", open: "Not settled", early: "Too early to call" };
const RESULT_COLOR: Record<Match["result"], string> = { won: "success.main", lost: "error.main", split: "warning.main", open: "text.secondary", early: "text.secondary" };

/** The headline and the sentence under it. */
export function answer(v: VerdictNow, name: string, matches: Match[], met: LabHeadToHead[], nameFor: (fp: string) => string): { title: string; why: string } {
  const by = (r: Match["result"]) => matches.filter((m) => m.result === r).map((m) => nameFor(m.other));
  const won = by("won");
  const beat = won.length > 3 ? `${won.length} profiles` : list(won);
  const open = [...by("open"), ...by("split")];
  if (!v.fingerprint) {
    const early = v.looks_best.map((p) => nameFor(p.fingerprint));
    const why = met.some((h) => h.winner) ? "Some profiles have won a match, but they haven't settled it between them." : "No profile has won a match on your PC.";
    return { title: "No winner yet", why: early.length ? `${why} From early tests, ${list(early)} ${early.length === 1 ? "looks" : "look"} best so far.` : why };
  }
  if (v.source === "lab") return { title: `${name} is your best profile`, why: `It beat ${beat || "every profile it met"} back to back on your PC.` };
  if (v.source === "lab_tie") {
    return {
      title: `${name} is your best profile so far`,
      why: `It beat ${beat || "a profile"}, but ${open.length ? `has no winner yet against ${open.length > 3 ? `${open.length} profiles` : list(open)}.` : "other matches point in a circle: each profile lost to another."}`,
    };
  }
  return { title: `${name} is your best profile`, why: v.detail };
}

function Matches({ rows, best, days, nameFor, isOff }: { rows: Match[]; best: string; days: number; nameFor: (fp: string) => string; isOff: (fp: string) => boolean }) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, FIRST);
  const cell = { py: 1.25, borderTop: 1, borderColor: "divider", verticalAlign: "top" };
  const head = { py: 0.5, fontWeight: 400, color: "text.secondary" };
  return (
    <>
      <Box component="table" sx={{ width: "100%", maxWidth: 720, borderCollapse: "collapse", mt: 2, typography: "body2", fontVariantNumeric: "tabular-nums" }}>
        <thead>
          <tr>
            <Box component="th" scope="col" sx={{ ...head, textAlign: "left" }}>{best} against</Box>
            {PAINTS.map((p) => <Box component="th" scope="col" key={p.metric} sx={{ ...head, pl: 1.5, textAlign: "right" }}>{p.label}</Box>)}
          </tr>
        </thead>
        <tbody>
          {shown.map((m) => (
            <tr key={m.other}>
              <Box component="th" scope="row" sx={{ ...cell, textAlign: "left", fontWeight: 400, overflowWrap: "anywhere" }}>
                {isOff(m.other) ? <SqmOffChip /> : <Box component="span" sx={{ fontWeight: 600 }}>{nameFor(m.other)}</Box>}
                <Box component="span" sx={{ display: "block", mt: 0.25, color: "text.secondary" }}>
                  {m.result === "early" || m.result === "open" ? (
                    <>
                      <Box component="span" sx={{ display: "block", color: "text.primary" }}>{scoreSentence(m.score, best, nameFor(m.other))}</Box>
                      {count(m.pairs, "pair")} so far, {toGo(m.score)}
                    </>
                  ) : (
                    <><Box component="span" sx={{ color: RESULT_COLOR[m.result] }}>{RESULT[m.result]}</Box>, {count(m.pairs, "pair")}</>
                  )}
                  {m.also.length > 0 && <Box component="span" sx={{ display: "block" }}>Also {list(m.also)}</Box>}
                </Box>
              </Box>
              {m.gaps.map((g, i) => (
                <Box component="td" key={PAINTS[i].metric} sx={{ ...cell, pl: 1.5, textAlign: "right", whiteSpace: "nowrap", color: GAP_COLOR[g?.call ?? "unclear"], fontWeight: g && g.call !== "unclear" ? 600 : 400 }}>
                  {g?.size ?? "none"}{" "}
                  <Box component="span" sx={{ display: { xs: "block", sm: "inline" } }}>{g?.word}</Box>
                </Box>
              ))}
            </tr>
          ))}
        </tbody>
      </Box>
      {rows.length > FIRST && (
        <Button size="small" sx={{ ml: -0.5 }} aria-expanded={all} onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${rows.length}`}</Button>
      )}
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
        {days ? `Last ${count(days, "day")}` : "All pairs so far"}. A pair is both profiles tested back to back.
        {rows.some((m) => m.gaps.some((g) => g?.call === "unclear")) && " A gray gap isn't settled yet."}
      </Typography>
    </>
  );
}

export default function BestProfile({ verdict, met, nameOf, isOff, running }: Props) {
  const lab = verdict?.policy === "lab";

  const loading = verdict === undefined || (lab && met === undefined);
  const nameFor = (fp: string) => (isOff(fp) ? "SQM off" : met?.names[fp] ?? nameOf(fp) ?? fp.slice(0, 8));
  const best = verdict?.fingerprint ?? null;
  // With no winner yet, the matches shown are the leading favorite's.
  const told = best ?? verdict?.looks_best[0]?.fingerprint ?? null;
  const rows = told && lab && met
    ? met.matchups.filter((h) => h.a === told || h.b === told).map((h) => toMatch(h, told))
        .sort((x, y) => Number(isOff(y.other)) - Number(isOff(x.other)) || y.pairs - x.pairs)
    : [];
  const name = told ? nameFor(told) : "";
  const said = !verdict ? null
    : lab ? answer(verdict, name, rows, met?.matchups ?? [], nameFor)
    : { title: best ? `${name} is your best profile` : "No best profile yet", why: "Decided by the NAS's own head-to-heads." };
  const known = !!running && (isOff(running) || !!met?.names[running] || nameOf(running) !== null);
  const lostToOff = rows.some((m) => isOff(m.other) && m.result === "lost");

  return (
    <Card sx={{ mb: 2 }}>
      <CardContent sx={{ minHeight: 120 }} aria-busy={loading}>
        {loading ? (
          <Typography color="text.secondary">Reading the head-to-head results…</Typography>
        ) : !said ? (
          <Typography>Couldn&apos;t read which profile is best. Reload the page to try again.</Typography>
        ) : (
          <>
            <Typography variant="h5" component="h2" sx={{ textWrap: "balance", overflowWrap: "anywhere" }}>{said.title}</Typography>
            <Typography sx={{ mt: 0.5 }}>{said.why}</Typography>
            {lab && !!met?.matchups.length && (
              <Typography color="text.secondary" sx={{ mt: 0.5 }}>
                Scored on {scoredOn(met.matchups[0])}. Make another rule official below and the same stored pairs are scored again.
              </Typography>
            )}
            {lostToOff && <Typography sx={{ mt: 0.5, color: "warning.main" }}>SQM off beat it.</Typography>}
            {running && (
              <Typography color="text.secondary" sx={{ mt: 0.5 }}>
                {running === best ? "Your firewall is running it." : `Your firewall is running ${known ? nameFor(running) : "settings that aren't in the table below"}.`}
              </Typography>
            )}
            {met === null && lab && <Typography color="text.secondary" sx={{ mt: 1 }}>Couldn&apos;t read its matches. Reload the page to try again.</Typography>}
            {rows.length > 0 && met && <Matches rows={rows} best={name} days={met.days} nameFor={nameFor} isOff={isOff} />}
            <Link component={RouterLink} to="/duels" variant="body2" sx={{ display: "inline-block", mt: 1.5 }}>See who is tested next</Link>
          </>
        )}
      </CardContent>
    </Card>
  );
}
