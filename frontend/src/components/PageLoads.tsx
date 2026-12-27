// The page-load columns of the Profiles table: what each profile measured over the last days,
// compared with SQM off, each row opening to its sites, and what the latest test changed.
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import LinearProgress from "@mui/material/LinearProgress";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import { alpha } from "@mui/material/styles";

import type { LabMatchups, ResultsMeasure, ResultsProfile, ResultsReading, ResultsRunning, ResultsTable, SettingsProfile } from "../api/types";
import { COLORS } from "../theme";
import { scoreLine, scoreOf, toGo, type MatchScore } from "../utils/matchScore";
import type { FieldDef } from "../utils/profileFields";

export const LOAD_PREFIX = "load:";
/** Shown until the reader picks their own columns. */
export const FILL_COLUMNS = ["wait_after_first_paint", "longest_freeze"].map((k) => LOAD_PREFIX + k);
export const LOAD_COLUMNS = [...["first_paint", "largest_paint"].map((k) => LOAD_PREFIX + k), ...FILL_COLUMNS,
  ...["smoothness", "spread", "matches"].map((k) => LOAD_PREFIX + k)];

type Unit = ResultsTable["smoothness_unit"];

const MEASURES: { key: ResultsMeasure; label: string }[] = [
  { key: "first_paint", label: "FCP" },
  { key: "largest_paint", label: "LCP" },
  { key: "wait_after_first_paint", label: "Wait after FCP" },
  { key: "longest_freeze", label: "Longest freeze" },
  { key: "smoothness", label: "Smoothness" },
];

/** Only the PC records how the page fills in. */
const PC_ONLY: ResultsMeasure[] = ["wait_after_first_paint", "longest_freeze"];
const measuresOf = (t: ResultsTable) =>
  MEASURES.filter((m) => (m.key === "smoothness" ? t.smoothness_label : t.source === "desktop" || !PC_ONLY.includes(m.key)));
const isMeasure = (key: string): key is ResultsMeasure => MEASURES.some((m) => m.key === key);
const unitOf = (key: ResultsMeasure, t: ResultsTable): Unit => (key === "smoothness" ? t.smoothness_unit : "ms");

const fmt = (v: number | null, unit: Unit) =>
  v == null ? "—" : unit === "ms" ? `${Math.round(v).toLocaleString()} ms` : v.toFixed(unit === "score" ? 2 : 1);

export const sourceName = (t: ResultsTable) => (t.source === "desktop" ? "the PC" : "the NAS");

/** The columns as ordinary fields, so the picker, sorting and the scatter's axes all have them. */
export function loadFields(t: ResultsTable | null): FieldDef[] {
  if (!t) return [];
  const rows = new Map(t.rows.map((r) => [r.fingerprint, r]));
  const where = t.source === "desktop" ? "PC" : "NAS"; // in every heading: the two are never mixed
  const group = `Page loads on ${sourceName(t)}, last ${t.days} days`;
  const field = (key: string, label: string, unit: string, higherIsBetter: boolean, get: (r: ResultsProfile) => number | null): FieldDef => ({
    key: LOAD_PREFIX + key, label, unit, higherIsBetter, group,
    get: (p: SettingsProfile) => {
      const r = rows.get(p.fingerprint);
      return r ? get(r) : null;
    },
  });
  return [
    ...measuresOf(t).map((m) =>
      field(m.key, `${where} ${m.label}`, unitOf(m.key, t), false, (r) => r.readings[m.key].value)),
    field("spread", `${where} LCP spread`, "ms", false, (r) => r.spread),
    field("matches", `${where} matches won–lost`, "", true, ({ record: x }) => (x.won + x.lost + x.unsettled ? x.won - x.lost : null)),
    field("loads", `${where} page loads`, "", true, (r) => r.loads),
  ];
}

export function loadTip(key: string, t: ResultsTable | null): string {
  if (!t) return "";
  const vs = "The line under it compares this profile with SQM off on the days both were tested. \"Within noise\" means the gap is too small to trust yet.";
  switch (key.slice(LOAD_PREFIX.length)) {
    case "first_paint":
      return `First paint: the median load of each site, averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case "largest_paint":
      return `Main content: the median load of each site, averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case "wait_after_first_paint":
      return `How long the average part of the screen took to fill in after first paint. A steady, quick fill scores low; a freeze or a late burst scores high. Averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case "longest_freeze":
      return `The longest stretch after first paint in which nothing more appeared, up to when the screen was 90% filled. Averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case "smoothness":
      return `What the head-to-heads judge as smoothness for now: ${t.smoothness_label?.toLowerCase()}. Lower is better. ${vs}`;
    case "spread":
      return "How far apart one site's LCP loads usually are (the width of the middle half), averaged over the sites. Lower is steadier.";
    case "matches":
      return t.source === "desktop"
        ? "Back-to-back matches on the test PC, won and lost. Until its match with the profile on top is decided, this shows the pairs won and lost so far on each measure."
        : "Overnight head-to-head matches, won and lost. These are decided on the blended score.";
    default:
      return `Usable page loads in the last ${t.days} days.${t.source === "desktop" ? " Forced tests are included." : ""}`;
  }
}

function vsOffText(r: ResultsReading, unit: Unit): string {
  if (r.value == null) return "";
  if (r.call == null || r.vs_off == null) return "no comparison yet";
  if (r.call === "unclear") return "within noise";
  const word = unit === "ms" ? (r.vs_off < 0 ? "faster" : "slower") : r.vs_off < 0 ? "better" : "worse";
  return `${r.call === "better" ? "▲" : "▼"} ${fmt(Math.abs(r.vs_off), unit)} ${word}`;
}

function Reading({ r, unit, isOff }: { r: ResultsReading; unit: Unit; isOff: boolean }) {
  const color = r.call === "better" ? COLORS.green : r.call === "worse" ? COLORS.red : undefined;
  return (
    <>
      <Typography variant="body2" sx={{ fontWeight: 600, color, whiteSpace: "nowrap" }}>{fmt(r.value, unit)}</Typography>
      <Typography variant="caption" component="div" sx={{ color: color ?? "text.secondary", lineHeight: 1.35, whiteSpace: "nowrap" }}>
        {isOff ? "" : vsOffText(r, unit)}
      </Typography>
    </>
  );
}

/** How many loads, and how many of them someone may have been at the PC for. */
function Loads({ n, forced }: { n: number; forced: number }) {
  return (
    <>
      {n.toLocaleString()}
      {forced > 0 && (
        <Tooltip title="From forced tests and quick checks, when someone may have been using the PC. They count here, but not in matches, and are compared only with SQM off's forced tests.">
          <Typography variant="caption" color="text.secondary" component="div" sx={{ lineHeight: 1.35, whiteSpace: "nowrap" }}>
            {forced === n ? "all" : forced.toLocaleString()} forced
          </Typography>
        </Tooltip>
      )}
    </>
  );
}

const STATE: Record<MatchScore["state"], string> = { ahead: "Ahead so far", behind: "Behind so far", split: "Split so far", even: "Even so far" };

/** Matches won and lost, and how the one that matters is going: the one with the profile on
 * top. An undecided match between two others can't move the top spot, so it isn't counted. */
function Matches({ row, met, best }: { row: ResultsProfile; met: LabMatchups; best: string }) {
  const { won, lost } = row.record;
  const settled = won + lost > 0 ? `${won}–${lost}` : null;
  const open = met.matchups.filter((h) => !h.winner && (h.a === best || h.b === best) && (h.a === row.fingerprint || h.b === row.fingerprint));
  const notes: string[] = [];
  let main = settled;
  if (row.fingerprint === best) {
    if (open.length) notes.push(`${open.length} undecided`);
    main ??= open.length ? "On top" : null;
  } else if (open.length) {
    const s = scoreOf(open[0], row.fingerprint);
    const tradeOff = open[0].outcome === "trade_off";
    const state = tradeOff ? "Split decision" : STATE[s.state];
    if (settled) notes.push(`${state} against the top`);
    main ??= state;
    if (scoreLine(s)) notes.push(scoreLine(s));
    if (!tradeOff) notes.push(toGo(s));
  }
  if (!main) return <>—</>;
  return (
    <>
      <Box component="span" sx={{ whiteSpace: "nowrap" }}>{main}</Box>
      {notes.map((n) => (
        <Typography key={n} variant="caption" color="text.secondary" component="div" sx={{ lineHeight: 1.35, whiteSpace: "nowrap" }}>{n}</Typography>
      ))}
    </>
  );
}

/** One cell of a page-load column. `met` and `best` are the PC's matches and the profile on
 * top, when a PC decides it. */
export function LoadCell({ field, row, table, isOff, met, best }: {
  field: string; row: ResultsProfile | undefined; table: ResultsTable; isOff: boolean; met?: LabMatchups | null; best?: string | null;
}) {
  const key = field.slice(LOAD_PREFIX.length);
  if (!row) return <>—</>;
  if (isMeasure(key)) {
    const r = row.readings[key];
    if (r.value == null && row.sites.length < table.sites.length) {
      return (
        <Tooltip title="An average over fewer sites isn't the same number. Open the row for the sites it has.">
          <Typography variant="caption" color="text.secondary">{row.sites.length} of {table.sites.length} sites</Typography>
        </Tooltip>
      );
    }
    return <Reading r={r} unit={unitOf(key, table)} isOff={isOff} />;
  }
  if (key === "spread") return <>{fmt(row.spread, "ms")}</>;
  if (key === "loads") return <Loads n={row.loads} forced={row.forced_loads} />;
  if (table.source === "desktop" && met && best) return <Matches row={row} met={met} best={best} />;
  const { won, lost, unsettled } = row.record;
  if (won + lost + unsettled === 0) return <>—</>;
  return (
    <>
      {won}–{lost}
      {unsettled > 0 && (
        <Typography variant="caption" color="text.secondary" component="div" sx={{ lineHeight: 1.35, whiteSpace: "nowrap" }}>
          {unsettled} undecided
        </Typography>
      )}
    </>
  );
}

/** What a profile's row opens to: the same measures, site by site. */
export function SitesTable({ row, table, isOff }: { row: ResultsProfile; table: ResultsTable; isOff: boolean }) {
  const measures = measuresOf(table);
  return (
    <Table size="small" sx={{ width: "auto", minWidth: { sm: 560 } }}>
      <TableHead>
        <TableRow>
          <TableCell>Site</TableCell>
          {measures.map((m) => <TableCell key={m.key} align="right">{m.label}</TableCell>)}
          <TableCell align="right">LCP, fastest to slowest</TableCell>
          <TableCell align="right">Loads</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {row.sites.map((s) => (
          <TableRow key={s.site}>
            <TableCell>{s.site}</TableCell>
            {measures.map((m) => (
              <TableCell key={m.key} align="right"><Reading r={s.readings[m.key]} unit={unitOf(m.key, table)} isOff={isOff} /></TableCell>
            ))}
            <TableCell align="right" sx={{ whiteSpace: "nowrap" }}>
              {s.fastest == null ? "—" : `${Math.round(s.fastest).toLocaleString()} to ${fmt(s.slowest, "ms")}`}
            </TableCell>
            <TableCell align="right"><Loads n={s.loads} forced={s.forced_loads} /></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

// ── What a test changed ───────────────────────────────────────────────────────────────

/** The numbers a reader watches, for one profile at one moment. */
export interface Snapshot {
  name: string;
  tests: number;
  rank: number | null;
  values: { label: string; text: string; note?: string }[];
}

export function snapshot(profiles: SettingsProfile[], t: ResultsTable | null): Map<string, Snapshot> {
  const rows = new Map((t?.rows ?? []).map((r) => [r.fingerprint, r]));
  return new Map(
    profiles.map((p) => {
      const r = rows.get(p.fingerprint);
      const values: Snapshot["values"] = t && r ? measuresOf(t).map((m) => ({
        label: `${t.source === "desktop" ? "PC" : "NAS"} ${m.label}`,
        text: fmt(r.readings[m.key].value, unitOf(m.key, t)),
        // A median can jump on one test when a site has slow and fast days; say when it still proves nothing.
        note: r.readings[m.key].call === "unclear" ? "within noise" : undefined,
      })) : [];
      values.push({ label: "Overall", text: p.overall == null ? "—" : p.overall.toFixed(1) });
      if (r) values.push({ label: "Matches", text: `${r.record.won}–${r.record.lost}` });
      return [p.fingerprint, { name: p.name || p.label, tests: p.count + (r?.tests ?? 0), rank: p.primary_rank ?? null, values }];
    }),
  );
}

export interface Change {
  fingerprint: string;
  name: string;
  /** Old and new, for each number that moved as shown on screen. */
  moved: { label: string; from: string; to: string; note?: string }[];
  rank: { from: number; to: number } | null;
  tested: boolean;
}

/** What differs between two snapshots: the profiles that were tested, and any that moved rank. */
export function changes(before: Map<string, Snapshot>, after: Map<string, Snapshot>): Map<string, Change> {
  const out = new Map<string, Change>();
  for (const [fp, now] of after) {
    const was = before.get(fp);
    const tested = !was || was.tests !== now.tests;
    const rank = was?.rank != null && now.rank != null && was.rank !== now.rank ? { from: was.rank, to: now.rank } : null;
    if (!tested && !rank) continue;
    const moved = now.values.flatMap((v) => {
      const from = was?.values.find((x) => x.label === v.label)?.text ?? "—";
      return from === v.text ? [] : [{ label: v.label, from, to: v.text, note: v.note }];
    });
    out.set(fp, { fingerprint: fp, name: now.name, moved: tested ? moved : [], rank, tested });
  }
  return out;
}

export function RankMove({ rank }: { rank: { from: number; to: number } }) {
  const up = rank.to < rank.from;
  return (
    <Tooltip title={`Was ${rank.from} before the latest test`}>
      <Typography variant="caption" component="span" sx={{ fontWeight: 700, whiteSpace: "nowrap", color: up ? COLORS.green : COLORS.red }}>
        {up ? "▲" : "▼"} {Math.abs(rank.from - rank.to)}
      </Typography>
    </Tooltip>
  );
}

export function ChangeText({ change }: { change: Change }) {
  const parts = [
    ...change.moved.map((m) => `${m.label} ${m.from} → ${m.to}${m.note ? ` (${m.note})` : ""}`),
    ...(change.rank ? [`rank ${change.rank.from} → ${change.rank.to}`] : []),
  ];
  return <>{parts.length ? parts.join(", ") : "no number moved"}</>;
}

/** The test in progress, and what the last one did to the table. */
export function LiveStrip({ running, landed, onResort }: { running: ResultsRunning | null; landed: Change[]; onResort: (() => void) | null }) {
  const tested = landed.filter((c) => c.tested);
  if (!running && !tested.length) return null;
  const others = landed.length - tested.length;
  return (
    <Box role="status" sx={{ mt: 1, p: 2, borderRadius: 1, bgcolor: alpha(COLORS.accent, 0.08) }}>
      <Stack spacing={1}>
        {running && (
          <Box>
            <Typography variant="body2">
              <b>Testing now:</b> {running.name ?? "reading the firewall"}, round {Math.min(running.done + 1, running.total)} of {running.total}
              {running.desktop_loads > 0 && `, ${running.desktop_loads} loads in from the test PC`}
            </Typography>
            <LinearProgress variant="determinate" value={(100 * running.done) / running.total} sx={{ borderRadius: 1, mt: 0.5 }} />
          </Box>
        )}
        {tested.map((c) => (
          <Typography key={c.fingerprint} variant="body2">
            <b>Just in:</b> {c.name}. <ChangeText change={c} />.
          </Typography>
        ))}
        {others > 0 && (
          <Typography variant="body2" color="text.secondary">
            {others} other profile{others === 1 ? "" : "s"} moved rank.
          </Typography>
        )}
        {onResort && (
          <Box>
            <Button size="small" onClick={onResort} sx={{ ml: -0.5 }}>Re-sort the table</Button>
            <Typography variant="caption" color="text.secondary" sx={{ ml: 1 }}>Rows keep their places while tests run.</Typography>
          </Box>
        )}
      </Stack>
    </Box>
  );
}
