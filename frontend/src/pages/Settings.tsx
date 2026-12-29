import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useNavigate, Link as RouterLink } from "react-router-dom";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Badge from "@mui/material/Badge";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Checkbox from "@mui/material/Checkbox";
import Chip from "@mui/material/Chip";
import CircularProgress from "@mui/material/CircularProgress";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import FormControl from "@mui/material/FormControl";
import FormControlLabel from "@mui/material/FormControlLabel";
import InputLabel from "@mui/material/InputLabel";
import ListItemIcon from "@mui/material/ListItemIcon";
import ListSubheader from "@mui/material/ListSubheader";
import ListItemText from "@mui/material/ListItemText";
import Menu from "@mui/material/Menu";
import Popover from "@mui/material/Popover";
import MenuItem from "@mui/material/MenuItem";
import Select from "@mui/material/Select";
import TextField from "@mui/material/TextField";
import Switch from "@mui/material/Switch";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TablePagination from "@mui/material/TablePagination";
import TableRow from "@mui/material/TableRow";
import TableSortLabel from "@mui/material/TableSortLabel";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import { useFrozen } from "../hooks/useFrozen";
import { describePlacement, useQueuedAction } from "../hooks/useQueuedAction";
import type {
  ChallengerRace,
  CrownHeirs,
  MetricSaturation,
  OutlierSummary,
  ProfileOutlier,
  SettingsProfilesResponse,
  MetricThreshold,
  ProfileDiff,
  ProfileFieldChange,
  ProfileRefresh,
  ProfileRefreshPreview,
  ProfileTest,
  SeededField,
  SettingsDiagnostics,
  SettingsImpact,
  SettingsProfile,
  LabMatchups,
  VerdictNow,
} from "../api/types";
import Loading from "../components/Loading";
import EmptyState from "../components/EmptyState";
import ProfileQuadrant from "../components/ProfileQuadrant";
import { useTestSpread } from "../components/TestShapes";
import ApplyConfirmDialog, { type ApplyConfirm } from "../components/ApplyConfirmDialog";
import { Blurb, FoldCard, HelpTip } from "../components/Explain";
import HeadToHeadRanking from "../components/HeadToHeadRanking";
import BestProfile from "../components/BestProfile";
import OldScoreNotes from "../components/OldScoreNotes";
import { usePcDecides } from "../hooks/usePcDecides";
import PageHeader from "../components/PageHeader";
import {
  changes, ChangeText, FILL_COLUMNS, LiveStrip, LOAD_COLUMNS, LOAD_PREFIX, LoadCell, loadFields, loadTip, RankMove, SitesTable,
  snapshot, sourceName, type Change,
} from "../components/PageLoads";
import { PooledVsOff, SQM_OFF_COLOR, SqmOffChip } from "../components/SqmOff";
import { useLiveResults } from "../hooks/useLiveResults";
import { COLORS } from "../theme";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import IconButton from "@mui/material/IconButton";
import { alpha } from "@mui/material/styles";
import InsightsIcon from "@mui/icons-material/Insights";
import PublishIcon from "@mui/icons-material/Publish";
import RestorePageIcon from "@mui/icons-material/Restore";
import MergeIcon from "@mui/icons-material/CallMerge";
import ScienceIcon from "@mui/icons-material/Science";
import FilterListIcon from "@mui/icons-material/FilterList";
import ViewColumnIcon from "@mui/icons-material/ViewColumn";
import CheckIcon from "@mui/icons-material/Check";
import { fmtDateTime, fmtDuration } from "../utils/format";
import { useMetricMeta } from "../utils/metrics";
import type { ProfileField, ResultsSource } from "../api/types";
import { buildFields, fmtFieldValue as fmtNumField, profileValue } from "../utils/profileFields";
import type { FieldDef } from "../utils/profileFields";
import { scoredOn } from "../utils/matchScore";
import { withPcOnly } from "../utils/pcProfiles";
import { rankByMetric, rankColor } from "../utils/ranking";


export function ImpactBanner({ impact }: { impact: SettingsImpact }) {
  if (!impact.changed || impact.delta_pct == null) return null;
  const improved = (impact.delta_abs ?? 0) >= 0;
  const arrow = improved ? "▲" : "▼";
  const collecting = impact.enough_data === false;
  const severity = collecting ? "info" : !impact.significant ? "info" : improved ? "success" : "warning";
  const iBefore = impact.before?.iterations ?? 0;
  const iAfter = impact.after?.iterations ?? 0;
  const need = impact.min_iterations ?? 15;
  return (
    <Alert severity={severity} icon={<InsightsIcon />} sx={{ mb: 2 }}>
      <Typography variant="body2">
        Since the settings changed{impact.changed_at ? ` (${fmtDateTime(impact.changed_at)})` : ""},
        median Overall moved <b>{arrow} {Math.abs(impact.delta_pct)}%</b> (
        {impact.before?.median} → {impact.after?.median}).{" "}
        {collecting
          ? `Collecting data before calling it — ${iBefore}/${iAfter} iterations (need ${need} each).`
          : impact.significant
            ? "This exceeds your significance threshold."
            : `Below the ${impact.threshold_pct}% significance threshold.`}
      </Typography>
      {/* Names lead: two full settings summaries are four wrapped lines on a phone and still
          don't say which profiles they are. The summaries stay underneath, dimmer. */}
      <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
        <b>{impact.before?.name ?? impact.before?.label}</b> →{" "}
        <b>{impact.after?.name ?? impact.after?.label}</b>
      </Typography>
      {(impact.before?.name || impact.after?.name) && (
        <Typography variant="caption" color="text.disabled" sx={{ display: "block" }}>
          {impact.before?.label} → {impact.after?.label}
        </Typography>
      )}
    </Alert>
  );
}

function fmtFieldValue(v: string | number | boolean | null): string {
  if (v == null) return "—";
  if (typeof v === "boolean") return v ? "on" : "off";
  return String(v);
}

const INFRA_LABELS: Record<string, string> = {
  dns: "DNS",
  tcp: "TCP",
  tls: "TLS",
  jitter: "jitter",
  packet_loss: "loss",
};

function completionSummary(p: SettingsProfile): string {
  const parts = Object.entries(p.completion_metrics).map(
    ([k, v]) => `${INFRA_LABELS[k] ?? k} ${v.median}${k === "packet_loss" ? "%" : "ms"}`
  );
  return parts.length ? parts.join(" · ") : "no completion metrics captured";
}

// "Wins above the weather": this profile's per-run Overall vs the median of OTHER profiles'
// runs measured under the same weather severity (conditions read from each run's own probe
// instruments — DNS/TCP/TLS/latency — not the clock). Positive = it delivers more than the
// field does in the same conditions. Flag-and-steer only; the crown stays raw.
function VsWeatherCell({
  rel,
  confident,
}: {
  rel: SettingsProfile["weather_relative"];
  confident: boolean;
}) {
  if (!rel) {
    return (
      <Typography component="span" variant="caption" color="text.secondary">
        —
      </Typography>
    );
  }
  const d = rel.delta_median;
  const neutral = Math.abs(d) < 0.5;
  const color = neutral ? "text.secondary" : d > 0 ? "success.main" : "error.main";
  const arrow = neutral ? "" : d > 0 ? "▲ " : "▼ ";
  return (
    <Tooltip
      arrow
      title={`Median Overall minus what OTHER profiles deliver under the same measured weather (severity-banded by each run's own DNS/TCP/TLS/latency readings), over ${rel.count} run${
        rel.count === 1 ? "" : "s"
      } (IQR ${rel.p25} to ${rel.p75}; ${Math.round((rel.coverage ?? 0) * 100)}% of runs had a cohort). Positive = beats the field in like conditions — informational; the crown still ranks raw measurements.`}
    >
      <Typography
        component="span"
        sx={{ color, fontWeight: 700, opacity: confident ? 1 : 0.6, cursor: "help" }}
      >
        {arrow}
        {d > 0 ? "+" : ""}
        {d}
      </Typography>
    </Tooltip>
  );
}

// "% vs SQM off": how far this profile's Overall beats (green) or trails (red) the honest
// unshaped baseline. Derived from the same Overall the crown ranks on, so it moves with the
// methodology. The baseline profile itself is labelled "baseline"; "—" when no SQM-off test
// has run yet (or the profile has no Overall).
function PctVsSqmOffCell({
  pct,
  isSqmOff,
  confident,
}: {
  pct: number | null;
  isSqmOff: boolean;
  confident: boolean;
}) {
  if (isSqmOff) {
    return (
      <Tooltip arrow title="Every other profile’s “% vs SQM off” is measured against this one.">
        <Typography component="span" variant="caption" color="text.secondary" sx={{ cursor: "help" }}>
          baseline
        </Typography>
      </Tooltip>
    );
  }
  if (pct == null) {
    return (
      <Typography component="span" variant="caption" color="text.secondary">
        —
      </Typography>
    );
  }
  const neutral = Math.abs(pct) < 0.5;
  const color = neutral ? "text.secondary" : pct > 0 ? "success.main" : "error.main";
  const arrow = neutral ? "" : pct > 0 ? "▲ " : "▼ ";
  return (
    <Tooltip
      arrow
      title="Percent improvement of this profile's Overall over running with SQM off. Positive (green) = shaping helps; negative (red) = this profile is worse than turning SQM off. Computed from the methodology's Overall, so it re-derives when the methodology changes."
    >
      <Typography
        component="span"
        sx={{ color, fontWeight: 700, opacity: confident ? 1 : 0.6, cursor: "help" }}
      >
        {arrow}
        {pct > 0 ? "+" : ""}
        {pct}%
      </Typography>
    </Tooltip>
  );
}

function dirArrow(d: ProfileFieldChange["direction"]): string {
  return d === "higher" ? "↑" : d === "lower" ? "↓" : "≠";
}

// "Higher/lower" is a neutral, numeric fact (the score chip carries good/bad).
function dirColor(d: ProfileFieldChange["direction"]): string {
  return d === "changed" ? "text.secondary" : "info.main";
}

// At-a-glance "what the best profile changed" vs the next-ranked one, with the
// resulting Overall delta — the seed for experiment suggestions. Overall is the headline;
// the Completion delta is an opt-in diagnostic (shown only when `showCompletion`).
export function ProfileDiffCard({
  diff,
  showCompletion,
}: {
  diff: ProfileDiff;
  showCompletion: boolean;
}) {
  const improved = (diff.delta_abs ?? 0) >= 0;
  const distinctPipes = new Set(diff.changes.map((c) => c.pipe)).size;
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 0.5 }}>
          <Typography variant="subtitle1">What the best profile changed</Typography>
          {diff.delta_abs != null && (
            <Chip
              size="small"
              color={improved ? "success" : "warning"}
              label={`Overall ${improved ? "▲" : "▼"} ${diff.delta_abs >= 0 ? "+" : ""}${diff.delta_abs}${
                diff.delta_pct != null
                  ? ` (${diff.delta_pct >= 0 ? "+" : ""}${diff.delta_pct}%)`
                  : ""
              }`}
            />
          )}
          {diff.relative_delta != null && (
            <Tooltip
              arrow
              title="Overall gap once each profile's day×hour environment is removed. If this differs from the raw delta, the two profiles were sampled at different times — and this is the fairer number."
            >
              <Chip
                size="small"
                variant="outlined"
                color={diff.relative_delta >= 0 ? "success" : "warning"}
                label={`time-adj ${diff.relative_delta >= 0 ? "▲ +" : "▼ "}${diff.relative_delta}`}
              />
            </Tooltip>
          )}
          {showCompletion && diff.completion_delta != null && (
            <Typography variant="caption" color="text.secondary">
              completion {diff.completion_delta >= 0 ? "▲ +" : "▼ "}
              {diff.completion_delta}
            </Typography>
          )}
        </Stack>
        {/* The names carry the sentence; the two settings summaries used to sit inline in
            parentheses, which on a phone is four lines of "q4814 t3ms i60ms ecn" between the
            two profiles being compared — and the field-by-field diff right below says
            everything those summaries did, better. They stay as the hover. */}
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
          Best profile <b title={diff.best.label}>{diff.best.name || diff.best.label}</b> vs
          next‑best{" "}
          <b title={diff.comparison.label}>{diff.comparison.name || diff.comparison.label}</b>.
          Shaper fields that differ — candidates to push further in experiments.
        </Typography>
        {diff.changes.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No shaper fields differ between these two profiles — the score gap is from other factors
            or noise.
          </Typography>
        ) : (
          <Stack spacing={1}>
            {diff.changes.map((c, i) => (
              <Box key={i} sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                <Typography variant="body2" sx={{ minWidth: 150, fontWeight: 600 }}>
                  {c.field_label}
                </Typography>
                <Chip size="small" variant="outlined" label={fmtFieldValue(c.from_value)} />
                <Typography component="span" sx={{ color: "text.secondary" }}>
                  →
                </Typography>
                <Chip size="small" color="primary" variant="outlined" label={fmtFieldValue(c.to_value)} />
                <Typography
                  component="span"
                  variant="caption"
                  sx={{ color: dirColor(c.direction), fontWeight: 700 }}
                >
                  {dirArrow(c.direction)} {c.direction}
                </Typography>
                {distinctPipes > 1 && !c.pipe.startsWith("pipe") && (
                  <Typography component="span" variant="caption" color="text.secondary">
                    {c.pipe}
                  </Typography>
                )}
              </Box>
            ))}
          </Stack>
        )}
      </CardContent>
    </Card>
  );
}

// Columns the Profiles table can be sorted by. Built-in column keys plus any dynamic
// field key (overall / axis score / metric), resolved via profileValue. Numbers
// compare numerically, label/last_seen as strings; nulls always sort last.
type SortKey = string;

type SortDir = "asc" | "desc";

function sortValue(p: SettingsProfile, key: SortKey): number | string | null {
  switch (key) {
    case "label":
      return (p.name || p.label).toLowerCase();
    case "median":
      return p.median;
    case "speed":
      return p.speed?.median ?? null;
    case "relative_overall":
      return p.relative_overall?.delta_median ?? null;
    case "weather_relative":
      return p.weather_relative?.delta_median ?? null;
    case "overall_recent":
      return p.overall_recent ?? null;
    case "overall_shrunk":
      return p.overall_shrunk ?? null;
    case "overall_host_adjusted":
      return p.overall_host_adjusted ?? null;
    case "pct_vs_sqm_off":
      return p.pct_vs_sqm_off ?? null;
    case "p25":
      return p.p25;
    case "overall_p25":
      return p.overall_p25 ?? null;
    case "min":
      return p.min;
    case "completion":
      return p.completion?.median ?? null;
    case "last_seen":
      return p.last_seen;
    case "primary":
      // The field's primary ordering, resolved server-side (ring first, pooled seeding the
      // unrated). 1 = best, unlike every other column here — see the default sort direction.
      return p.primary_rank ?? null;
  }
  // Dynamic keys: overall, axis scores, run stats, and any metric.
  return profileValue(p, key);
}

function compareProfiles(
  a: SettingsProfile, b: SettingsProfile, key: SortKey, order: SortDir, field: FieldDef | undefined,
): number {
  const own = key.startsWith(LOAD_PREFIX); // a page-load column reads its own table, not the profile
  const va = own ? field?.get(a) ?? null : sortValue(a, key);
  const vb = own ? field?.get(b) ?? null : sortValue(b, key);
  if (va == null && vb == null) return 0;
  if (va == null) return 1; // nulls last
  if (vb == null) return -1;
  const cmp =
    typeof va === "string" && typeof vb === "string" ? va.localeCompare(vb) : (va as number) - (vb as number);
  return order === "asc" ? cmp : -cmp;
}

function SortHeader({
  id,
  label,
  align,
  orderBy,
  order,
  onSort,
  tip,
}: {
  id: SortKey;
  label: ReactNode;
  align?: "right";
  orderBy: SortKey;
  order: SortDir;
  onSort: (key: SortKey) => void;
  tip?: ReactNode;  // hover explanation of what this column measures
}) {
  const active = orderBy === id;
  const sortLabel = (
    <TableSortLabel active={active} direction={active ? order : "asc"} onClick={() => onSort(id)}>
      {label}
    </TableSortLabel>
  );
  return (
    <TableCell align={align} sortDirection={active ? order : false}>
      {tip ? (
        <Tooltip title={tip} arrow enterDelay={300}>
          <span>{sortLabel}</span>
        </Tooltip>
      ) : (
        sortLabel
      )}
    </TableCell>
  );
}

// Numeric fields that already have a dedicated fixed column, so they're excluded
// from the optional column-selector menu (no duplicate columns).
const FIXED_COLUMN_KEYS = new Set([
  "overall",
  "responsiveness",
  "speed",
  "smoothness",
  "iterations",
  "count",
  "overall_recent",
  "overall_shrunk",
  "overall_host_adjusted",
  "weather_relative",
  "pct_vs_sqm_off",
]);

// Hover explanations for the fixed (non-metric) profile-table columns, so each header says what
// it measures. Crown-metric + user-added columns get their tips from the metric catalog instead.
const COLUMN_TIPS: Record<string, string> = {
  label:
    "The firewall shaper profile — its distinguishing SQM settings. Runs with identical settings group into one profile.",
  count: "Number of completed benchmark runs on this profile.",
  iterations:
    "Total benchmark iterations across all runs — the unit of confidence. A profile becomes 'confident' once it reaches the minimum iterations; more iterations = more trustworthy.",
  overall_recent:
    "Overall recomputed over only this profile's most recent iterations (default 100). A big gap from Overall means its present differs from its record. Informational only.",
  overall:
    "The headline score, combining the crown metrics. Shown as a standing (1 = best); the highest Overall among confident profiles is crowned.",
  overall_shrunk:
    "The Overall shrunk toward the field's centre by exactly as much as this profile's own noise warrants. A well-measured profile does not move; a one-run profile reading far above the pack is mostly the lucky run, and this is what it probably is. Display only — the crown ranks on the raw Overall.",
  overall_host_adjusted:
    "The Overall with the measuring machine's own speed priced out: each run's Overall less what the host's context setup / close / timing reads / render cost on that run, by the β the duel ring fitted on same-profile legs, against the field's typical machine. A profile measured through the host's slow window reads higher here; one measured on a quick machine reads lower. Display only — the crown ranks on the raw Overall; a disagreement is a case for a race.",
  weather_relative:
    "This profile's Overall vs what other profiles deliver under the same measured conditions. Positive = beats the field in like weather. Informational only.",
  weather_severity:
    "Median severity of the conditions this profile was measured under (0–100, higher = harsher). A profile only ever measured in bad weather deserves a re-measure, not a bad rank.",
  pct_vs_sqm_off:
    "How much better this profile's Overall is than the honest unshaped baseline (the best measured 'SQM off' profile). Green = shaping helps; red = worse than turning SQM off. Needs a Baseline (SQM off) test to populate.",
  overall_p25:
    "The p25–p75 spread of this profile's per-run Overall — how steady the felt experience is run-to-run. A tight band means reliable; a wide band means noisy.",
  min: "The best and worst single-run Smoothness scores observed for this profile. Smoothness is one axis; the Overall ranks.",
  completion:
    "Secondary Completion score from the raw connection probes (DNS/TCP/TLS/jitter/loss). A diagnostic only — it doesn't decide ranking and can move opposite to the headline.",
  last_seen: "When this profile was most recently benchmarked.",
};

// Group a field list by its `group` for the axis-picker / column menus.
function groupFields(fields: FieldDef[]): { name: string; items: FieldDef[] }[] {
  const groups: { name: string; items: FieldDef[] }[] = [];
  for (const f of fields) {
    let g = groups.find((x) => x.name === f.group);
    if (!g) {
      g = { name: f.group, items: [] };
      groups.push(g);
    }
    g.items.push(f);
  }
  return groups;
}

// A grouped dropdown for picking which numeric field a chart axis plots.
function AxisSelect({
  label,
  value,
  fields,
  onChange,
}: {
  label: string;
  value: string;
  fields: FieldDef[];
  onChange: (key: string) => void;
}) {
  return (
    <FormControl size="small" sx={{ minWidth: 170 }}>
      <InputLabel>{label}</InputLabel>
      <Select label={label} value={value} onChange={(e) => onChange(e.target.value)}>
        {groupFields(fields).flatMap((g) => [
          <ListSubheader key={`h-${g.name}`}>{g.name}</ListSubheader>,
          ...g.items.map((f) => (
            <MenuItem key={f.key} value={f.key}>
              {f.label}
            </MenuItem>
          )),
        ])}
      </Select>
    </FormControl>
  );
}

const HEIR_REASON_LABEL: Record<string, string> = {
  "limited-data": "limited data",
  stale: "stale — not re-run recently",
  untested: "untested",
};

// "Heirs to the crown": the profiles the crown *excludes* (under the iteration minimum, or
// confident-but-stale) whose optimistic ceiling could still overtake it. Ranked by ceiling-
// above-crown. Turns the crown from a static trophy into a "here's where to look next" — run
// these and one may dethrone it. The whole pool is also the "N could beat your crown" signal.
function HeirsCard({
  heirs,
  onRace,
  raceDisabled,
}: {
  heirs: CrownHeirs;
  onRace: () => void;
  raceDisabled: boolean;
}) {
  const items = heirs.items;
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          justifyContent="space-between"
          alignItems={{ xs: "flex-start", sm: "center" }}
          spacing={1}
          sx={{ mb: 1 }}
        >
          <Box>
            <Typography variant="h6">Could still beat the best</Typography>
            <Typography variant="caption" color="text.secondary">
              {heirs.total} under-measured profile{heirs.total === 1 ? "" : "s"} whose best case clears the best Overall
              {heirs.crown_overall != null ? ` (${heirs.crown_overall.toFixed(1)})` : ""}.
              <HelpTip title="Profiles with too little data, or none recently, whose optimistic ceiling clears the best profile's Overall — biggest threat first. Racing them settles it." />
            </Typography>
          </Box>
          <Tooltip title="Adaptively measure these limited-data / stale profiles against the crown, one iteration at a time.">
            <span>
              <Button size="small" variant="outlined" onClick={onRace} disabled={raceDisabled}>
                Race them
              </Button>
            </span>
          </Tooltip>
        </Stack>
        <Stack divider={<Box sx={{ borderBottom: 1, borderColor: "divider" }} />} spacing={1}>
          {items.map((h) => (
            <Stack
              key={h.fingerprint}
              // Stacks on a phone: as a fixed row the non-shrinking ceiling column took its
              // full width first ("upside unknown · 80.4 under the previous methodology")
              // and the name wrapped one syllable per line.
              direction={{ xs: "column", sm: "row" }}
              justifyContent="space-between"
              alignItems={{ xs: "stretch", sm: "center" }}
              spacing={1}
            >
              <Box sx={{ minWidth: 0, flex: 1 }}>
                <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: "break-word" }}>
                  {h.name || h.label}
                </Typography>
                {h.name && (
                  <Typography variant="caption" color="text.secondary" sx={{ wordBreak: "break-word" }}>
                    {h.label}
                  </Typography>
                )}
                <Stack direction="row" spacing={0.5} alignItems="center" sx={{ mt: 0.5 }} flexWrap="wrap">
                  <Chip size="small" variant="outlined" label={HEIR_REASON_LABEL[h.reason] ?? h.reason} />
                  <Typography variant="caption" color="text.secondary">
                    {h.iterations_to_min > 0
                      ? `${h.iterations_to_min} iteration${h.iterations_to_min === 1 ? "" : "s"} to confidence`
                      : "ready to re-measure"}
                  </Typography>
                </Stack>
              </Box>
              <Box sx={{ textAlign: { xs: "left", sm: "right" }, minWidth: 0, flexShrink: { sm: 0 }, maxWidth: { sm: "55%" } }}>
                <Typography variant="body2" sx={{ fontWeight: 700, color: "success.main" }}>
                  {h.optimistic != null ? `ceiling ${h.optimistic.toFixed(1)}` : "ceiling —"}
                </Typography>
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  {h.margin != null ? `+${h.margin.toFixed(1)} over the best` : "upside unknown"}
                  {h.overall != null ? ` · now ${h.overall.toFixed(1)}` : ""}
                  {h.overall == null && h.prior_overall != null
                    ? ` · ${h.prior_overall.toFixed(1)} under the previous methodology`
                    : ""}
                </Typography>
              </Box>
            </Stack>
          ))}
        </Stack>
        {heirs.total > items.length && (
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
            +{heirs.total - items.length} more contender{heirs.total - items.length === 1 ? "" : "s"} not shown.
          </Typography>
        )}
      </CardContent>
    </Card>
  );
}

/** "PC matches won–lost" where every column is from the PC. */
const shortLabel = (label: string) => { const s = label.replace(/^PC /, ""); return s.charAt(0).toUpperCase() + s.slice(1); };
const LOADS_KEY = `${LOAD_PREFIX}loads`;
const PLACE_KEY = `${LOAD_PREFIX}place`;
const NO_TIES = new Set<string>();

export default function Settings() {
  const { frozen } = useFrozen();
  const navigate = useNavigate();
  const [nasProfiles, setProfiles] = useState<SettingsProfile[] | null>(null);
  const [bestDiff, setBestDiff] = useState<ProfileDiff | null>(null);
  const [impact, setImpact] = useState<SettingsImpact | null>(null);
  const [diag, setDiag] = useState<SettingsDiagnostics | null>(null);
  // Total iterations a profile needs before it's "confident" (the unit of signal).
  const [minIterations, setMinIterations] = useState(15);
  // Completion (infra) is a secondary diagnostic — hidden by default so the Overall is
  // unmistakably the headline. Opt in via the toggle on the Profiles card, which only
  // appears when some profile has Completion data (runs skip the probes by default).
  const [showCompletion, setShowCompletion] = useState(false);
  // Default to runs scored under the current methodology so legacy data — scored off a
  // thinner metric set, reading high — doesn't skew things.
  const [completeOnly, setCompleteOnly] = useState(true);
  // Completion comes from the raw connection probes, which runs skip by default; offer its
  // column only when some profile actually carries it.
  const hasCompletion = (nasProfiles ?? []).some((p) => p.completion != null);
  // Hide "dead weight" profiles that rank worse than running with SQM off: if a shaper
  // profile can't even beat the unshaped link, it's not worth looking at. On by default;
  // only has an effect once a baseline "SQM off" profile has been measured.
  const [hideBelowPicked, setHideBelowBaseline] = useState<boolean | null>(null);
  // Outliers: profiles far outside the field on a crown metric / the Overall (server-flagged,
  // robust z over profile medians). Hiding is a VIEW choice (let the scatter fit the pack);
  // re-running is an EVIDENCE choice (is the reading real?). Both read the same flag.
  const [outliers, setOutliers] = useState<OutlierSummary | null>(null);
  const [hideOutliers, setHideOutliers] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  // The shared "add a job" policy: when the pipeline is busy this asks whether to queue,
  // and either way reports which happened in the same words as every other page.
  const queue = useQueuedAction(setToast);
  // Apply-this-profile flow: which row is loading its preview, the pending
  // confirmation, and whether a write is in flight.
  const [previewFp, setPreviewFp] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<ApplyConfirm | null>(null);
  const [applying, setApplying] = useState(false);
  // Whether to benchmark the profile right after applying it (default on).
  const [applyRunBenchmark, setApplyRunBenchmark] = useState(true);
  // "Test this profile" flow: the pending confirmation (a limited-data profile + the
  // exact firewall diff that would be written) and the in-progress test status.
  const [testConfirm, setTestConfirm] = useState<ApplyConfirm | null>(null);
  const [testPreviewFp, setTestPreviewFp] = useState<string | null>(null);
  // "How many iterations?" for the test dialog — raw text so it can be cleared while
  // typing. Pre-filled with the top-up to the confidence minimum (or 5 for a profile
  // that is already confident, where the test is a re-measurement rather than a top-up).
  const [testIterationsText, setTestIterationsText] = useState("5");
  const [testTargetIterations, setTestTargetIterations] = useState(0);
  const [activeTest, setActiveTest] = useState<ProfileTest | null>(null);
  // The crowned "best" profile (closest to the top-right corner) + the selectable
  // numeric fields, both from the server.
  // The crown as the Verdict names it (the profile Auto-apply follows), and why. Every
  // crown mark on this page reads it; the per-metric #1s are "fastest on this metric".
  // undefined while it is being read, null when it couldn't be.
  const [verdict, setVerdict] = useState<VerdictNow | null | undefined>(undefined);
  const bestFingerprint = verdict?.fingerprint ?? null;
  const crownWhy = verdict?.detail ?? null;
  const [met, setMet] = useState<LabMatchups | null | undefined>(undefined);
  const byLab = verdict?.policy === "lab";
  useEffect(() => {
    if (!byLab) return;
    let live = true;
    if (!bestFingerprint) { setMet(null); return; }
    api.labMatchups(bestFingerprint).then((m) => live && setMet(m)).catch(() => live && setMet(null));
    return () => {
      live = false;
    };
  }, [byLab, bestFingerprint, verdict]); // a landed test brings a new verdict, so the matches are read again
  // Profiles statistically tied with the crown (within run-to-run noise). Flagged "tied"
  // so a co-leader isn't mistaken for decisively behind the crown.
  const [pooledTies, setCoLeaders] = useState<Set<string>>(new Set());
  const [currentFingerprint, setCurrentFingerprint] = useState<string | null>(null);
  const [responseFields, setResponseFields] = useState<ProfileField[]>([]);
  // The crown's heirs (limited-data / stale profiles that could still beat it) + the
  // effective per-metric thresholds (for the saturated-axis warning on the quadrant).
  const [heirs, setHeirs] = useState<CrownHeirs | null>(null);
  const [metricThresholds, setMetricThresholds] = useState<Record<string, MetricThreshold>>({});
  // Scored metrics whose 'best' is too lenient to rank profiles (saturating >50%).
  const [saturation, setSaturation] = useState<MetricSaturation[]>([]);
  // "Crown may be weather-confounded": the vs-weather residual ranking's top profile when it
  // differs from the raw crown — the cue to race them, never to re-rank.
  const [weatherSuspect, setWeatherSuspect] = useState<
    SettingsProfilesResponse["weather_crown_suspect"]
  >(null);
  // "Ghost crown": the crown's current form significantly trails its own prior record, so
  // the bar challengers race against may be propped by history it no longer delivers.
  const [crownFading, setCrownFading] = useState<SettingsProfilesResponse["crown_fading"]>(null);
  const [ranking, setRanking] = useState<"fused" | "ring" | "pooled">("pooled");
  const [scoreSources, setScoreSources] = useState<{ fused: number; shrunk: number; pooled: number } | null>(null);
  const [ringRated, setRingRated] = useState(0);
  const [seeded, setSeeded] = useState(0);
  // Nothing comparable under the current methodology yet: the field is ordered by the
  // previous version's standings until fresh runs arrive.
  const pcDecides = usePcDecides();
  // That bar is an old score, so it hides nothing by itself once a PC decides.
  const hideBelowBaseline = hideBelowPicked ?? !pcDecides;
  // Tied on the NAS's scores says nothing about a crown the PC decides.
  const coLeaders = pcDecides ? NO_TIES : pooledTies;
  const [seedInfo, setSeedInfo] = useState<SeededField | null>(null);
  // The recent-evidence window sizing the "Overall (recent)" drift-lens column.
  const [crownWindow, setCrownWindow] = useState(100);
  // The field-as-prior behind the Shrunk column (null under a corner crown, or before load).
  const [shrinkage, setShrinkage] = useState<{ mean: number; basis: string } | null>(null);
  const [hostAdjust, setHostAdjust] = useState<SettingsProfilesResponse["host_adjust"]>(null);
  const [hostSuspect, setHostSuspect] = useState<SettingsProfilesResponse["host_crown_suspect"]>(null);
  // Dynamic quadrant axes — X/Y/Shade default to the current methodology's crown metric set
  // (the Overall scoring corner's inputs), pulled from the profiles response's `overall_metrics`
  // rather than hardcoded, so the default view always demonstrates how *this* methodology's Overall
  // is scored and needs no frontend edit when the crown changes. Empty until the first load fills
  // them from the crown; a manual axis pick (`axesTouched`) freezes them so a reload won't clobber
  // the user's choice.
  const [xKey, setXKey] = useState("");
  const [yKey, setYKey] = useState("");
  const [sizeKey, setSizeKey] = useState("");
  const axesTouched = useRef(false);
  // Scatter-only filter: hide profiles with fewer than this many total iterations, so
  // thin/noisy profiles don't clutter the plot. 0 = show all. Doesn't affect the table.
  const [minIterPlot, setMinIterPlot] = useState(0);
  // The profile whose dot was last clicked on the scatter → shows a small act-on-it panel.
  const [scatterFp, setScatterFp] = useState<string | null>(null);
  // Optional extra table columns (dynamic field keys), persisted across reloads.
  const [extraCols, setExtraCols] = useState<string[]>(() => {
    try {
      const saved: string[] = JSON.parse(localStorage.getItem("settingsImpactColumns") || "[]");
      // The page-load columns start switched on, once; after that the picker decides.
      const had = localStorage.getItem("settingsLoadColumnsOffered");
      if (had === "2") return saved;
      localStorage.setItem("settingsLoadColumnsOffered", "2");
      // The page-fill columns came later: they join a table already set up, after its paints.
      const offer = had ? FILL_COLUMNS : LOAD_COLUMNS;
      const kept = saved.filter((k) => !offer.includes(k));
      const at = had ? kept.lastIndexOf(LOAD_COLUMNS[1]) + 1 : 0;
      const next = [...kept.slice(0, at), ...offer, ...kept.slice(at)];
      localStorage.setItem("settingsImpactColumns", JSON.stringify(next));
      return next;
    } catch {
      return LOAD_COLUMNS;
    }
  });
  const [colMenu, setColMenu] = useState<HTMLElement | null>(null);
  const [filterMenu, setFilterMenu] = useState<HTMLElement | null>(null);
  // The current methodology's crown metric set (from the profiles response's `overall_metrics`,
  // fcp/lcp/worst_void_fraction under v11). Declared up here (before the column memos) because the
  // crown metrics are pinned as their own standings columns, so they must be excluded from the
  // optional raw-column menu — otherwise a crown metric renders twice (once as a standing, once as
  // a raw value) with the same header, which reads as a duplicate column.
  const [overallMetrics, setOverallMetrics] = useState<string[]>([]);
  // Profiles table sort. Defaults to Overall (corner) descending — so the crowned,
  // closest-to-top-right profile is on top.
  // "Weather lens": one switch that re-points the whole view at the "vs weather" reading —
  // table sorted by the cohort residual, quadrant preset to Overall × vs-weather (severity as
  // shade) so weather-punished gems (top-left) and weather-flattered scores (bottom-right)
  // separate visually. Display only: the crown chip stays on the raw Overall winner.
  const [weatherLens, setWeatherLens] = useState(
    () => localStorage.getItem("settingsWeatherLens") === "1"
  );
  // Default to the PRIMARY ordering — the ring where it has measured, pooled where it
  // hasn't — rather than to raw pooled Overall. Ascending, because `primary_rank` is
  // 1 = best while every other column is higher-is-better.
  const [orderBy, setOrderBy] = useState<SortKey>(() =>
    localStorage.getItem("settingsWeatherLens") === "1" ? "weather_relative" : "primary"
  );
  const [order, setOrder] = useState<SortDir>(() =>
    localStorage.getItem("settingsWeatherLens") === "1" ? "desc" : "asc"
  );

  const metricMeta = useMetricMeta();
  // A test landed: `onLanded` (below, once `load` exists) re-reads the page and compares.
  const [loadSource, setLoadSource] = useState<ResultsSource | null>(() => {
    const kept = localStorage.getItem("settingsLoadSource");
    return kept === "desktop" || kept === "nas" ? kept : null;
  });
  // Once a PC decides the crown, the NAS's record is history: out of the way until asked for.
  const [showOld, setShowOld] = useState(() => localStorage.getItem("settingsShowOldNas") === "1");
  const pcOnly = pcDecides && !showOld;
  const onLanded = useRef<() => void>(() => undefined);
  const { table: loads, running: runningNow, failed: loadsFailed, reload: reloadLoads } = useLiveResults(pcOnly ? "desktop" : loadSource, () => onLanded.current());
  const vary = useTestSpread(pcOnly ? loads : null);
  // The PC's results stand by themselves: the page opens on them while the NAS's own are still on their way.
  const profiles = useMemo(
    () => (pcDecides && loads?.source === "desktop" ? withPcOnly(nasProfiles ?? [], loads) : nasProfiles),
    [nasProfiles, loads, pcDecides],
  );
  const loadRows = useMemo(() => new Map((loads?.rows ?? []).map((r) => [r.fingerprint, r])), [loads]);
  const [landed, setLanded] = useState<Map<string, Change>>(new Map());
  // Row order kept while tests run, so arriving numbers never move a row being read.
  const [held, setHeld] = useState<string[] | null>(null);
  const [openSites, setOpenSites] = useState<Set<string>>(new Set());
  const allFields = useMemo(
    () => [...loadFields(loads), ...buildFields(profiles ?? [], responseFields, metricMeta).map((f) => (pcDecides ? { ...f, label: `Old NAS ${f.label}` } : f))],
    [loads, profiles, responseFields, metricMeta, pcDecides]
  );
  const fieldByKey = useMemo(() => {
    const m = new Map(allFields.map((f) => [f.key, f]));
    return (k: string) => m.get(k);
  }, [allFields]);
  // Whether any "SQM off" baseline profile has been measured (enables the hide filter).
  const hasBaseline = useMemo(() => (profiles ?? []).some((p) => p.is_sqm_off), [profiles]);
  // Drop profiles that rank worse than the SQM-off baseline (pct_vs_sqm_off < 0) when the
  // toggle is on — a shaper profile that can't beat the unshaped link isn't worth showing.
  // Baseline profiles, unscored ones (null %), and the profile the firewall is *currently*
  // on are always kept: you must always be able to see where you actually are, even if it's
  // below baseline. No baseline yet ⇒ no-op.
  const filteredProfiles = useMemo(() => {
    if (!profiles) return profiles;
    if (pcOnly) return profiles.filter((p) => loadRows.has(p.fingerprint));
    if (!hideBelowBaseline) return profiles;
    return profiles.filter(
      (p) =>
        p.is_sqm_off ||
        p.fingerprint === currentFingerprint ||
        p.pct_vs_sqm_off == null ||
        p.pct_vs_sqm_off >= 0
    );
  }, [profiles, hideBelowBaseline, currentFingerprint, pcOnly, loadRows]);
  const hiddenCount = (profiles?.length ?? 0) - (filteredProfiles?.length ?? 0);
  // "Hide outliers": drop server-flagged outliers from the table + scatter. The crown and
  // the live profile are always kept — you must always be able to see the best and where
  // you are, however odd either reads.
  const visibleProfiles = useMemo(() => {
    if (!filteredProfiles || !hideOutliers || pcOnly) return filteredProfiles;
    return filteredProfiles.filter(
      (p) => !p.outlier || p.fingerprint === currentFingerprint || p.fingerprint === bestFingerprint
    );
  }, [filteredProfiles, hideOutliers, currentFingerprint, bestFingerprint, pcOnly]);
  const hiddenOutliers = (filteredProfiles?.length ?? 0) - (visibleProfiles?.length ?? 0);
  const outlierCount = outliers?.count ?? 0;
  const filtersOn = [completeOnly, hideBelowBaseline && hasBaseline, hideOutliers && outlierCount > 0, weatherLens].filter(Boolean).length;
  // One line describing why a profile is flagged: "FCP +6.2σ (worse), Overall −4.1σ (worse)".
  const outlierWhy = (o: ProfileOutlier) =>
    o.metrics.map((m) => `${m.label} ${m.z > 0 ? "+" : ""}${m.z}σ (${m.side})`).join(", ");
  // Profiles shown on the scatter, after the baseline + min-iterations filters.
  const plotProfiles = useMemo(
    () =>
      pcOnly
        // The chart counts evidence in iterations; on the PC that is page loads.
        ? (visibleProfiles ?? []).map((p) => ({ ...p, iterations: loadRows.get(p.fingerprint)?.loads ?? 0, confident: true }))
        : (visibleProfiles ?? []).filter((p) => p.iterations >= minIterPlot),
    [visibleProfiles, minIterPlot, pcOnly, loadRows]
  );
  const onlyOld = pcDecides && loads?.source === "desktop" ? (profiles ?? []).filter((p) => !loadRows.has(p.fingerprint)).length : 0;

  const toggleColumn = useCallback((key: string) => {
    setExtraCols((prev) => {
      const next = prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key];
      localStorage.setItem("settingsImpactColumns", JSON.stringify(next));
      return next;
    });
  }, []);

  // Fields offered in the column menu (excluding those with a fixed column), and the
  // currently-selected extra columns resolved to field defs. A column is "already shown" if it's a
  // fixed column OR one of the crown metrics (pinned as its own standings column) — filtering both
  // out is what keeps a crown metric from appearing twice (standing + raw) with an identical label.
  const shownColumnKeys = useMemo(
    () => new Set<string>([...FIXED_COLUMN_KEYS, ...overallMetrics]),
    [overallMetrics]
  );
  const columnMenuFields = useMemo(
    () => allFields.filter((f) => !shownColumnKeys.has(f.key) && (!pcOnly || (f.key.startsWith(LOAD_PREFIX) && f.key !== LOADS_KEY && f.key !== PLACE_KEY))),
    [allFields, shownColumnKeys, pcOnly]
  );
  const extraFields = useMemo(
    () =>
      extraCols
        .filter((k) => !shownColumnKeys.has(k))  // never duplicate a standard/crown column
        .map((k) => fieldByKey(k))
        .filter((f): f is FieldDef => f != null),
    [extraCols, fieldByKey, shownColumnKeys]
  );

  const loadCols = useMemo(() => {
    const picked = extraFields.filter((f) => f.key.startsWith(LOAD_PREFIX));
    const count = fieldByKey(LOADS_KEY);
    const place = fieldByKey(PLACE_KEY);
    // With the NAS's ranks and run counts gone, a row's place and how much stands behind it always show.
    return pcOnly && count && place ? [place, ...picked.filter((f) => f.key !== LOADS_KEY && f.key !== PLACE_KEY), count] : picked;
  }, [extraFields, pcOnly, fieldByKey]);
  const otherCols = useMemo(() => (pcOnly ? [] : extraFields.filter((f) => !f.key.startsWith(LOAD_PREFIX))), [extraFields, pcOnly]);
  // What each pooled metric is compared with: SQM off's own, the best-measured one if several.
  const sqmOff = useMemo(
    () => (profiles ?? []).filter((p) => p.is_sqm_off).sort((a, b) => b.iterations - a.iterations)[0] ?? null,
    [profiles]
  );

  // A sort on a column that is hidden with the old data falls back to the best place first.
  const sortShown = !pcOnly || orderBy === "label" || orderBy.startsWith(LOAD_PREFIX);
  const sortBy: SortKey = sortShown ? orderBy : PLACE_KEY;
  const sortDir: SortDir = sortShown ? order : "asc";
  const handleSort = useCallback((key: SortKey) => {
    setHeld(null);
    setPage(0); // re-sorting should land you on the first page
    const bestLow = key.startsWith(LOAD_PREFIX) && fieldByKey(key)?.higherIsBetter === false;
    setOrder(key === sortBy ? (sortDir === "asc" ? "desc" : "asc") : key === "primary" || key === "label" || bestLow ? "asc" : "desc");
    setOrderBy(key);
  }, [fieldByKey, sortBy, sortDir]);

  const sortedProfiles = useMemo(
    () => {
      if (!visibleProfiles) return visibleProfiles;
      if (held) {
        const at = new Map(held.map((fp, i) => [fp, i]));
        return [...visibleProfiles].sort((a, b) => (at.get(a.fingerprint) ?? held.length) - (at.get(b.fingerprint) ?? held.length));
      }
      const field = fieldByKey(sortBy);
      const sorted = [...visibleProfiles].sort((a, b) => compareProfiles(a, b, sortBy, sortDir, field));
      // Under the default order the crown leads, wherever the field's ordering puts it: row 1
      // is the profile Auto-apply follows.
      if (sortBy === "primary" && sortDir === "asc" && bestFingerprint) {
        const i = sorted.findIndex((p) => p.fingerprint === bestFingerprint);
        if (i > 0) sorted.unshift(...sorted.splice(i, 1));
      }
      return sorted;
    },
    [visibleProfiles, sortBy, sortDir, bestFingerprint, held, fieldByKey]
  );

  // Paginate the (sorted) profiles table — 25/page by default. Sorting + the column
  // picker still operate on the full set; only the rendered rows are sliced.
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(25);
  const rowCount = sortedProfiles?.length ?? 0;
  // Keep the page in range when the result set shrinks (filter toggles, reloads).
  useEffect(() => {
    const maxPage = Math.max(0, Math.ceil(rowCount / rowsPerPage) - 1);
    if (page > maxPage) setPage(maxPage);
  }, [rowCount, rowsPerPage, page]);
  const pagedProfiles = useMemo(
    () => (sortedProfiles ? sortedProfiles.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage) : sortedProfiles),
    [sortedProfiles, page, rowsPerPage]
  );

  const readVerdict = useCallback(() => {
    api
      .verdict(1)
      .then((v) => setVerdict(v.verdict))
      .catch(() => setVerdict((was) => was ?? null)); // keep the last answer over none
  }, []);
  useEffect(readVerdict, [readVerdict]);

  // Everything the NAS says. PathBrain works on one answer at a time, so asking for these beside the
  // results a person came for would only hold those up.
  const load = useCallback(async (verdictToo = true) => {
    if (verdictToo) readVerdict();
    try {
      const p = await api.settingsProfiles(completeOnly);
      setProfiles(p.profiles);
      setBestDiff(p.best_diff);
      setMinIterations(p.min_iterations);
      setOverallMetrics(p.overall_metrics ?? []);
      setCoLeaders(new Set(p.co_leaders ?? []));
      setCurrentFingerprint(p.current_fingerprint);
      setResponseFields(p.fields);
      setHeirs(p.heirs ?? null);
      setMetricThresholds(p.metric_thresholds ?? {});
      setSaturation(p.saturation ?? []);
      setOutliers(p.outliers ?? null);
      setWeatherSuspect(p.weather_crown_suspect ?? null);
      setCrownFading(p.crown_fading ?? null);
      setCrownWindow(p.crown_window_iterations ?? 0);
      setShrinkage(p.shrinkage ?? null);
      setHostAdjust(p.host_adjust ?? null);
      setHostSuspect(p.host_crown_suspect ?? null);
      setRanking(p.ranking ?? "pooled");
      setScoreSources(p.score_sources ?? null);
      setRingRated(p.ring_rated_count ?? 0);
      setSeeded(p.seeded_count ?? 0);
      setSeedInfo(p.seeded ?? null);
      setError(null);
      return p.profiles;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load settings analysis");
    } finally {
      setLoading(false);
    }
  }, [completeOnly, readVerdict]);

  const resultsIn = loads != null || loadsFailed;
  useEffect(() => {
    if (resultsIn) void load(false);
  }, [load, resultsIn]);

  // What the NAS's runs say about themselves, last of all: the slowest reads, over its whole history.
  const nasIn = nasProfiles != null;
  const wantsOld = !pcDecides || showOld;
  useEffect(() => {
    if (nasIn) api.settingsDiagnostics().then(setDiag).catch(() => undefined);
  }, [nasIn]);
  useEffect(() => {
    if (nasIn && wantsOld) api.settingsImpact(completeOnly).then(setImpact).catch(() => undefined);
  }, [nasIn, wantsOld, completeOnly]);

  // How did that test change the view? Read everything again and compare with what was shown.
  onLanded.current = async () => {
    if (!profiles) return;
    const before = snapshot(profiles, loads);
    setHeld((h) => h ?? (sortedProfiles ?? []).map((p) => p.fingerprint));
    // A PC's test changes nothing the NAS measured, so with only the PC's results in view those aren't read again.
    if (pcOnly) readVerdict();
    const [table, now] = [await reloadLoads(), pcOnly ? (nasProfiles ?? []) : await load()];
    if (!now || !table) return; // the page says it could not refresh; there is nothing to compare
    const moved = changes(before, snapshot(pcDecides ? withPcOnly(now, table) : now, table));
    if ([...moved.values()].some((c) => c.tested)) setLanded(moved);
  };
  // Tests over: the next look at the table is in its real order again.
  const testing = runningNow != null;
  useEffect(() => {
    if (testing) return;
    const id = window.setTimeout(() => setHeld(null), 60_000);
    return () => window.clearTimeout(id);
  }, [testing]);

  // Wire the quadrant axes to the crown metric set: X = crown[0], Y = crown[1], Shade = crown[2] —
  // or, under the weather lens, to the Overall × vs-weather view. Runs whenever the crown changes
  // (methodology bump) but only until the user manually picks an axis — so the default view is
  // always the current lens's canonical picture without a hardcoded metric.
  useEffect(() => {
    if (axesTouched.current || overallMetrics.length === 0) return;
    if (weatherLens) {
      setXKey("overall");
      setYKey("weather_relative");
      setSizeKey("weather_severity");
      return;
    }
    setXKey(overallMetrics[0] ?? "");
    setYKey(overallMetrics[1] ?? overallMetrics[0] ?? "");
    setSizeKey(overallMetrics[2] ?? "");
  }, [overallMetrics, weatherLens]);

  // A manual axis pick freezes the axes so a reload can't clobber the user's choice.
  const pickX = useCallback((k: string) => { axesTouched.current = true; setXKey(k); }, []);
  const pickY = useCallback((k: string) => { axesTouched.current = true; setYKey(k); }, []);
  const pickShade = useCallback((k: string) => { axesTouched.current = true; setSizeKey(k); }, []);

  // Flip the weather lens: re-point sort + quadrant at the chosen score. An explicit view
  // choice, so it overrides any earlier manual axis picks (and is persisted).
  const toggleWeatherLens = useCallback(
    (on: boolean) => {
      setWeatherLens(on);
      localStorage.setItem("settingsWeatherLens", on ? "1" : "0");
      axesTouched.current = false; // let the axes effect re-point for the new lens
      setOrderBy(on ? "weather_relative" : "primary");
      setOrder(on ? "desc" : "asc");
      if (on) {
        setXKey("overall");
        setYKey("weather_relative");
        setSizeKey("weather_severity");
      } else {
        setXKey(overallMetrics[0] ?? "");
        setYKey(overallMetrics[1] ?? overallMetrics[0] ?? "");
        setSizeKey(overallMetrics[2] ?? "");
      }
    },
    [overallMetrics]
  );

  // The standings columns pin the metrics that actually *compute* the Overall — the current
  // methodology's crown set (fcp/lcp/worst_void_fraction under v11), from the profiles response's
  // ``overall_metrics``. The headline axes (Responsiveness/Smoothness/Speed) are a different
  // decomposition that barely correlates with the Overall corner, so they no longer pin here
  // (still available via Columns). Each crown column ranks by the metric's 0–100 subscore —
  // the exact building block the corner uses — so a high Overall visibly requires all three.
  // (`overallMetrics` state is declared above, next to the column-menu memos that depend on it.)
  const rankedMetrics = useMemo(
    () => [
      { key: "overall", label: pcDecides ? "Old Overall" : "Overall", metricKey: null as string | null, tip: COLUMN_TIPS.overall },
      ...overallMetrics.map((k) => ({
        key: `crown:${k}`,
        label: metricMeta(k).label,
        metricKey: k as string | null,
        // A crown metric's column shows its standing (1 = best); the tip is the metric's own
        // catalog description plus what the standing means, so each crown column is self-explaining.
        tip: `${metricMeta(k).description} Shown as a standing (1 = best) by this crown metric across profiles — hover a cell for the profile's normalized value + raw median. Overall is the corner over these.`,
      })),
    ],
    [overallMetrics, metricMeta, pcDecides],
  );
  // Per-metric rankings over the *full* profile set (not the current page), so a row's
  // standing is stable across pagination/sorting.
  const rankings = useMemo(
    () =>
      // Confident profiles only: a thin profile's lucky handful of runs is not "fastest".
      Object.fromEntries(
        rankedMetrics.map((m) => [m.key, rankByMetric((profiles ?? []).filter((p) => p.confident), m.key)]),
      ),
    [profiles, rankedMetrics],
  );

  const handleBackfill = useCallback(async () => {
    setBusy(true);
    try {
      const r = await api.settingsBackfill();
      setToast(`Attributed ${r.updated} unstamped run(s) to the current profile`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Backfill failed");
    } finally {
      setBusy(false);
    }
  }, [load]);

  const handleRefingerprint = useCallback(async () => {
    setBusy(true);
    try {
      const r = await api.settingsRefingerprint();
      setToast(
        r.rekeyed > 0
          ? `Re-keyed ${r.rekeyed} run(s) — all "SQM off" runs now share one profile`
          : `Nothing to merge — all ${r.scanned} run(s) already grouped correctly`,
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Merge failed");
    } finally {
      setBusy(false);
    }
  }, [load]);

  // Step 1: fetch the exact field changes (preview, no write) and open the dialog.
  const handleApplyClick = useCallback(async (p: SettingsProfile) => {
    setPreviewFp(p.fingerprint);
    setError(null);
    try {
      const r = await api.applyProfile(p.fingerprint, true);
      setConfirm({
        fingerprint: p.fingerprint,
        label: r.label || p.label,
        changes: r.changes ?? [],
        warnings: r.warnings ?? [],
        alreadyApplied: r.already_applied,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not preview the profile changes");
    } finally {
      setPreviewFp(null);
    }
  }, []);

  // Step 2: confirmed — write the profile to the firewall.
  const handleConfirmApply = useCallback(async () => {
    if (!confirm) return;
    setApplying(true);
    setError(null);
    try {
      const r = await api.applyProfile(confirm.fingerprint, false, applyRunBenchmark);
      const base =
        r.applied && r.applied.length > 0
          ? `Wrote ${r.applied.length} change(s) to the firewall — now on ${r.label}`
          : `Firewall already on ${r.label} — no changes needed`;
      setToast(applyRunBenchmark ? `${base} · benchmarking now` : base);
      setConfirm(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to apply profile");
    } finally {
      setApplying(false);
    }
  }, [confirm, load]);

  // "Test this profile" step 1: preview the exact firewall diff this test would write,
  // and open the confirmation dialog.
  const handleTestClick = useCallback(async (p: SettingsProfile) => {
    setTestPreviewFp(p.fingerprint);
    setError(null);
    try {
      const r = await api.applyProfile(p.fingerprint, true);
      const topUp = Math.max(0, minIterations - (p.iterations ?? 0));
      setTestTargetIterations(p.iterations ?? 0);
      setTestIterationsText(String(topUp > 0 ? topUp : 5));
      setTestConfirm({
        fingerprint: p.fingerprint,
        label: r.label || p.label,
        changes: r.changes ?? [],
        warnings: r.warnings ?? [],
        alreadyApplied: r.already_applied,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not preview the profile changes");
    } finally {
      setTestPreviewFp(null);
    }
  }, [minIterations]);

  // "Test this profile" step 2: kick off the test (applies → runs the chosen number of
  // iterations → restores). An explicit count always runs exactly that many, so a
  // confident profile can be re-measured as easily as a thin one can be topped up. The
  // run queues behind any other firewall operation via the coordination lock.
  const testIterations = Math.max(1, Math.min(500, parseInt(testIterationsText, 10) || 0));
  const handleConfirmTest = useCallback(async () => {
    if (!testConfirm) return;
    setError(null);
    try {
      const r = await api.testProfile(testConfirm.fingerprint, testIterations);
      const reaches = testTargetIterations + r.iterations >= r.min_iterations;
      const what =
        `${r.iterations} iteration${r.iterations === 1 ? "" : "s"} on ${testConfirm.label}` +
        (reaches ? ` (reaches the ${r.min_iterations}-iteration minimum)` : "");
      // One wording for started-vs-queued, shared with every other button on every page.
      setToast(describePlacement(r, what));
      setTestConfirm(null);
      // Show the live status immediately; the poller below keeps it fresh.
      const cur = await api.profileTestCurrent();
      setActiveTest(cur.test);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start the profile test");
    }
  }, [testConfirm, testIterations, testTargetIterations]);

  // Poll the active profile test until it finishes, then reload + clear.
  useEffect(() => {
    if (!activeTest || (activeTest.status !== "running" && activeTest.status !== "pending")) return;
    const t = setInterval(async () => {
      try {
        const cur = await api.profileTestCurrent();
        setActiveTest(cur.test);
        if (cur.test && (cur.test.status === "complete" || cur.test.status === "failed")) {
          if (cur.test.status === "failed") {
            setError(`Profile test failed: ${cur.test.error ?? "unknown error"}`);
          } else {
            setToast(`Profile test finished — ${cur.test.label ?? cur.test.fingerprint}`);
          }
          await load();
        }
      } catch {
        /* transient; keep polling */
      }
    }, 2000);
    return () => clearInterval(t);
  }, [activeTest, load]);

  const testRunning = activeTest != null && (activeTest.status === "running" || activeTest.status === "pending");

  // Challenger race: a time-boxed, adaptive race of limited-data profiles against the
  // best (one iteration at a time). Dialog inputs + live status.
  const [raceOpen, setRaceOpen] = useState(false);
  const [raceMinutes, setRaceMinutes] = useState(10);
  const [raceAutoPromote, setRaceAutoPromote] = useState(false);
  const [activeRace, setActiveRace] = useState<ChallengerRace | null>(null);
  const raceRunning =
    activeRace != null && (activeRace.status === "running" || activeRace.status === "pending");

  const startRace = useCallback(async () => {
    const started = await api.startRace(raceMinutes, raceAutoPromote);
    setRaceOpen(false);
    if (!started.queued) {
      const cur = await api.raceCurrent();
      setActiveRace(cur.race);
    }
    return started;
  }, [raceMinutes, raceAutoPromote]);

  const handleStartRace = useCallback(
    () =>
      queue.submit({
        label:
          `Challenger race · up to ${raceMinutes} min` +
          (raceAutoPromote ? " (winner nominated for the ring)" : ""),
        run: startRace,
      }),
    [queue, startRace, raceMinutes, raceAutoPromote],
  );

  // Poll the active race until it finishes, then reload + report the outcome.
  useEffect(() => {
    if (!activeRace || (activeRace.status !== "running" && activeRace.status !== "pending")) return;
    const t = setInterval(async () => {
      try {
        const cur = await api.raceCurrent();
        setActiveRace(cur.race);
        const st = cur.race?.status;
        if (cur.race && st && st !== "running" && st !== "pending") {
          if (st === "failed") {
            setError(`Challenger race failed: ${cur.race.error ?? "unknown error"}`);
          } else if (cur.race.winner_fingerprint) {
            setToast(
              cur.race.promoted
                ? `Race done — nominated ${cur.race.winner_fingerprint.slice(0, 8)} for the ring; baseline restored`
                : `Race done — found a new best (${cur.race.winner_fingerprint.slice(0, 8)}); baseline restored`
            );
          } else {
            setToast(`Race ${st} — no challenger beat the best; baseline restored`);
          }
          await load();
        }
      } catch {
        /* transient; keep polling */
      }
    }, 2000);
    return () => clearInterval(t);
  }, [activeRace, load]);

  // "Re-run all profiles": apply each stored profile, run a chosen number of iterations,
  // restore the baseline at the end. Dialog input (iterations) + a time estimate + live
  // status. Useful after a methodology change quarantines history that can't supply a
  // new crown metric.
  const [refreshOpen, setRefreshOpen] = useState(false);
  const [refreshIters, setRefreshIters] = useState(5);
  // 0 = every profile; N = only the top-N, winner-first by Overall under the prior methodology
  // (so the best performers get fresh data first after a methodology publish).
  const [refreshTop, setRefreshTop] = useState(0);
  const [refreshPreview, setRefreshPreview] = useState<ProfileRefreshPreview | null>(null);
  const [activeRefresh, setActiveRefresh] = useState<ProfileRefresh | null>(null);
  const refreshRunning =
    activeRefresh != null &&
    (activeRefresh.status === "running" || activeRefresh.status === "pending");

  // Pull a fresh estimate whenever the dialog opens or the iteration count changes.
  useEffect(() => {
    if (!refreshOpen) return;
    let cancelled = false;
    (async () => {
      try {
        // -1 = the outlier scope: exactly the flagged fingerprints, nothing ranked.
        const p = await api.refreshPreview(
          refreshIters,
          refreshTop > 0 ? refreshTop : undefined,
          refreshTop === -1 ? outliers?.fingerprints ?? [] : undefined,
        );
        if (!cancelled) setRefreshPreview(p);
      } catch {
        if (!cancelled) setRefreshPreview(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [refreshOpen, refreshIters, refreshTop, outliers]);

  const refreshScope = useMemo(
    () =>
      refreshTop === -1
        ? `the ${outliers?.count ?? 0} flagged outlier(s)`
        : refreshTop
          ? `top ${refreshTop} profile(s), winner-first`
          : "all profiles",
    [refreshTop, outliers],
  );

  const startRefresh = useCallback(async () => {
    const started = await api.startRefresh(
      refreshIters,
      refreshTop > 0 ? refreshTop : undefined,
      refreshTop === -1 ? outliers?.fingerprints ?? [] : undefined,
    );
    setRefreshOpen(false);
    if (!started.queued) {
      const cur = await api.refreshCurrent();
      setActiveRefresh(cur.refresh);
    }
    return started;
  }, [refreshIters, refreshTop, outliers]);

  const handleStartRefresh = useCallback(
    () =>
      queue.submit({
        label: `Re-run ${refreshScope} · ${refreshIters} iteration(s) each`,
        run: startRefresh,
      }),
    [queue, startRefresh, refreshScope, refreshIters],
  );

  // Poll the active refresh until it finishes, then reload + report the outcome.
  useEffect(() => {
    if (!activeRefresh || (activeRefresh.status !== "running" && activeRefresh.status !== "pending"))
      return;
    const t = setInterval(async () => {
      try {
        const cur = await api.refreshCurrent();
        setActiveRefresh(cur.refresh);
        const st = cur.refresh?.status;
        if (cur.refresh && st && st !== "running" && st !== "pending") {
          if (st === "failed") {
            setError(`Profile refresh failed: ${cur.refresh.error ?? "unknown error"}`);
          } else if (st === "cancelled") {
            setToast("Profile refresh cancelled — baseline restored");
          } else {
            setToast(`Profile refresh done — ${cur.refresh.profiles_done} profile(s) re-run; baseline restored`);
          }
          await load();
        }
      } catch {
        /* transient; keep polling */
      }
    }, 2000);
    return () => clearInterval(t);
  }, [activeRefresh, load]);

  if (loading && !(pcDecides && loads?.source === "desktop")) return <Loading label="Loading settings analysis…" />;

  const isOff = (fp: string) => !!profiles?.some((p) => p.fingerprint === fp && p.is_sqm_off);
  const nameOf = (fp: string) => {
    const p = profiles?.find((x) => x.fingerprint === fp);
    return p ? p.name || p.label : null;
  };
  // What a test did to the old scores and the old order goes with them.
  const shownLanded = [...landed.values()].filter((c) => !pcOnly || c.tested)
    .map((c) => (pcOnly ? { ...c, rank: null, moved: c.moved.filter((m) => m.label !== "Overall") } : c));
  // The chart opens on page loads too; an old score is only plotted when picked.
  const untouched = pcDecides && !axesTouched.current && !weatherLens;
  const xShown = (pcOnly || untouched) && !xKey.startsWith(LOAD_PREFIX) ? `${LOAD_PREFIX}first_paint` : xKey;
  const yShown = (pcOnly || untouched) && !yKey.startsWith(LOAD_PREFIX) ? `${LOAD_PREFIX}largest_paint` : yKey;
  const shadeShown = (pcOnly || untouched) && !sizeKey.startsWith(LOAD_PREFIX) ? `${LOAD_PREFIX}smoothness` : sizeKey;
  const plotFields = pcOnly ? allFields.filter((f) => f.key.startsWith(LOAD_PREFIX)) : allFields;
  const oldNotes = (
    <OldScoreNotes retired={pcDecides} impact={impact} saturation={saturation} seeded={seedInfo} fading={crownFading}
      weather={weatherSuspect} host={hostSuspect} ranking={ranking} sources={scoreSources} ringRated={ringRated} poolSeeded={seeded}
      onRace={frozen("race") || raceRunning || testRunning || refreshRunning || applying ? null : () => setRaceOpen(true)} />
  );

  return (
    <Box>
      <PageHeader
        title="Profile standings"
        icon={<InsightsIcon />}
        lead={pcDecides ? "Which firewall settings load pages fastest on your PC." : "Which firewall settings score best."}
        more={
          <>
            Each run is stamped with the firewall settings live when it ran, and runs with the
            same settings group into a profile.{" "}
            {pcDecides ? (
              <>
                Only back-to-back tests on your PC pick the best one, because both profiles then
                get the same network conditions. Every usable page load is kept, and shows in the table.
              </>
            ) : (
              <>
                A profile is <b>confident</b> once it has {minIterations} total iterations; below
                that it is shown but never crowned. Profiles measured head to head are placed by
                those results first; the rest are ordered by their pooled Overall.
              </>
            )}
          </>
        }
        actions={!frozen("race") && (
          <Tooltip title="Measure the under-tested profiles that could still beat the best one, a little at a time, and drop any that fall behind. Your settings are restored afterwards.">
            <span>
              <Badge
                color="warning"
                badgeContent={heirs?.total ?? 0}
                invisible={!heirs || heirs.total === 0 || raceRunning}
              >
                <Button
                  size="small"
                  variant="contained"
                  startIcon={<ScienceIcon />}
                  onClick={() => setRaceOpen(true)}
                  disabled={raceRunning || testRunning || refreshRunning || applying}
                >
                  Race challengers
                </Button>
              </Badge>
            </span>
          </Tooltip>
        )}
      />

      {error && (
        <Alert
          severity="error"
          sx={{ mb: 2 }}
          // MUI drops the close icon when `action` is set, so both controls live here.
          action={
            <Stack direction="row" spacing={0.5}>
              <Button color="inherit" size="small" onClick={() => void load()}>
                Retry
              </Button>
              <Button color="inherit" size="small" onClick={() => setError(null)}>
                Dismiss
              </Button>
            </Stack>
          }
        >
          {error}
        </Alert>
      )}

      {activeTest && (activeTest.status === "running" || activeTest.status === "pending") && (
        <Alert severity="info" icon={<CircularProgress size={18} />} sx={{ mb: 2 }}>
          Testing <b>{activeTest.label ?? activeTest.fingerprint}</b> — running {activeTest.iterations}{" "}
          iteration(s){activeTest.run_id ? ` (run #${activeTest.run_id})` : ""}, then restoring your
          current settings.
          {activeTest.lock_owner && activeTest.lock_owner !== `profile-test#${activeTest.id}`
            ? ` Waiting on ${activeTest.lock_owner} to finish first…`
            : ""}
        </Alert>
      )}

      {raceRunning && activeRace && (
        <Alert
          severity="info"
          icon={<CircularProgress size={18} />}
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" onClick={() => api.cancelRace().catch(() => {})}>
              Cancel
            </Button>
          }
        >
          Racing challengers — {activeRace.iterations_run} iteration(s) run
          {activeRace.leader_label ? `, leading: ${activeRace.leader_label}` : ""}
          {(activeRace.eliminated?.length ?? 0) > 0
            ? `, ${activeRace.eliminated.length} eliminated`
            : ""}
          {(activeRace.incumbent_refreshes ?? 0) > 0
            ? `, ${activeRace.incumbent_refreshes} incumbent refresh(es)`
            : ""}
          {activeRace.auto_promote ? " · winner nominated for the ring, baseline restored at end" : " · baseline restored at end"}.
        </Alert>
      )}

      <BestProfile verdict={verdict} met={met} nameOf={nameOf} isOff={isOff}
        running={runningNow || testRunning || raceRunning || refreshRunning ? null : currentFingerprint} />

      {!pcDecides && oldNotes}

      <HeadToHeadRanking onRuleChanged={() => void load()} />

      {!profiles || profiles.length === 0 ? (
        <Card sx={{ mb: 2 }}>
          <CardContent>
            {completeOnly && diag && diag.legacy_metrics > 0 ? (
              <EmptyState
                icon={<InsightsIcon fontSize="inherit" />}
                title="No profiles with the latest metrics yet"
                description={`Your ${diag.legacy_metrics} run(s) predate paint capture, so they're filtered out as not comparable. Run a few benchmarks on the new build, or untick "Only comparable runs" in the table to include legacy data.`}
              />
            ) : (
              <EmptyState
                icon={<InsightsIcon fontSize="inherit" />}
                title="No settings profiles yet"
                description="Each distinct firewall configuration appears here once runs capture it. Older runs from before capture can be stamped under Data health, below."
              />
            )}
            {/* Even with no *comparable* profile, "Re-run profiles" is the way out: it re-runs the
                stored profiles (all of them, or the top-N winner-first) to collect fresh data
                comparable under the current methodology. Surfaced here so the empty state isn't a
                dead end right after a methodology change quarantines history. */}
            {diag && diag.distinct_profiles > 0 && (
              <Stack direction="row" justifyContent="flex-start" sx={{ mt: 2 }}>
                <Tooltip title="Benchmark every stored profile again, or just the top N best performers, then restore your current settings.">
                  <span>
                    <Button
                      variant="outlined"
                      startIcon={<ScienceIcon />}
                      onClick={() => setRefreshOpen(true)}
                      disabled={frozen("refresh") || raceRunning || testRunning || refreshRunning || applying}
                    >
                      Re-run profiles ({diag.distinct_profiles})
                    </Button>
                  </span>
                </Tooltip>
              </Stack>
            )}
          </CardContent>
        </Card>
      ) : (
        <Card sx={{ mb: 2 }}>
          <CardContent>
            <Stack
              direction={{ xs: "column", sm: "row" }}
              justifyContent="space-between"
              alignItems={{ xs: "flex-start", sm: "center" }}
              spacing={1}
              sx={{ mb: 0.5 }}
            >
              <Typography variant="h6">
                Profiles{pcOnly && !loads ? "" : ` (${rowCount}${!pcOnly && hideBelowBaseline && hiddenCount > 0 ? ` of ${profiles.length}` : ""})`}
              </Typography>
              {/* The controls wrap onto as many lines as they need instead of overlapping the
                  heading — on a phone there is room for about one of them per line. */}
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Button
                  size="small"
                  variant="outlined"
                  startIcon={<ViewColumnIcon />}
                  onClick={(e) => setColMenu(e.currentTarget)}
                >
                  Columns{loadCols.length + otherCols.length ? ` (${loadCols.length + otherCols.length})` : ""}
                </Button>
                <Menu anchorEl={colMenu} open={Boolean(colMenu)} onClose={() => setColMenu(null)}>
                  {groupFields(columnMenuFields).flatMap((g) => [
                    <ListSubheader key={`h-${g.name}`}>{g.name}</ListSubheader>,
                    ...g.items.map((f) => (
                      <MenuItem key={f.key} onClick={() => toggleColumn(f.key)} dense>
                        <ListItemIcon sx={{ minWidth: 28 }}>
                          {extraCols.includes(f.key) && <CheckIcon fontSize="small" />}
                        </ListItemIcon>
                        <ListItemText>{f.label}</ListItemText>
                      </MenuItem>
                    )),
                  ])}
                </Menu>
{!pcOnly && (<>
                <Button size="small" variant="outlined" startIcon={<FilterListIcon />} onClick={(e) => setFilterMenu(e.currentTarget)}>
                  Filters{filtersOn ? ` (${filtersOn})` : ""}
                </Button>
                <Popover anchorEl={filterMenu} open={Boolean(filterMenu)} onClose={() => setFilterMenu(null)}
                  anchorOrigin={{ vertical: "bottom", horizontal: "left" }}>
            <Stack spacing={0.5} alignItems="flex-start" sx={{ px: 2, py: 1.5, maxWidth: 420 }}>
            <Tooltip title="Runs scored under an older methodology, or missing a measurement the current one needs, are left out. Untick to count every completed run.">
              <FormControlLabel
                control={
                  <Checkbox
                    size="small"
                    checked={completeOnly}
                    onChange={(e) => setCompleteOnly(e.target.checked)}
                  />
                }
                label={
                  <Typography variant="body2" color="text.secondary">
                    Only comparable runs
                    {diag ? ` (${diag.with_latest_metrics} of ${diag.total_completed})` : ""}
                  </Typography>
                }
              />
            </Tooltip>
            <FormControlLabel
              control={
                <Checkbox
                  size="small"
                  checked={hideBelowBaseline}
                  disabled={!hasBaseline}
                  onChange={(e) => setHideBelowBaseline(e.target.checked)}
                />
              }
              label={
                <Typography variant="body2" color="text.secondary">
                  Hide profiles worse than <b>SQM off</b>
                  {hasBaseline
                    ? hideBelowBaseline && hiddenCount > 0
                      ? ` (hiding ${hiddenCount})`
                      : ""
                    : " (needs a Baseline test first)"}
                </Typography>
              }
            />
            {/* Outliers: hide (a view choice) and re-run (an evidence choice), side by side, so
                the reader picks the one their question needs instead of the page picking. */}
              <Tooltip
                title={
                  outliers
                    ? `Flagged when a profile's median on a crown metric (or its Overall) sits more than ${outliers.threshold_z} robust standard deviations (MAD) from the field's median, over at least ${outliers.min_profiles} profiles. Hiding is display only — the crown, the live profile and every score are unchanged.`
                    : "Outlier detection needs a few scored profiles first."
                }
              >
                <FormControlLabel
                  control={
                    <Checkbox
                      size="small"
                      checked={hideOutliers}
                      disabled={outlierCount === 0}
                      onChange={(e) => setHideOutliers(e.target.checked)}
                    />
                  }
                  label={
                    <Typography variant="body2" color="text.secondary">
                      Hide <b>outliers</b>
                      {outlierCount === 0
                        ? " (none flagged)"
                        : hideOutliers && hiddenOutliers > 0
                          ? ` (hiding ${hiddenOutliers} of ${outlierCount})`
                          : ` (${outlierCount} flagged)`}
                    </Typography>
                  }
                />
              </Tooltip>
              {outlierCount > 0 && !frozen("refresh") && (
                <Tooltip
                  title={
                    `Re-measure the ${outlierCount} flagged profile${outlierCount === 1 ? "" : "s"} to find out whether ` +
                    `they are real. ${outliers?.thin ?? 0} ${(outliers?.thin ?? 0) === 1 ? "is" : "are"} under the ` +
                    `${minIterations}-iteration minimum — an outlier that thin is usually one bad run standing in for a ` +
                    `median. ${outliers?.confident ?? 0} ${(outliers?.confident ?? 0) === 1 ? "is" : "are"} confident: a real ` +
                    `result, which a re-run will confirm or move. Applies each, benchmarks it, then restores your settings.`
                  }
                >
                  <span>
                    <Button
                      size="small"
                      variant="outlined"
                      color="secondary"
                      startIcon={<ScienceIcon />}
                      disabled={frozen("refresh") || refreshRunning || testRunning || applying}
                      onClick={() => {
                        setRefreshTop(-1);
                        setRefreshOpen(true);
                      }}
                    >
                      Re-run outliers ({outlierCount})
                    </Button>
                  </span>
                </Tooltip>
              )}
            <Tooltip title="Sort and chart by 'vs weather' instead of raw Overall. Display only; the crown is unchanged.">
              {/* `display: flex`, not `block`: a block FormControlLabel stacks the checkbox
                  above its own label, which read as an unlabelled box over a stray sentence. */}
              <FormControlLabel
                sx={{ display: "flex", width: "fit-content" }}
                control={
                  <Checkbox
                    size="small"
                    checked={weatherLens}
                    onChange={(e) => toggleWeatherLens(e.target.checked)}
                  />
                }
                label={
                  <Typography variant="body2" color="text.secondary">
                    <b>Weather lens</b>: rank and chart by <b>vs weather</b>
                  </Typography>
                }
              />
            </Tooltip>
            </Stack>
                </Popover>
</>)}
                {!pcOnly && (hasCompletion || showCompletion) && (
                  <Chip
                    size="small"
                    variant={showCompletion ? "filled" : "outlined"}
                    color={showCompletion ? "primary" : "default"}
                    onClick={() => setShowCompletion((v) => !v)}
                    label={showCompletion ? "Hide completion detail" : "Show completion detail"}
                  />
                )}
                {/* Re-run profiles lives here (not in the scatter card) so it's reachable even with
                    <2 comparable profiles — exactly the state right after a methodology change
                    quarantines history, when re-collecting comparable data matters most. It runs
                    over all stored profiles, so it never needs the scatter's ≥2-comparable gate. */}
                {!frozen("refresh") && !pcOnly && (
                <Tooltip title="Benchmark every stored profile again, or just the top N best performers, then restore your current settings.">
                  <span>
                    <Button
                      size="small"
                      variant="outlined"
                      startIcon={<ScienceIcon />}
                      onClick={() => setRefreshOpen(true)}
                      disabled={frozen("refresh") || raceRunning || testRunning || refreshRunning || applying}
                    >
                      Re-run profiles
                    </Button>
                  </span>
                </Tooltip>
                )}
              </Stack>
            </Stack>
            {pcOnly ? (
              <Typography variant="body2" color="text.secondary">
                Page loads on your PC over the last {loads?.days ?? 7} days. Place, FCP and LCP come from the back-to-back tests that pick the winner, corrected for the hour each ran in.
                {byLab && !!met?.matchups.length && ` Matches are scored on ${scoredOn(met.matchups[0])}.`}
              </Typography>
            ) : (
            <Blurb
              sx={{ mb: 0 }}
              more={
                <>
                  <b>Overall</b> and the crown-metric columns show each profile&apos;s standing
                  (1 = best), <span style={{ color: "hsl(120,70%,55%)" }}>green</span> →{" "}
                  <span style={{ color: "hsl(0,70%,55%)" }}>red</span>. Hover a cell for the raw
                  measurement. The crown metrics are ranked on raw measurements within the field, so
                  no single metric can dominate and re-grading can&apos;t move the crown; only
                  re-measuring can.
                  <br />
                  <b>Best</b> is the highest Overall that meets the iteration minimum. The winner
                  wins by any margin; profiles within run-to-run noise of it are marked{" "}
                  <b>tied</b>, for information only.
                  <br />
                  <b>vs weather</b> compares a profile to what other profiles deliver under the
                  same measured conditions. Positive means it beats the field in like weather. A
                  weather-beater is a cue to race it, never a re-rank.
                  {showCompletion && (
                    <>
                      <br />
                      <b>Compl.</b> is the secondary Completion score (DNS/TCP/TLS/jitter/loss), a
                      diagnostic that doesn&apos;t affect ranking.
                    </>
                  )}
                </>
              }
            >
              Each score column is a standing (1 = best), green → red. Hover a header for what it
              means; <b>Columns</b> adds any metric.
            </Blurb>
            )}
            <LiveStrip running={runningNow} landed={shownLanded} onResort={held ? () => setHeld(null) : null} />
            {pcDecides && (
              <FormControlLabel
                sx={{ mt: 1, ml: -1 }}
                control={
                  <Switch checked={showOld} onChange={(e) => {
                    localStorage.setItem("settingsShowOldNas", e.target.checked ? "1" : "0");
                    setHeld(null);
                    setPage(0);
                    setScatterFp(null);
                    setShowOld(e.target.checked);
                  }} />
                }
                label={
                  <Typography variant="body2">
                    Show old NAS data
                    {onlyOld > 0 && <Typography component="span" variant="body2" color="text.secondary">{` (${onlyOld} ${showOld ? "" : "more "}profile${onlyOld === 1 ? " has" : "s have"} nothing else)`}</Typography>}
                  </Typography>
                }
              />
            )}
            {loads && !pcOnly && (
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mt: 1 }}>
                <Typography variant="body2" id="load-source">Page loads from</Typography>
                <ToggleButtonGroup
                  exclusive
                  size="small"
                  aria-labelledby="load-source"
                  value={loadSource ?? loads.source}
                  onChange={(_e, v: ResultsSource | null) => {
                    if (!v) return;
                    localStorage.setItem("settingsLoadSource", v);
                    setLanded(new Map());
                    setLoadSource(v);
                  }}
                >
                  <ToggleButton value="desktop">PC (extension)</ToggleButton>
                  <ToggleButton value="nas">NAS</ToggleButton>
                </ToggleButtonGroup>
              </Stack>
            )}
            {loads && !pcOnly && (
              <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1, mb: 0 }}>
                {loads.source === "desktop" && loads.rows.length === 0 ? (
                  <>No page loads from the PC count yet. <RouterLink to="/devices" style={{ color: "inherit" }}>Start a test on the Devices page</RouterLink>.</>
                ) : (
                  <>Columns marked {loads.source === "desktop" ? "PC" : "NAS"} are page loads on {sourceName(loads)} over the last {loads.days} days.</>
                )}{" "}
                Every other column, the rank and the scores come from the NAS.
                {loads.unread_tests > 0 && ` ${loads.unread_tests.toLocaleString()} earlier tests are not in these columns yet. They are read in while nothing is being tested.`}
              </Typography>
            )}
            {loadsFailed && (
              <Alert severity="warning" sx={{ mt: 1 }}>Couldn&apos;t read the page loads. Any shown may be old. Reload the page to try again.</Alert>
            )}
            {pcOnly && rowCount === 0 ? (
              <Typography sx={{ mt: 2 }}>
                {loads ? <>No page loads from your PC yet. <RouterLink to="/devices" style={{ color: "inherit" }}>Start a test on Devices</RouterLink>.</> : "Reading the page loads…"}
              </Typography>
            ) : (<>
            <TableContainer sx={{ mt: 1 }}>
              <Table size="small">
                <TableHead>
                  {pcDecides && showOld && (
                    <TableRow>
                      <TableCell colSpan={2} />
                      {loadCols.length > 0 && <TableCell colSpan={loadCols.length}><Box component="span" sx={{ position: "sticky", left: 8 }}>{loads?.source === "nas" ? "Old NAS page loads" : "Your PC"}</Box></TableCell>}
                      <TableCell colSpan={99}><Box component="span" sx={{ position: "sticky", left: 8 }}>Old NAS data</Box></TableCell>
                    </TableRow>
                  )}
                  <TableRow>
                    {/* The primary order needs its own column, or it becomes unreachable
                        the moment you sort by anything else — a default you can't get back
                        to is a default that quietly stops being one. */}
{!pcOnly && (<>
                    <SortHeader
                      id="primary"
                      label={pcDecides ? "Old rank" : "#"}
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip="Primary order: duel results place the profiles that have fought; pooled Overall places the rest. The dot says which verdict placed each row."
                    />
</>)}
                    <SortHeader id="label" label="Profile" orderBy={sortBy} order={sortDir} onSort={handleSort} tip={COLUMN_TIPS.label} />
                    {loadCols.map((f) => (
                      <SortHeader key={f.key} id={f.key} label={pcOnly ? shortLabel(f.label) : f.label} align="right" orderBy={sortBy} order={sortDir}
                        onSort={handleSort} tip={loadTip(f.key, loads)} />
                    ))}
{!pcOnly && (<>
                    <SortHeader
                      id="count"
                      label="Runs"
                      align="right"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.count}
                    />
                    <SortHeader
                      id="iterations"
                      label="Iterations"
                      align="right"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.iterations}
                    />
                    {/* Overall + the current methodology's crown metrics (the corner inputs),
                        shown as standings (1 = best) — sorting still keys off the raw score. */}
                    {rankedMetrics.map((m) => {
                      // Flag a crown column with no spread (identical across every profile) right in
                      // the header, so "no signal" cells below read as expected, not broken.
                      const inert = !!rankings[m.key]?.inert;
                      return (
                        <SortHeader
                          key={m.key}
                          id={m.key}
                          label={inert ? `${m.label} ⚠` : m.label}
                          align="right"
                          orderBy={sortBy}
                          order={sortDir}
                          onSort={handleSort}
                          tip={
                            inert
                              ? `${m.label} is identical for every profile here — it has no spread, so it can't rank profiles and isn't discriminating the crown on this data. ${m.tip}`
                              : m.tip
                          }
                        />
                      );
                    })}
                    {crownWindow > 0 && (
                      <SortHeader
                        id="overall_recent"
                        label={`Overall (${crownWindow})`}
                        align="right"
                        orderBy={sortBy}
                        order={sortDir}
                        onSort={handleSort}
                        tip={COLUMN_TIPS.overall_recent}
                      />
                    )}
                    {shrinkage && (
                      <SortHeader
                        id="overall_shrunk"
                        label="Shrunk"
                        align="right"
                        orderBy={sortBy}
                        order={sortDir}
                        onSort={handleSort}
                        tip={COLUMN_TIPS.overall_shrunk}
                      />
                    )}
                    {hostAdjust?.active && (
                      <SortHeader
                        id="overall_host_adjusted"
                        label="Host-adj"
                        align="right"
                        orderBy={sortBy}
                        order={sortDir}
                        onSort={handleSort}
                        tip={COLUMN_TIPS.overall_host_adjusted}
                      />
                    )}
                    <SortHeader
                      id="weather_relative"
                      label="vs weather"
                      align="right"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.weather_relative}
                    />
                    <SortHeader
                      id="pct_vs_sqm_off"
                      label="% vs SQM off"
                      align="right"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.pct_vs_sqm_off}
                    />
                    <SortHeader
                      id="overall_p25"
                      label="Overall IQR"
                      align="right"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.overall_p25}
                    />
                    <SortHeader
                      id="min"
                      label="Smoothness range"
                      align="right"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.min}
                    />
                    {otherCols.map((f) => (
                      <SortHeader
                        key={f.key}
                        id={f.key}
                        label={f.label}
                        align="right"
                        orderBy={sortBy}
                        order={sortDir}
                        onSort={handleSort}
                        tip={metricMeta(f.key).description}
                      />
                    ))}
                    {showCompletion && (
                      <SortHeader
                        id="completion"
                        label="Compl."
                        align="right"
                        orderBy={sortBy}
                        order={sortDir}
                        onSort={handleSort}
                        tip={COLUMN_TIPS.completion}
                      />
                    )}
                    <SortHeader
                      id="last_seen"
                      label="Last seen"
                      orderBy={sortBy}
                      order={sortDir}
                      onSort={handleSort}
                      tip={COLUMN_TIPS.last_seen}
                    />
</>)}
                    <TableCell align="right">Apply</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {(pagedProfiles ?? []).map((p, idx) => {
                    const isActive = p.fingerprint === currentFingerprint;
                    const isBaseline = p.is_sqm_off;
                    const loadRow = loadRows.get(p.fingerprint);
                    const change = shownLanded.find((c) => c.fingerprint === p.fingerprint);
                    const oldRow = pcDecides && loads?.source === "desktop" && !loadRow;
                    const isTesting = runningNow?.fingerprint === p.fingerprint;
                    const isOpen = openSites.has(p.fingerprint);
                    // Where the ring stops having an opinion and pooled takes over. Shown
                    // only under the primary order, because under any other sort the two
                    // groups are interleaved and a divider would be a lie.
                    const prev = idx > 0 ? (pagedProfiles ?? [])[idx - 1] : undefined;
                    const crossesInto =
                      sortBy === "primary" &&
                      ranking === "ring" &&
                      p.verdict_source &&
                      p.verdict_source !== "ring" &&
                      (idx === 0 ? page > 0 && ringRated > 0 : prev?.verdict_source === "ring");
                    return (
                    <Fragment key={`grp-${p.fingerprint}`}>
                    {crossesInto && (
                      <TableRow>
                        <TableCell colSpan={99} sx={{ py: 0.5, borderBottom: 0 }}>
                          <Typography variant="caption" color="text.secondary">
                            — not yet duelled: ordered by pooled Overall —
                          </Typography>
                        </TableCell>
                      </TableRow>
                    )}
                    <TableRow
                      // A new key restarts the fade each time this profile is tested again.
                      key={`${p.fingerprint}-${p.count}-${loadRow?.tests ?? 0}`}
                      selected={isActive}
                      sx={{
                        // Old NAS numbers step back: the rank, every column after the page loads, and a whole row with nothing newer.
                        ...(pcDecides && showOld
                          ? { [oldRow ? "& > td:not(:last-of-type)" : `& > td:first-of-type, & > td:nth-of-type(n+${3 + loadCols.length}):not(:last-of-type)`]: { opacity: 0.6 } }
                          : {}),
                        ...(isActive ? { "& td": { bgcolor: "action.selected" } } : {}),
                        // SQM off is tinted across the whole row, so it reads as the one to compare with.
                        ...(isBaseline
                          ? {
                              "& td": { bgcolor: alpha(SQM_OFF_COLOR, 0.14) },
                              "& td:first-of-type": { bgcolor: alpha(SQM_OFF_COLOR, 0.14), borderLeft: `4px solid ${SQM_OFF_COLOR}` },
                            }
                          : {}),
                        "@keyframes landed": { from: { boxShadow: `inset 0 0 0 100vmax ${alpha(COLORS.accent, 0.35)}` } },
                        "@media (prefers-reduced-motion: no-preference)": change?.tested ? { animation: "landed 3s ease-out" } : {},
                      }}
                    >
{!pcOnly && (<>
                      <TableCell sx={{ whiteSpace: "nowrap" }}>
                        <Tooltip
                          title={
                            p.verdict_source === "ring"
                              ? `Placed by the duel ladder — ${p.ring_rounds ?? 0} round${p.ring_rounds === 1 ? "" : "s"} of head-to-head evidence`
                              : p.verdict_source === "pooled"
                                ? "No rounds on record — seeded by its pooled Overall, which is the order to race them in"
                                : "Not measured"
                          }
                        >
                          <Stack direction="row" spacing={1} alignItems="center">
                            <Box
                              sx={{
                                width: 6,
                                height: 6,
                                borderRadius: "50%",
                                flexShrink: 0,
                                bgcolor:
                                  p.verdict_source === "ring"
                                    ? "success.main"
                                    : p.verdict_source === "pooled"
                                      ? "info.main"
                                      : "text.disabled",
                              }}
                            />
                            <Typography variant="body2" color="text.secondary">
                              {p.primary_rank ?? "—"}
                            </Typography>
                            {change?.rank && <RankMove rank={change.rank} />}
                          </Stack>
                        </Tooltip>
                      </TableCell>
</>)}
                      <TableCell sx={{ maxWidth: 360, minWidth: pcOnly ? { xs: 150, sm: 240 } : 240 }}>
                        <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                          {loads && !loadRow && <Box sx={{ width: 20 }} />}
                          {loadRow && (
                            <IconButton
                              size="small"
                              aria-expanded={isOpen}
                              aria-label={`${isOpen ? "Hide" : "Show"} the sites for ${p.name || p.label}`}
                              onClick={() =>
                                setOpenSites((was) => {
                                  const next = new Set(was);
                                  if (!next.delete(p.fingerprint)) next.add(p.fingerprint);
                                  return next;
                                })
                              }
                              sx={{ ml: -1 }}
                            >
                              <ExpandMoreIcon fontSize="small" sx={{ transform: isOpen ? "none" : "rotate(-90deg)" }} />
                            </IconButton>
                          )}
                          {/* A real width, so the chips wrap under the name instead of crushing it. */}
                          <Box sx={{ minWidth: 0, flex: "1 1 150px" }}>
                            <Typography
                              variant="body2"
                              component={RouterLink}
                              to={`/profiles/${encodeURIComponent(p.fingerprint)}`}
                              sx={{ display: "block", wordBreak: "break-word", color: "primary.light", textDecoration: "underline", textDecorationColor: "rgba(111,208,220,0.45)", textUnderlineOffset: "0.18em" }}
                              title="View this profile's run history"
                            >
                              {p.name || p.label}
                            </Typography>
                            {/* The call sign is what you say; the settings are what it
                                means — both stay visible so the table is scannable
                                without becoming opaque. */}
                            {p.name && (
                              <Typography variant="caption" color="text.secondary" sx={{ wordBreak: "break-word" }} title={p.fingerprint}>
                                {p.label}
                              </Typography>
                            )}
                          </Box>
                          {isTesting && <Chip size="small" color="primary" label="testing now" />}
                          {isActive && !isTesting && (
                            <Tooltip title="This profile is live on the firewall right now">
                              <Chip size="small" color="info" label="active" />
                            </Tooltip>
                          )}
                          {isBaseline && (
                            <SqmOffChip />
                          )}
                          {p.fingerprint === bestFingerprint && (
                            <Tooltip
                              title={`The winner: the profile Auto-apply follows.${
                                crownWhy ? ` ${crownWhy}` : ""
                              }`}
                            >
                              <Chip size="small" color="success" label="winner" />
                            </Tooltip>
                          )}
                          {p.fingerprint !== bestFingerprint && coLeaders.has(p.fingerprint) && (
                            <Tooltip title="Within run-to-run noise of the pooled #1: the gap in pooled Overall is a photo finish. Informational only — it does not move the crown.">
                              <Chip size="small" variant="outlined" color="info" label="tied" />
                            </Tooltip>
                          )}
{!pcOnly && (<>
                          {p.weather_beater && (
                            <Tooltip title="Weather-beater: judged against the weather its runs actually faced (severity from each run's own DNS/TCP/TLS/latency readings), this profile outperforms the field far more than its raw rank suggests — it may have been sampled in unusually harsh conditions. There may be something here: race it. Informational only; the crown stays raw.">
                              <Chip size="small" variant="outlined" color="secondary" label="weather-beater" />
                            </Tooltip>
                          )}
                          {p.form?.direction === "rising" && (
                            <Tooltip title={`Rising form: its last ${p.form.recent_n} runs (median ${p.form.recent}) significantly out-deliver its prior record (${p.form.prior} over ${p.form.prior_n} runs) — the pooled Overall understates what it does now. Worth racing. Informational only.`}>
                              <Chip size="small" variant="outlined" color="success" label="rising form" />
                            </Tooltip>
                          )}
                          {p.form?.direction === "fading" && (
                            <Tooltip title={`Fading form: its last ${p.form.recent_n} runs (median ${p.form.recent}) significantly under-deliver its prior record (${p.form.prior} over ${p.form.prior_n} runs) — the pooled Overall is propped by a past it no longer delivers. Re-measure before trusting its rank. Informational only.`}>
                              <Chip size="small" variant="outlined" color="warning" label="fading form" />
                            </Tooltip>
                          )}
                          {oldRow && (
                            <Chip size="small" variant="outlined" label="old NAS data only" />
                          )}
                          {!p.confident && p.count > 0 && (
                            <Chip size="small" variant="outlined" color="warning" label="limited data" />
                          )}
                          {p.outlier && (
                            <Tooltip
                              title={
                                `Far outside the field: ${outlierWhy(p.outlier)}. ` +
                                (p.outlier.thin
                                  ? "Under the iteration minimum, so this median may be one bad run — re-run it to find out."
                                  : "Confident, so this is a real result; a re-run will confirm or move it.")
                              }
                            >
                              <Chip size="small" variant="outlined" color="error" label="outlier" />
                            </Tooltip>
                          )}
</>)}
                        </Box>
                      </TableCell>
                      {loadCols.map((f) => (
                        <TableCell key={f.key} align="right">
                          {loads && <LoadCell field={f.key} row={loadRow} table={loads} isOff={isBaseline} />}
                        </TableCell>
                      ))}
{!pcOnly && (<>
                      <TableCell align="right">{p.count}</TableCell>
                      <TableCell align="right">{p.iterations}</TableCell>
                      {/* Standings (1 = best) per Overall + crown metric, green→red. The
                          raw 0–100 subscore + metric value are in the hover title. */}
                      {rankedMetrics.map((m) => {
                        const rk = rankings[m.key];
                        const rank = rk?.rankByFp[p.fingerprint];
                        const raw = profileValue(p, m.key);
                        // Crown columns rank by the 0–100 subscore; also surface the raw
                        // metric value (e.g. FCP in ms) so the standing is legible.
                        const rawMetric = m.metricKey ? p.metrics?.[m.metricKey] ?? null : null;
                        const unit = m.metricKey ? metricMeta(m.metricKey).unit ?? "" : "";
                        // A crown metric with no spread (identical for every profile) ranks everyone
                        // #1 — which reads as "great" but means "no signal". Show that honestly.
                        const inert = !!rk?.inert;
                        return (
                          <TableCell key={m.key} align="right">
                            <Tooltip
                              title={
                                inert
                                  ? `${m.label}: identical for every profile${
                                      rawMetric != null ? ` (${fmtNumField(rawMetric, unit)})` : ""
                                    } — no spread, so it can't rank anything and isn't discriminating the crown on this data.`
                                  : rank == null
                                    ? p.confident
                                      ? "No score yet"
                                      : `Not ranked until confident (${minIterations} iterations)`
                                    : m.metricKey
                                      ? `${m.label}: ${raw}th percentile${
                                          rawMetric != null ? ` (raw ${fmtNumField(rawMetric, unit)})` : ""
                                        } · rank ${rank} of ${rk.total} confident${
                                          rank === 1 ? " · fastest on this metric" : ""
                                        } · a raw-measurement corner input to Overall`
                                      : `${m.label} ${raw} · rank ${rank} of ${rk.total} confident${
                                          rank === 1 ? " · highest on this measure, not the crown" : ""
                                        }`
                              }
                            >
                              <Typography
                                component="span"
                                sx={{
                                  fontWeight: m.key === "overall" ? 800 : 700,
                                  fontStyle: inert ? "italic" : undefined,
                                  fontSize: inert ? "0.8rem" : undefined,
                                  color: inert ? "text.disabled" : rankColor(rank, rk?.total ?? 0),
                                  cursor: "help",
                                }}
                              >
                                {inert ? "no signal" : rank ?? "—"}
                              </Typography>
                            </Tooltip>
                            {m.metricKey && !isBaseline && !inert && (
                              <PooledVsOff value={rawMetric} off={sqmOff?.metrics?.[m.metricKey] ?? null}
                                higherIsBetter={metricMeta(m.metricKey).higherIsBetter ?? false} />
                            )}
                          </TableCell>
                        );
                      })}
                      {crownWindow > 0 && (
                        <TableCell align="right">
                          {p.overall_recent != null ? (
                            <Tooltip
                              title={`This profile's crown grade over its most recent ${p.recent_iterations} iteration(s) — vs ${p.overall != null ? p.overall.toFixed(1) : "—"} all-time. A large gap = its present differs from its record (see the form chips); recent windows land in different weather per profile, so rank by the all-time Overall and compare conditions via 'vs weather'.`}
                            >
                              <Typography component="span" variant="body2" sx={{ cursor: "help" }}>
                                {p.overall_recent.toFixed(1)}
                              </Typography>
                            </Tooltip>
                          ) : (
                            "—"
                          )}
                        </TableCell>
                      )}
                      {shrinkage && (
                        <TableCell align="right">
                          {p.overall_shrunk != null ? (
                            <Tooltip
                              title={`Shrunk toward the field's centre (${shrinkage.mean.toFixed(1)}) by its own noise: ${p.overall_shrunk.toFixed(2)} ± ${p.overall_shrunk_se != null ? p.overall_shrunk_se.toFixed(2) : "—"} from a raw ${p.overall != null ? p.overall.toFixed(2) : "—"} over ${p.count} run(s). Ceiling ${p.optimistic != null ? p.optimistic.toFixed(1) : "—"} — what admits it to the ring. Display only; the crown ranks on the raw Overall.`}
                            >
                              <Typography
                                component="span"
                                variant="body2"
                                sx={{ cursor: "help", color: p.confident ? "inherit" : "text.secondary" }}
                              >
                                {p.overall_shrunk.toFixed(1)}
                              </Typography>
                            </Tooltip>
                          ) : (
                            "—"
                          )}
                        </TableCell>
                      )}
                      {hostAdjust?.active && (
                        <TableCell align="right">
                          {p.overall_host_adjusted != null ? (
                            <Tooltip
                              title={`With the measuring machine's speed priced out: ${p.overall_host_adjusted.toFixed(2)} from a raw ${p.overall != null ? p.overall.toFixed(2) : "—"} (${p.host_adjustment != null && p.host_adjustment >= 0 ? "+" : ""}${p.host_adjustment != null ? p.host_adjustment.toFixed(2) : "—"}), over the ${p.host_adjusted_runs} of ${p.count} run(s) that carry host readings. Display only; the crown ranks on the raw Overall.`}
                            >
                              <Typography
                                component="span"
                                variant="body2"
                                sx={{ cursor: "help", color: p.confident ? "inherit" : "text.secondary" }}
                              >
                                {p.overall_host_adjusted.toFixed(1)}
                              </Typography>
                            </Tooltip>
                          ) : (
                            "—"
                          )}
                        </TableCell>
                      )}
                      <TableCell align="right">
                        <VsWeatherCell rel={p.weather_relative} confident={p.confident} />
                      </TableCell>
                      <TableCell align="right">
                        <PctVsSqmOffCell
                          pct={p.pct_vs_sqm_off}
                          isSqmOff={p.is_sqm_off}
                          confident={p.confident}
                        />
                      </TableCell>
                      <TableCell align="right">
                        {p.overall_p25 != null ? `${p.overall_p25}–${p.overall_p75}` : "—"}
                      </TableCell>
                      <TableCell align="right">
                        {p.count > 0 ? `${p.min}–${p.max}` : "—"}
                      </TableCell>
                      {otherCols.map((f) => (
                        <TableCell key={f.key} align="right">
                          {fmtNumField(f.get(p), f.unit)}
                          {f.group === "Metrics" && !isBaseline && (
                            <PooledVsOff value={f.get(p)} off={sqmOff ? f.get(sqmOff) : null} higherIsBetter={f.higherIsBetter} />
                          )}
                        </TableCell>
                      ))}
                      {showCompletion && (
                        <TableCell align="right">
                          {p.completion ? (
                            <Tooltip
                              arrow
                              title={`${completionSummary(p)} — median Completion over ${
                                p.completion.count
                              } run${p.completion.count === 1 ? "" : "s"}${
                                p.completion.confident
                                  ? ""
                                  : ` (need ${minIterations} iterations to confirm)`
                              }`}
                            >
                              <Box component="span" sx={{ cursor: "help" }}>
                                <Typography
                                  component="span"
                                  color="text.secondary"
                                  sx={{ opacity: p.completion.confident ? 1 : 0.55 }}
                                >
                                  {p.completion.median}
                                </Typography>
                                {!p.completion.confident && (
                                  <Typography
                                    component="span"
                                    variant="caption"
                                    color="warning.main"
                                    sx={{ ml: 0.5 }}
                                  >
                                    {p.completion.iterations ?? p.completion.count}/{minIterations}
                                  </Typography>
                                )}
                              </Box>
                            </Tooltip>
                          ) : (
                            <Typography component="span" variant="caption" color="text.secondary">
                              —
                            </Typography>
                          )}
                        </TableCell>
                      )}
                      <TableCell>{fmtDateTime(p.last_seen)}</TableCell>
</>)}
                      <TableCell align="right">
                        <Stack direction="row" spacing={1} justifyContent="flex-end">
                          {!p.confident && !pcOnly && (
                            <Tooltip title={`Apply this profile, benchmark it for a number of iterations you choose (pre-filled with the ${Math.max(0, minIterations - p.iterations)} it still needs to reach the ${minIterations}-iteration minimum), then restore your current settings. Queues behind any other firewall operation.`}>
                              <span>
                                <Button
                                  size="small"
                                  variant="outlined"
                                  color="secondary"
                                  startIcon={
                                    testPreviewFp === p.fingerprint ? (
                                      <CircularProgress size={14} />
                                    ) : (
                                      <ScienceIcon />
                                    )
                                  }
                                  onClick={() => handleTestClick(p)}
                                  disabled={frozen("profile_test") || testPreviewFp != null || testRunning || applying}
                                >
                                  Test
                                </Button>
                              </span>
                            </Tooltip>
                          )}
                          <Tooltip title="Write this profile's shaper settings to the firewall now. You'll see the exact changes and confirm first.">
                            <span>
                              <Button
                                size="small"
                                variant="outlined"
                                startIcon={
                                  previewFp === p.fingerprint ? (
                                    <CircularProgress size={14} />
                                  ) : (
                                    <PublishIcon />
                                  )
                                }
                                onClick={() => handleApplyClick(p)}
                                disabled={previewFp != null || applying || testRunning}
                              >
                                Apply
                              </Button>
                            </span>
                          </Tooltip>
                        </Stack>
                      </TableCell>
                    </TableRow>
                    {change?.tested && (
                      <TableRow>
                        <TableCell colSpan={99} sx={{ py: 0.5, bgcolor: alpha(COLORS.accent, 0.08) }}>
                          <Typography variant="body2"><b>Latest test:</b> <ChangeText change={change} /></Typography>
                        </TableCell>
                      </TableRow>
                    )}
                    {isOpen && loads && loadRow && (
                      <TableRow>
                        <TableCell colSpan={99} sx={{ bgcolor: alpha(COLORS.ink, 0.04), pl: { xs: 1, sm: 6 } }}>
                          <SitesTable row={loadRow} table={loads} isOff={isBaseline} />
                        </TableCell>
                      </TableRow>
                    )}
                    </Fragment>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
            {rowCount > 0 && (
              <TablePagination
                component="div"
                count={rowCount}
                page={page}
                onPageChange={(_e, p) => setPage(p)}
                rowsPerPage={rowsPerPage}
                onRowsPerPageChange={(e) => {
                  setRowsPerPage(parseInt(e.target.value, 10));
                  setPage(0);
                }}
                rowsPerPageOptions={[25, 50, 100]}
              />
            )}
            </>)}
          </CardContent>
        </Card>
      )}

      {(pcOnly ? plotProfiles.length >= 2 : (profiles?.length ?? 0) >= 2) && plotFields.length > 0 && (
        <Card sx={{ mb: 2 }}>
          <CardContent>
            <Stack
              direction={{ xs: "column", sm: "row" }}
              justifyContent="space-between"
              alignItems={{ xs: "flex-start", sm: "center" }}
              spacing={1}
              sx={{ mb: 1 }}
            >
              <Typography variant="h6">Profile scatter</Typography>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
{!pcOnly && (<>
                <Tooltip title="Hide profiles with fewer than this many total iterations from the scatter (the table below is unaffected). 0 shows all.">
                  <TextField
                    label="Min iterations"
                    type="number"
                    size="small"
                    value={minIterPlot}
                    onChange={(e) =>
                      setMinIterPlot(Math.max(0, Math.floor(Number(e.target.value) || 0)))
                    }
                    inputProps={{ min: 0, step: 1, "aria-label": "Minimum iterations to plot" }}
                    sx={{ width: 130 }}
                  />
                </Tooltip>
</>)}
                <AxisSelect label="X axis" value={xShown} fields={plotFields} onChange={pickX} />
                <AxisSelect label="Y axis" value={yShown} fields={plotFields} onChange={pickY} />
                <AxisSelect label="Shade" value={shadeShown} fields={plotFields} onChange={pickShade} />
              </Stack>
            </Stack>
            {!pcOnly && minIterPlot > 0 && (
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
                Showing {plotProfiles.length} of {profiles?.length ?? 0} profiles with ≥ {minIterPlot}{" "}
                iteration{minIterPlot === 1 ? "" : "s"}.
              </Typography>
            )}
            <ProfileQuadrant
              profiles={plotProfiles}
              xField={fieldByKey(xShown) ?? plotFields[0]}
              yField={fieldByKey(yShown) ?? plotFields[0]}
              shadeField={fieldByKey(shadeShown) ?? null}
              bestFingerprint={bestFingerprint}
              testing={!!runningNow || testRunning || raceRunning || refreshRunning}
              currentFingerprint={currentFingerprint}
              coLeaders={[...coLeaders]}
              thresholds={metricThresholds}
              counted={pcOnly ? "page load" : "iteration"}
              onSelect={setScatterFp}
              vary={pcOnly && xShown === `${LOAD_PREFIX}first_paint` && yShown === `${LOAD_PREFIX}largest_paint` ? vary : null}
              lit={scatterFp}
            />
            {scatterFp &&
              (() => {
                const sp = (profiles ?? []).find((p) => p.fingerprint === scatterFp);
                if (!sp) return null;
                return (
                  <Box
                    sx={{
                      mt: 2,
                      p: 2,
                      borderRadius: 1,
                      border: 1,
                      borderColor: "divider",
                      bgcolor: "action.hover",
                      display: "flex",
                      // Column on a phone: as a row, the buttons take their width first and
                      // the text half collapses, so the call sign renders as "N…" and each
                      // metric chip as "F.." — the panel truncates away everything it exists
                      // to say while three buttons sit at full size.
                      flexDirection: { xs: "column", sm: "row" },
                      alignItems: { xs: "stretch", sm: "center" },
                      flexWrap: "wrap",
                      gap: 1,
                    }}
                  >
                    <Box sx={{ minWidth: 0, flex: { xs: "none", sm: 1 } }}>
                      <Typography
                        variant="subtitle2"
                        title={sp.label}
                        // Wrap rather than ellipsize on a narrow screen: a truncated call
                        // sign identifies nothing, and there is a whole line free here.
                        sx={{ overflowWrap: "anywhere" }}
                      >
                        {sp.name || sp.label}
                        {sp.fingerprint === bestFingerprint ? " · crown" : ""}
                        {sp.fingerprint !== bestFingerprint && coLeaders.has(sp.fingerprint)
                          ? " · tied"
                          : ""}
                        {sp.fingerprint === currentFingerprint ? " · active" : ""}
                        {sp.outlier && !pcOnly ? " · outlier" : ""}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">
                        {pcOnly ? `${(loadRows.get(sp.fingerprint)?.loads ?? 0).toLocaleString()} page loads on your PC` : (<>
                        Overall {sp.overall ?? "—"} · {sp.iterations} iteration
                        {sp.iterations === 1 ? "" : "s"}
                        {sp.confident ? "" : " · limited data"}
                        </>)}
                      </Typography>
{!pcOnly && (<>
                      {sp.outlier && (
                        <Typography variant="caption" color="warning.main" component="div">
                          Outlier: {outlierWhy(sp.outlier)}
                          {sp.outlier.thin
                            ? " — thin data; test it to see whether the reading holds."
                            : " — confident, so likely a real result."}
                        </Typography>
                      )}
                      {/* The crown metrics that compute this profile's Overall — driven entirely by
                          the methodology's `overall_metrics`, so this breakdown tracks the crown with
                          no hardcoding. Each chip is the metric's standing (1 = best) + raw median. */}
                      <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1, mt: 1 }}>
                        {rankedMetrics
                          .filter((m) => m.metricKey)
                          .map((m) => {
                            const rk = rankings[m.key];
                            const rank = rk?.rankByFp[sp.fingerprint];
                            const rawMetric = sp.metrics?.[m.metricKey as string] ?? null;
                            const unit = metricMeta(m.metricKey as string).unit ?? "";
                            return (
                              <Tooltip key={m.key} title={m.tip}>
                                <Chip
                                  size="small"
                                  variant="outlined"
                                  sx={{ cursor: "help", borderColor: rankColor(rank, rk?.total ?? 0) }}
                                  label={
                                    <>
                                      <b>{metricMeta(m.metricKey as string).label}</b>{" "}
                                      #{rank ?? "—"}
                                      {rawMetric != null ? ` · ${fmtNumField(rawMetric, unit)}` : ""}
                                    </>
                                  }
                                />
                              </Tooltip>
                            );
                          })}
                      </Box>
</>)}
                    </Box>
                    <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap alignItems="center">
                      <Button
                        size="small"
                        variant="outlined"
                        onClick={() => navigate(`/profiles/${encodeURIComponent(sp.fingerprint)}`)}
                      >
                        Open profile
                      </Button>
                      {!pcOnly && <Tooltip title="Temporarily apply this profile, benchmark it for a number of iterations you choose, then restore your current settings. You'll pick the count and see the exact changes first.">
                        <span>
                          <Button
                            size="small"
                            variant="outlined"
                            color="secondary"
                            startIcon={
                              testPreviewFp === sp.fingerprint ? <CircularProgress size={14} /> : <ScienceIcon />
                            }
                            onClick={() => handleTestClick(sp)}
                            disabled={frozen("profile_test") || testPreviewFp != null || testRunning || applying}
                          >
                            Test
                          </Button>
                        </span>
                      </Tooltip>}
                      <Tooltip title="Write this profile's shaper settings to the firewall now. You'll preview the exact changes and confirm first.">
                        <span>
                          <Button
                            size="small"
                            variant="outlined"
                            onClick={() => handleApplyClick(sp)}
                            disabled={applying || sp.fingerprint === currentFingerprint}
                          >
                            Apply
                          </Button>
                        </span>
                      </Tooltip>
                      <Button size="small" color="inherit" onClick={() => setScatterFp(null)}>
                        Dismiss
                      </Button>
                    </Stack>
                  </Box>
                );
              })()}
          </CardContent>
        </Card>
      )}

      {!pcDecides && heirs && heirs.items.length > 0 && (
        <HeirsCard
          heirs={heirs}
          onRace={() => setRaceOpen(true)}
          raceDisabled={frozen("race") || raceRunning || testRunning || refreshRunning || applying}
        />
      )}

      {!pcDecides && bestDiff && <ProfileDiffCard diff={bestDiff} showCompletion={showCompletion} />}

      {pcDecides && showOld && oldNotes}

{!pcOnly && (<>
      {/* Pointers, not copies: the pages that qualify these standings. */}
      <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
        Related: <Button size="small" sx={{ p: 0, minWidth: 0, textTransform: "none" }} onClick={() => navigate("/overall")}>Best profile</Button>
        {" · "}
        <Button size="small" sx={{ p: 0, minWidth: 0, textTransform: "none" }} onClick={() => navigate("/duels")}>Duels (head to head)</Button>
        {" · "}
        <Button size="small" sx={{ p: 0, minWidth: 0, textTransform: "none" }} onClick={() => navigate("/weather")}>Weather (what conditions do to these scores)</Button>
      </Typography>

</>)}
      {diag && (
        <FoldCard
          title="Data health"
          summary={`${diag.total_completed} completed runs · ${diag.unstamped} without captured settings · ${diag.distinct_profiles} distinct profiles`}
        >
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
              <Tooltip title="Stamp the current firewall settings onto past runs that captured none (e.g. before discovery worked). Only do this if the firewall is unchanged since those runs.">
                <span>
                  <Button startIcon={<RestorePageIcon />} onClick={handleBackfill} disabled={busy} size="small" variant="outlined">
                    Attribute unstamped runs
                  </Button>
                </span>
              </Tooltip>
              <Tooltip title="Merge every “SQM off” run into one profile. Nothing is deleted; only the grouping changes, and shaped profiles are untouched.">
                <span>
                  <Button startIcon={<MergeIcon />} onClick={handleRefingerprint} disabled={busy} size="small" variant="outlined">
                    Merge SQM-off profiles
                  </Button>
                </span>
              </Tooltip>
            </Stack>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
              <Chip size="small" label={`completed: ${diag.total_completed}`} />
              <Chip
                size="small"
                color={diag.stamped > 0 ? "success" : "default"}
                label={`stamped: ${diag.stamped}`}
              />
              <Chip
                size="small"
                variant="outlined"
                color={diag.unstamped > 0 ? "warning" : "default"}
                label={`unstamped: ${diag.unstamped}`}
              />
              <Chip size="small" label={`distinct profiles: ${diag.distinct_profiles}`} />
              <Chip
                size="small"
                color={diag.with_latest_metrics > 0 ? "primary" : "default"}
                variant="outlined"
                label={`latest metrics: ${diag.with_latest_metrics}`}
              />
              {diag.legacy_metrics > 0 && (
                <Chip size="small" variant="outlined" label={`legacy: ${diag.legacy_metrics}`} />
              )}
            </Stack>
            <Typography variant="caption" color="text.secondary">
              {diag.stamped > 1 && diag.distinct_profiles >= diag.stamped
                ? "⚠ Every stamped run has a different fingerprint — the firewall config is being read inconsistently each run (a bug to fix), not your settings changing."
                : diag.unstamped > 0
                  ? "Some completed runs captured no settings (they ran before capture existed or while discovery was failing). Use “Attribute unstamped runs” if the firewall is unchanged since."
                  : "Recent runs and the profile fingerprint captured for each:"}
            </Typography>
            <TableContainer sx={{ mt: 1 }}>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Run</TableCell>
                    <TableCell>When</TableCell>
                    <TableCell>Fingerprint</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {diag.recent.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>#{r.id}</TableCell>
                      <TableCell>{fmtDateTime(r.created_at)}</TableCell>
                      <TableCell>
                        {r.fingerprint ?? (
                          <Typography component="span" variant="caption" color="text.secondary">
                            — none —
                          </Typography>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
        </FoldCard>
      )}

      <ApplyConfirmDialog
        confirm={confirm}
        applying={applying}
        runBenchmark={applyRunBenchmark}
        onRunBenchmarkChange={setApplyRunBenchmark}
        onCancel={() => setConfirm(null)}
        onConfirm={handleConfirmApply}
        title="Apply profile to firewall"
      />

      <Dialog open={testConfirm != null} onClose={() => setTestConfirm(null)} maxWidth="sm" fullWidth>
        <DialogTitle>Test this profile</DialogTitle>
        <DialogContent>
          {testConfirm && (
            <>
              <DialogContentText sx={{ mb: 2 }}>
                Temporarily applies <b>{testConfirm.label}</b>, benchmarks it for the number of
                iterations you choose, then <b>restores your current settings</b>.
              </DialogContentText>
              <TextField
                label="How many iterations?"
                type="text"
                size="small"
                autoFocus
                value={testIterationsText}
                onChange={(e) => setTestIterationsText(e.target.value.replace(/[^0-9]/g, ""))}
                onBlur={() => setTestIterationsText(String(testIterations))}
                inputProps={{ inputMode: "numeric", pattern: "[0-9]*", min: 1, max: 500 }}
                helperText={
                  testTargetIterations >= minIterations
                    ? `Already confident (${testTargetIterations} of ${minIterations} iterations) — this re-measures it.`
                    : testTargetIterations + testIterations >= minIterations
                      ? `Has ${testTargetIterations} of ${minIterations} — this run reaches confidence.`
                      : `Has ${testTargetIterations} of ${minIterations} — ${minIterations - testTargetIterations - testIterations} more would still be needed after this run.`
                }
                sx={{ mb: 2, maxWidth: 320 }}
              />
              {testConfirm.changes.length === 0 ? (
                <Alert severity="info" sx={{ mb: 1 }}>
                  The firewall already matches this profile — it'll benchmark in place, then leave
                  settings unchanged.
                </Alert>
              ) : (
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Pipe</TableCell>
                        <TableCell>Field</TableCell>
                        <TableCell align="right">From</TableCell>
                        <TableCell align="right">To (during test)</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {testConfirm.changes.map((c, i) => (
                        <TableRow key={`${c.pipe_uuid}-${c.field}-${i}`}>
                          <TableCell>{c.label}</TableCell>
                          <TableCell>{c.field_label}</TableCell>
                          <TableCell align="right">
                            <Typography component="span" variant="body2" color="text.secondary">
                              {String(c.from ?? "—")}
                            </Typography>
                          </TableCell>
                          <TableCell align="right" sx={{ fontWeight: 700 }}>
                            {String(c.to ?? "—")}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              )}
              {testConfirm.warnings.length > 0 && (
                <Alert severity="warning" sx={{ mt: 1 }}>
                  {testConfirm.warnings.map((w, i) => (
                    <div key={i}>{w}</div>
                  ))}
                </Alert>
              )}
            </>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setTestConfirm(null)}>Cancel</Button>
          <Button
            variant="contained"
            color="secondary"
            startIcon={<ScienceIcon />}
            onClick={handleConfirmTest}
            disabled={testIterations < 1}
          >
            Run {testIterations} iteration{testIterations === 1 ? "" : "s"} &amp; restore
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={raceOpen} onClose={() => setRaceOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Race challengers</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>
            Tests the heirs against the current best one iteration at a time, dropping any that
            can&apos;t overtake it. The firewall is written for real during the race.
          </DialogContentText>
          <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 1 }}>
            <Typography variant="body2">Time budget</Typography>
            <Select
              size="small"
              value={raceMinutes}
              onChange={(e) => setRaceMinutes(Number(e.target.value))}
            >
              {[5, 10, 15, 30, 60, 120].map((m) => (
                <MenuItem key={m} value={m}>
                  {m} min
                </MenuItem>
              ))}
            </Select>
          </Stack>
          <FormControlLabel
            control={
              <Checkbox
                checked={raceAutoPromote}
                onChange={(e) => setRaceAutoPromote(e.target.checked)}
              />
            }
            label="Nominate the winner for the ring (the crown moves only on a ring win)"
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRaceOpen(false)}>Cancel</Button>
          <Button variant="contained" startIcon={<ScienceIcon />} onClick={handleStartRace}>
            Start race
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={refreshOpen} onClose={() => setRefreshOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Re-run profiles</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>
            Benchmarks each stored profile for the chosen iterations, then restores your
            current settings. Set a top N to re-run only the best performers, winner first.
          </DialogContentText>
          <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 1 }}>
            <Typography variant="body2">Iterations per profile</Typography>
            <Select
              size="small"
              value={refreshIters}
              onChange={(e) => setRefreshIters(Number(e.target.value))}
            >
              {[1, 3, 5, 10, 15, 20].map((n) => (
                <MenuItem key={n} value={n}>
                  {n}
                </MenuItem>
              ))}
            </Select>
          </Stack>
          <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 1 }}>
            <Typography variant="body2">Profiles</Typography>
            <Select
              size="small"
              value={refreshTop}
              onChange={(e) => setRefreshTop(Number(e.target.value))}
            >
              <MenuItem value={0}>All profiles</MenuItem>
              {outlierCount > 0 && (
                <MenuItem value={-1}>
                  Outliers only ({outlierCount})
                </MenuItem>
              )}
              {[3, 5, 10, 20, 50, 100, 200].map((n) => (
                <MenuItem key={n} value={n}>
                  Top {n} (winner-first)
                </MenuItem>
              ))}
            </Select>
          </Stack>
          {refreshTop === -1 && outliers && (
            <Typography variant="caption" color="text.secondary" component="div" sx={{ mb: 1 }}>
              {outliers.thin} thin (under the {minIterations}-iteration minimum — most likely one bad
              run) · {outliers.confident} confident (a real result; the re-run confirms or moves it).
              Pick enough iterations to settle it: 5 shows whether the reading holds, {minIterations}{" "}
              makes a thin profile confident on its own.
            </Typography>
          )}
          <Typography variant="body2" color="text.secondary">
            {refreshPreview == null
              ? "Estimating…"
              : refreshPreview.profiles === 0
                ? "No stored profiles to re-run yet."
                : `${refreshPreview.profiles} profile(s) × ${refreshPreview.iterations} = ${refreshPreview.total_iterations} iteration(s)` +
                  (refreshPreview.ranked_by ? ` · ranked by ${refreshPreview.ranked_by}` : "") +
                  (refreshPreview.estimated_seconds != null
                    ? ` · ~${fmtDuration(refreshPreview.estimated_seconds * 1000)} (estimate)`
                    : " · time estimate unavailable (no timing history yet)")}
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRefreshOpen(false)}>Cancel</Button>
          <Button
            variant="contained"
            color="secondary"
            startIcon={<ScienceIcon />}
            onClick={handleStartRefresh}
            disabled={refreshPreview != null && refreshPreview.profiles === 0}
          >
            {refreshTop === -1
              ? `Re-run ${outlierCount} outlier${outlierCount === 1 ? "" : "s"}`
              : refreshTop
                ? `Re-run top ${refreshTop}`
                : "Re-run all profiles"}
          </Button>
        </DialogActions>
      </Dialog>

      <Snackbar
        open={toast != null}
        autoHideDuration={3500}
        onClose={() => setToast(null)}
        message={toast ?? ""}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      />
      {queue.dialog}
    </Box>
  );
}
