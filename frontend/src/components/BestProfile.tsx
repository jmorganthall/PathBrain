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
import { scoredOn } from "../utils/matchScore";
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
export type Call = "better" | "worse" | "unclear";
export const GAP_COLOR: Record<Call, string> = { better: "success.main", worse: "error.main", unclear: "text.secondary" };

export interface Gap { size: string; word: string; call: Call }
export interface Match { other: string; pairs: number; result: "won" | "lost" | "even"; gaps: (Gap | null)[] }

const count = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

/** One matchup, told from `best`'s side. */
export function toMatch(h: LabHeadToHead, best: string): Match {
  const side = h.a === best ? "a" : "b";
  const sign = side === "a" ? 1 : -1;
  const gaps = PAINTS.map(({ metric }): Gap | null => {
    const m = h.metrics.find((x) => x.metric === metric);
    if (!m || m.gap_pct == null) return null;
    const pct = m.gap_pct * sign;
    const ms = (m.gap ?? 0) * sign;
    // The percent is what was judged. The two medians can point opposite ways; then show the percent.
    const size = ms * pct > 0 && Math.abs(ms) >= 0.5 ? `${Math.round(Math.abs(ms)).toLocaleString()} ms` : `${Math.abs(pct).toFixed(1)}%`;
    return { size: pct === 0 ? "even" : size, word: pct === 0 ? "" : pct > 0 ? "faster" : "slower", call: pct === 0 ? "unclear" : pct > 0 ? "better" : "worse" };
  });
  const result = !h.leader ? "even" : h.leader === side ? "won" : "lost";
  return { other: h.a === best ? h.b : h.a, pairs: h.pairs, result, gaps };
}

const RESULT: Record<Match["result"], string> = { won: "Ahead", lost: "Behind", even: "Even" };
const RESULT_COLOR: Record<Match["result"], string> = { won: "success.main", lost: "error.main", even: "text.secondary" };

/** "FCP 12 ms faster, LCP 3 ms slower": the winner against the next one. */
function leadWords(behind: Record<string, number>): string {
  return PAINTS.filter((p) => behind[p.metric] !== undefined).map((p) => {
    const ms = behind[p.metric];
    const size = Math.abs(ms) >= 9.5 ? Math.round(Math.abs(ms)).toLocaleString() : Math.abs(ms).toFixed(1);
    return Number(size) === 0 ? `${p.label} the same` : `${p.label} ${size} ms ${ms > 0 ? "faster" : "slower"}`;
  }).join(", ");
}

/** The headline and the sentence under it. */
export function answer(v: VerdictNow, name: string, nameFor: (fp: string) => string): { title: string; why: string } {
  if (!v.fingerprint) return { title: "Your best profile will show here", why: "It appears as soon as a PC has tested two profiles back to back." };
  const title = `${name} is your best profile`;
  if (v.policy !== "lab" || !v.lead) return { title, why: `${v.detail.charAt(0).toUpperCase()}${v.detail.slice(1)}.` };
  const others = v.lead.profiles - 1;
  const words = leadWords(v.lead.behind);
  return {
    title,
    why: `It leads ${nameFor(v.lead.runner_up)}, the next of ${count(others, "other profile")}${words ? `: ${words}` : ""}. That rests on ${count(v.lead.pairs, "comparison")}.${
      v.lead.unmet ? ` It hasn't raced ${v.lead.unmet === others ? (others === 1 ? "it" : "any of them") : v.lead.unmet} head to head yet, and those races come first.` : ""}`,
  };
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
                  <Box component="span" sx={{ color: RESULT_COLOR[m.result] }}>{RESULT[m.result]}</Box>, {count(m.pairs, "pair")}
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
      </Typography>
    </>
  );
}

export default function BestProfile({ verdict, met, nameOf, isOff, running }: Props) {
  const lab = verdict?.policy === "lab";

  const loading = verdict === undefined || (lab && met === undefined);
  const nameFor = (fp: string) => (isOff(fp) ? "SQM off" : met?.names[fp] ?? nameOf(fp) ?? fp.slice(0, 8));
  const best = verdict?.fingerprint ?? null;
  const rows = best && lab && met
    ? met.matchups.filter((h) => h.a === best || h.b === best).map((h) => toMatch(h, best))
        .sort((x, y) => Number(isOff(y.other)) - Number(isOff(x.other)) || y.pairs - x.pairs)
    : [];
  const name = best ? nameFor(best) : "";
  const said = !verdict ? null
    : lab ? answer(verdict, name, nameFor)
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
            {lostToOff && <Typography sx={{ mt: 0.5, color: "warning.main" }}>SQM off is ahead of it back to back.</Typography>}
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
