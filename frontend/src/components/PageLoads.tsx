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

import type { ResultsMeasure, ResultsProfile, ResultsReading, ResultsRunning, ResultsTable, SettingsProfile } from "../api/types";
import { COLORS } from "../theme";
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
const PAINTS = ["first_paint", "largest_paint"] as const;
type Paint = (typeof PAINTS)[number];
const isPaint = (key: string): key is Paint => PAINTS.some((p) => p === key);
/** The paint as plainly measured, slow hours and all. */
const RAW = "raw_";
/** On the PC the paints are read off the scale that picks the winner, so the table can't disagree with it. */
export const measured = (r: ResultsProfile, key: ResultsMeasure, t: ResultsTable) =>
  t.source === "desktop" && isPaint(key) ? r.on_scale?.[key] ?? null : r.readings[key].value;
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
  const onPc = t.source === "desktop";
  return [
    ...(onPc ? [field("place", "PC place", "", false, (r) => r.on_scale?.place ?? null)] : []),
    ...measuresOf(t).map((m) =>
      field(m.key, `${where} ${m.label}`, unitOf(m.key, t), false, (r) => measured(r, m.key, t))),
    ...(onPc ? MEASURES.filter((m) => isPaint(m.key)).map((m) =>
      field(RAW + m.key, `${where} ${m.label} as measured`, "ms", false, (r) => r.readings[m.key].value)) : []),
    ...(onPc ? [field("pairs", "PC comparisons", "", true, (r) => r.on_scale?.pairs ?? null)] : []),
    field("spread", `${where} LCP spread`, "ms", false, (r) => r.spread),
    field("matches", `${where} matches won–lost`, "", true, ({ record: x }) => (x.won + x.lost + x.unsettled ? x.won - x.lost : null)),
    field("loads", `${where} page loads`, "", true, (r) => r.loads),
  ];
}

export function loadTip(key: string, t: ResultsTable | null): string {
  if (!t) return "";
  const vs = "The line under it compares this profile with SQM off on the days both were tested. \"Within noise\" means the gap is too small to trust yet.";
  const fair = "Corrected for the hour it was tested in, and trusted more the more it was compared. The winner is picked from these numbers. Lower is better.";
  switch (key.slice(LOAD_PREFIX.length)) {
    case "place":
      return "Its place among all profiles your PC compared back to back. Number 1 is the best profile.";
    case "pairs":
      return "How many back-to-back comparisons its place rests on, quick tests included.";
    case "first_paint":
      if (t.source === "desktop") return `First paint. ${fair}`;
      return `First paint: the median load of each site, averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case "largest_paint":
      if (t.source === "desktop") return `Main content. ${fair}`;
      return `Main content: the median load of each site, averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case RAW + "first_paint":
      return `First paint: the median load of each site, averaged over ${t.sites.length} sites. Lower is better. ${vs}`;
    case RAW + "largest_paint":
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
        ? "Back-to-back matches on the test PC: how many it is ahead in and behind in, by any margin."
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

/** One cell of a page-load column. */
export function LoadCell({ field, row, table, isOff }: {
  field: string; row: ResultsProfile | undefined; table: ResultsTable; isOff: boolean;
}) {
  const key = field.slice(LOAD_PREFIX.length);
  if (!row) return <>—</>;
  if (key === "place") return <b>{row.on_scale?.place ?? "—"}</b>;
  if (key === "pairs") return <>{row.on_scale?.pairs ?? "—"}</>;
  if (table.source === "desktop" && isPaint(key)) {
    return <Typography variant="body2" sx={{ fontWeight: 600, whiteSpace: "nowrap" }}>{fmt(measured(row, key, table), "ms")}</Typography>;
  }
  const plain = key.startsWith(RAW) ? key.slice(RAW.length) : key;
  if (isMeasure(plain)) {
    const r = row.readings[plain];
    if (r.value == null && row.sites.length < table.sites.length) {
      return (
        <Tooltip title="An average over fewer sites isn't the same number. Open the row for the sites it has.">
          <Typography variant="caption" color="text.secondary">{row.sites.length} of {table.sites.length} sites</Typography>
        </Tooltip>
      );
    }
    return <Reading r={r} unit={unitOf(plain, table)} isOff={isOff} />;
  }
  if (key === "spread") return <>{fmt(row.spread, "ms")}</>;
  if (key === "loads") return <Loads n={row.loads} forced={row.forced_loads} />;
  const { won, lost, unsettled } = row.record;
  if (won + lost + unsettled === 0) return <>—</>;
  return (
    <>
      {won}–{lost}
      {unsettled > 0 && (
        <Typography variant="caption" color="text.secondary" component="div" sx={{ lineHeight: 1.35, whiteSpace: "nowrap" }}>
          {unsettled} level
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
        text: fmt(measured(r, m.key, t), unitOf(m.key, t)),
        // A median can jump on one test when a site has slow and fast days; say when it still proves nothing.
        note: measured(r, m.key, t) === r.readings[m.key].value && r.readings[m.key].call === "unclear" ? "within noise" : undefined,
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
