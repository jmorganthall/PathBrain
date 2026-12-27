// The Dashboard's first block: which profile is best, in one sentence, and beside it what a page
// load takes on it, on the profile the firewall runs and with SQM off. The winner is the
// Verdict's; nothing here works one out.
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Link from "@mui/material/Link";
import Skeleton from "@mui/material/Skeleton";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router-dom";

import type { LabMatchups, OnFirewall, ResultsMeasure, ResultsProfile, ResultsReading, ResultsTable, VerdictNow } from "../../api/types";
import { listed, scoredOn } from "../../utils/matchScore";
import { answer, GAP_COLOR } from "../BestProfile";
import { measured as onPage } from "../PageLoads";
import { SqmOffChip } from "../SqmOff";
import { MEASURES, ROLE_COLOR, rowOf, say, unitOf, type Cast, type Role } from "./shared";

interface Props {
  /** undefined while it is being read, null when it couldn't be. */
  verdict: VerdictNow | null | undefined;
  met: LabMatchups | null | undefined;
  table: ResultsTable | null;
  onFirewall: OnFirewall | null;
  cast: Cast;
  autoApply: boolean | null;
  nameOf: (fingerprint: string) => string;
}

interface Column { role: Role; title: string; row: ResultsProfile | null; name: string }

function Gap({ reading, unit }: { reading: ResultsReading; unit: "ms" | "score" | "count" }) {
  if (reading.vs_off == null || !reading.call) return null;
  const size = unit === "ms" ? `${Math.round(Math.abs(reading.vs_off)).toLocaleString()} ms` : say(Math.abs(reading.vs_off), unit);
  const even = unit === "ms" && Math.abs(reading.vs_off) < 0.5;
  return (
    <Box component="span" sx={{ display: "block", typography: "body2", color: GAP_COLOR[reading.call], fontWeight: reading.call === "unclear" ? 400 : 600 }}>
      {even ? "same" : `${size} ${unit === "ms" ? (reading.vs_off < 0 ? "faster" : "slower") : reading.vs_off < 0 ? "less" : "more"}`}
    </Box>
  );
}

/** A measure as the page shows it. A paint comes from the scale that picks the winner, and so does its gap to SQM off. */
function readingOf(row: ResultsProfile, off: ResultsProfile | null, key: ResultsMeasure, table: ResultsTable): ResultsReading {
  if (key === "smoothness") return row.readings[key];
  const value = onPage(row, key, table), base = off && onPage(off, key, table);
  const gap = value == null || base == null ? null : value - base;
  return { value, vs_off: gap, call: gap === null ? null : gap < 0 ? "better" : gap > 0 ? "worse" : "unclear" };
}

/** What a page load takes: one row per measure, one column per profile the page points at. */
function Measured({ columns, table }: { columns: Column[]; table: ResultsTable }) {
  const measures = MEASURES.filter((m) => m.key !== "smoothness" || table.smoothness_label);
  const off = columns.find((c) => c.role === "off")?.row ?? null;
  const head = { py: 1, pl: 2, fontWeight: 400, textAlign: "right" as const, verticalAlign: "bottom", color: "text.secondary", typography: "body2" };
  const cell = { py: 1.25, pl: 2, textAlign: "right" as const, verticalAlign: "top", borderTop: 1, borderColor: "divider" };
  const gaps = columns.some((c) => c.role !== "off" && c.row && measures.some((m) => readingOf(c.row!, off, m.key, table).call));
  return (
    <Box>
      <Box component="table" sx={{ width: "100%", borderCollapse: "collapse", fontVariantNumeric: "tabular-nums" }}>
        <caption style={{ captionSide: "top", textAlign: "left" }}>
          <Typography component="span" variant="body2" color="text.secondary">
            A typical page load on your PCs
          </Typography>
        </caption>
        <thead>
          <Box component="tr" sx={{ display: { xs: "grid", sm: "table-row" }, gridTemplateColumns: `repeat(${columns.length}, minmax(0, 1fr))`, alignItems: "end" }}>
            <Box component="td" sx={{ display: { xs: "none", sm: "table-cell" } }} />
            {columns.map((c, i) => (
              <Box component="th" scope="col" key={c.role} sx={{ ...head, pl: { xs: i ? 1.5 : 0, sm: 2 } }}>
                {c.role === "off" ? <SqmOffChip /> : (
                  <>
                    <Box component="span" sx={{ display: "block" }}>
                      <Box component="span" aria-hidden sx={{ display: "inline-block", width: 8, height: 8, mr: 0.75, borderRadius: "50%", bgcolor: ROLE_COLOR[c.role] }} />
                      {c.title}
                    </Box>
                    <Box component="span" sx={{ display: "block", color: "text.primary", fontWeight: 600, overflowWrap: "anywhere" }}>{c.name}</Box>
                  </>
                )}
              </Box>
            ))}
          </Box>
        </thead>
        <tbody>
          {measures.map((m) => (
            <Box component="tr" key={m.key} sx={{ display: { xs: "grid", sm: "table-row" }, gridTemplateColumns: `repeat(${columns.length}, minmax(0, 1fr))`, borderTop: { xs: 1, sm: 0 }, borderColor: { xs: "divider" } }}>
              {/* On a phone the measure's name gets a line of its own, so the numbers keep the width. */}
              <Box component="th" scope="row" sx={{ ...cell, pl: 0, pb: { xs: 0, sm: 1.25 }, borderTop: { xs: 0, sm: 1 }, gridColumn: "1 / -1", textAlign: "left", fontWeight: 400, color: "text.secondary", typography: "body2" }}>
                {m.key === "smoothness" ? table.smoothness_label : m.label}
              </Box>
              {columns.map((c, i) => {
                const r = c.row && readingOf(c.row, off, m.key, table);
                return (
                  <Box component="td" key={c.role} sx={{ ...cell, pt: { xs: 0.25, sm: 1.25 }, pl: { xs: i ? 1.5 : 0, sm: 2 }, borderTop: { xs: 0, sm: 1 } }}>
                    <Box component="span" sx={{ typography: "h6", fontWeight: 600, whiteSpace: "nowrap" }}>{say(r?.value, unitOf(m.key, table))}</Box>
                    {r && c.role !== "off" && <Gap reading={r} unit={unitOf(m.key, table)} />}
                  </Box>
                );
              })}
            </Box>
          ))}
        </tbody>
      </Box>
      {columns.some((c) => !c.row) && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          {listed(columns.filter((c) => !c.row).map((c) => c.name))} hasn&apos;t been measured on a PC in that time.
        </Typography>
      )}
      {gaps && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          Corrected for the hour each profile was tested in. Under each number: the gap to SQM off.
        </Typography>
      )}
    </Box>
  );
}

export default function Answer({ verdict, met, table, onFirewall, cast, autoApply, nameOf }: Props) {
  const lab = verdict?.policy === "lab";
  const loading = verdict === undefined || (lab && met === undefined);
  const best = verdict?.fingerprint ?? null;
  const name = best ? nameOf(best) : "";

  const said = !verdict ? null
    : lab ? answer(verdict, name, nameOf)
    : { title: best ? `${name} is your best profile` : "No best profile yet", why: "Decided by the NAS's own head-to-heads, not by your PCs." };

  const columns: Column[] = [];
  if (best) columns.push({ role: "best", title: best === cast.firewall ? "Best, on your firewall" : "Best", row: rowOf(table, best), name });
  if (cast.firewall && cast.firewall !== best && cast.firewall !== cast.off) {
    columns.push({ role: "firewall", title: "On your firewall", row: rowOf(table, cast.firewall), name: nameOf(cast.firewall) });
  }
  if (cast.off) columns.push({ role: "off", title: "SQM off", row: rowOf(table, cast.off), name: "SQM off" });
  const measured = table && columns.some((c) => c.row);

  const record = rowOf(table, best)?.record;
  const lines: string[] = [];
  if (lab && met?.matchups.length) lines.push(`Scored on ${scoredOn(met.matchups[0])}.`);
  if (record && record.won + record.lost + record.unsettled > 0) {
    lines.push(`Its matches: ahead in ${record.won}, behind in ${record.lost}${record.unsettled ? `, level in ${record.unsettled}` : ""}.`);
  }
  if (onFirewall?.testing) lines.push("A test has the firewall right now. Your settings come back when it ends.");
  else if (cast.firewall) {
    lines.push(cast.firewall === best ? "Your firewall is running it." : `Your firewall is running ${cast.firewall === cast.off ? "with SQM off" : nameOf(cast.firewall)}.`);
  }
  if (autoApply !== null) lines.push(autoApply ? "Auto-apply is on: your firewall follows the best profile between tests." : "Auto-apply is off, so nothing changes your firewall for you.");

  return (
    <Card sx={{ mb: 2 }}>
      <CardContent aria-busy={loading}>
        {loading ? (
          <>
            <Skeleton variant="text" sx={{ fontSize: "2rem", maxWidth: 420 }} />
            <Skeleton variant="text" sx={{ maxWidth: 560 }} />
            <Skeleton variant="rounded" height={132} sx={{ mt: 2 }} />
          </>
        ) : !said ? (
          <Typography>Couldn&apos;t read which profile is best. Reload the page to try again.</Typography>
        ) : (
          <Box sx={{ display: "grid", gridTemplateColumns: { xs: "minmax(0, 1fr)", md: measured ? "minmax(0, 5fr) minmax(0, 6fr)" : "minmax(0, 1fr)" }, columnGap: 6, rowGap: 3, alignItems: "start" }}>
            <Box>
              <Typography variant="h4" component="h2" sx={{ textWrap: "balance", overflowWrap: "anywhere", fontSize: { xs: "1.6rem", sm: "2rem" }, lineHeight: 1.15 }}>
                {said.title}
              </Typography>
              <Typography sx={{ mt: 1, maxWidth: "60ch" }}>{said.why}</Typography>
              <Box component="ul" sx={{ m: 0, mt: 1.5, p: 0, listStyle: "none", color: "text.secondary", typography: "body2", maxWidth: "60ch", "& li + li": { mt: 0.5 } }}>
                {lines.map((l) => <li key={l}>{l}</li>)}
              </Box>
              <Link component={RouterLink} to="/settings" variant="body2" sx={{ display: "inline-block", mt: 1.5 }}>
                {best ? "See every match it played" : "See every profile"}
              </Link>
            </Box>
            {measured && table && <Measured columns={columns} table={table} />}
          </Box>
        )}
      </CardContent>
    </Card>
  );
}
