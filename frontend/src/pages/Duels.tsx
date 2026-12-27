// Dueling Champions — the duel ladder's own view.
//
// Everything else in PathBrain ranks profiles *observationally*: pool a profile's whole
// history and compare averages. This page is the other epistemology — the controlled
// trial. Profiles here are ranked by what they BEAT, in interleaved A/B/A/B matchups
// where both sides met the same weather by construction. So the vocabulary is a fight
// card, not a leaderboard of means: a reigning champion with a reign length, a league
// table of W–L–D records, a head-to-head grid, and the match tape of every verdict with
// the sequential test that ended it.
//
// The duel never writes the firewall. The ring's champion is the crown, and keeping the
// firewall on it is Auto-apply's job (top-bar "Follow best"), surfaced here as a banner.
import FastestGapLine from "../components/FastestGapLine";
import { useFastestGaps } from "../hooks/useFastestGaps";
import type { ReactNode } from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import Accordion from "@mui/material/Accordion";
import AccordionDetails from "@mui/material/AccordionDetails";
import AccordionSummary from "@mui/material/AccordionSummary";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Collapse from "@mui/material/Collapse";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Divider from "@mui/material/Divider";
import FormControlLabel from "@mui/material/FormControlLabel";
import LinearProgress from "@mui/material/LinearProgress";
import MenuItem from "@mui/material/MenuItem";
import Link from "@mui/material/Link";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TablePagination from "@mui/material/TablePagination";
import TableSortLabel from "@mui/material/TableSortLabel";
import TextField from "@mui/material/TextField";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import StopIcon from "@mui/icons-material/Stop";
import MilitaryTechIcon from "@mui/icons-material/MilitaryTech";
import ScheduleIcon from "@mui/icons-material/Schedule";
import StraightenIcon from "@mui/icons-material/Straighten";
import GavelIcon from "@mui/icons-material/Gavel";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import SportsMmaIcon from "@mui/icons-material/SportsMma";

import { Link as RouterLink } from "react-router-dom";
import { api } from "../api/client";
import { useQueuedAction } from "../hooks/useQueuedAction";
import { Blurb, FoldCard, HelpTip } from "../components/Explain";
import LabArrivalsCard from "../components/LabArrivalsCard";
import LabLoadsCard from "../components/LabLoadsCard";
import PageHeader from "../components/PageHeader";
import type { Theme } from "@mui/material/styles";
import type {
  DuelCard,
  DuelConfig,
  DuelHealth,
  DuelLeg,
  DuelLegInFlight,
  DuelExplore,
  DuelLive,
  DuelMatchup,
  DuelSession,
  DuelStanding,
  DuelStandings,
  DuelWeatherDistance,
  CrownsOut,
  Job,
  PortableStandings,
  DecidabilityReport,
} from "../api/types";
import { Countdown, JobProgressBar, useSmoothProgress } from "../components/JobStatus";
import { fmtDateTime, fmtNum } from "../utils/format";
import { legMedians, readSeat, ringOrder, ringSpan } from "../utils/ringReading";
import type { SeatReading } from "../utils/ringReading";

const isRunning = (d: DuelSession | null) =>
  !!d && !!d.status && ["pending", "running"].includes(d.status);

const pct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

// A margin is signed from the row's own point of view: + = it was the better profile.
const marginColor = (v: number | null | undefined) =>
  v == null || Math.abs(v) < 0.05 ? "text.secondary" : v > 0 ? "success.main" : "error.main";

const fmtMargin = (v: number | null | undefined) =>
  v == null ? "—" : `${v > 0 ? "+" : ""}${fmtNum(v, 2)}`;

const hhmm = (h: number, m: number) =>
  `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;

// A window is entered as two clock times, so its length is always shown back in plain
// hours/minutes — "22:15 → 01:45" is easy to set but hard to add up in your head.
// Offered lengths for a on-demand session. A duel is only useful in whole matches, and a
// match is a handful of rounds each costing two benchmark runs — so under ~30 minutes the
// window closes mid-match and the session decides nothing.
const DUEL_LENGTHS = [30, 60, 120, 240, 480, 720];

const fmtWindow = (minutes: number) => {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? `${h}h${m ? ` ${m}m` : ""}` : `${m}m`;
};

// The clock time `minutes` from now — seeds the "duel until" picker from the configured
// window so the default on-demand run matches the nightly one.
// "20:34" is what the <input type=time> holds; people read "8:34 PM".
const formatClock = (clock: string): string => {
  const [h, m] = clock.split(":").map((x) => parseInt(x, 10));
  if (!Number.isFinite(h) || !Number.isFinite(m)) return clock;
  const d = new Date();
  d.setHours(h, m, 0, 0);
  return d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
};

const clockIn = (minutes: number): string => {
  const t = new Date(Date.now() + minutes * 60000);
  return hhmm(t.getHours(), t.getMinutes());
};

// Does the nightly window run past midnight into the next morning?
// How many matches of a session to render before asking. Enough to see the shape of the
// night (who has been defending, whether the belt moved) without printing the whole ledger.
const BOUTS_PER_SESSION = 8;

const crossesMidnight = (cfg: DuelConfig): boolean =>
  cfg.end_hour * 60 + cfg.end_minute <= cfg.hour * 60 + cfg.minute;

// One responsive column set for every settings row: single column on a phone, filling
// out as the screen allows. Replaces a flex-wrap row whose captions drifted away from
// the fields they described.
// Preset cards: one per line on a phone, side by side once there's room.
// Preset key → the name shown on its card, for the collapsed settings summary.
/** A verdict word per decidability outcome. "Cannot differ" is a structural fact about
 *  the two profiles; "below resolution" is a fact about the instrument; "unmeasured" is a
 *  reason to race, never a refusal — so they must not read alike. */
const VERDICT_LABEL: Record<string, string> = {
  yes: "worth racing",
  below_resolution: "too close to call",
  cannot_differ: "cannot differ",
  unknown: "unmeasured",
};

const PRESET_NAME: Record<string, string> = {
  snap: "Snap call",
  quick: "Quick call",
  balanced: "Balanced",
  strict: "Only when certain",
  custom: "Custom",
};

// Sortable standings. The server returns ladder order (points, then decisive-win rate,
// then round-win rate); clicking a header re-sorts client-side without refetching.
type StandingSortKey =
  | "rank"
  | "rating"
  | "rating_floor"
  | "name"
  | "wins"
  | "points"
  | "win_rate"
  | "pair_win_rate"
  | "median_margin"
  | "overall"
  | "pooled_rank"
  | "opponents"
  | "championships"
  | "last_dueled_at";

const standingValue = (r: DuelStanding, key: StandingSortKey): number | string | null => {
  switch (key) {
    case "rank":
      return r.rank;
    case "rating":
      return r.rating ?? null;
    case "rating_floor":
      return r.rating_floor ?? null;
    case "name":
      return (r.name || r.label || "").toLowerCase();
    case "wins":
      return r.wins;
    case "points":
      return r.points;
    case "win_rate":
      return r.win_rate;
    case "pair_win_rate":
      return r.pair_win_rate;
    case "median_margin":
      return r.median_margin;
    case "overall":
      return r.overall ?? null;
    case "pooled_rank":
      // Sorted by the score itself so "best first" means the same thing as every other
      // column; the printed number is just that ordering made explicit.
      return r.overall ?? null;
    case "opponents":
      return r.opponents;
    case "championships":
      return r.championships;
    case "last_dueled_at":
      return r.last_dueled_at ? Date.parse(r.last_dueled_at) : null;
  }
};

const compareStandings = (a: DuelStanding, b: DuelStanding, key: StandingSortKey, dir: "asc" | "desc") => {
  const va = standingValue(a, key);
  const vb = standingValue(b, key);
  // Nulls always sort last, whichever direction — an unmeasured profile is never "top".
  if (va == null && vb == null) return 0;
  if (va == null) return 1;
  if (vb == null) return -1;
  const cmp =
    typeof va === "string" && typeof vb === "string" ? va.localeCompare(vb) : (va as number) - (vb as number);
  return dir === "asc" ? cmp : -cmp;
};

// How a profile ranks on the pooled Overall, among the profiles that have duelled — the
// second opinion on the same rows, so "ring rank vs measured rank" is one glance.
const pooledRanking = (rows: DuelStanding[]): Map<string, number> => {
  const scored = rows
    .filter((r) => r.overall != null)
    .sort((a, b) => (b.overall as number) - (a.overall as number));
  return new Map(scored.map((r, i) => [r.fingerprint, i + 1]));
};

// The duel rating: a Bradley-Terry strength fitted to every round on the ledger, printed
// on the Elo scale. The error bar is not decoration — a rating built on eight rounds and
// one built on eight hundred are different claims, and a table that prints them
// identically invites the reader to act on the wrong one. It is the headline number but
// The table orders on this — the ring's own finding about who beat whom.
function RatingCell({ row }: { row: DuelStanding }) {
  if (row.rating == null) return <>—</>;
  const se = row.rating_se;
  const rounds = row.rating_pairs ?? 0;
  // WHY it's provisional, not just that it is. A bare "?" next to a #1 rating reads as a
  // typo; "1 opponent" reads as the actual caveat — that the whole rating rests on a single
  // edge of the comparison network, and is really a statement about that one opponent
  // rather than a position among all of them.
  const why =
    row.opponents < 2
      ? `${row.opponents} opponent`
      : rounds < 20
        ? `${rounds} round${rounds === 1 ? "" : "s"}`
        : "thin record";
  return (
    <Stack direction="row" spacing={0.5} alignItems="baseline" justifyContent="flex-end">
      <Tooltip
        title={
          `Fitted from ${rounds} interleaved round${rounds === 1 ? "" : "s"} against ` +
          `${row.opponents} opponent${row.opponents === 1 ? "" : "s"}` +
          (row.expected_pair_wins != null
            ? ` · won ${row.pair_wins} where the fit expected ${row.expected_pair_wins}`
            : "") +
          (row.rating != null
            ? ` · ranked on ${Math.round(row.rating)} (the fitted rating)`
            : "")
        }
      >
        <span>
          <Typography
            component="span"
            variant="body2"
            sx={{ fontVariantNumeric: "tabular-nums", opacity: row.rating_provisional ? 0.7 : 1 }}
          >
            {Math.round(row.rating)}
          </Typography>
          {se != null && (
            <Typography component="span" variant="caption" color="text.secondary">
              {" "}
              ±{Math.round(se)}
            </Typography>
          )}
        </span>
      </Tooltip>
      {row.rating_provisional && (
        <Tooltip
          title={
            row.opponents < 2
              ? "Provisional: it has faced one opponent, so its rating rests on a single comparison — it says this profile beat that one, not where it stands in the field. It is still ranked where the evidence puts it; race it against someone else to confirm."
              : "Provisional: too few rounds to separate it from the middle of the field yet. It is still ranked where the evidence puts it — more matches will pin it down."
          }
        >
          <Chip
            size="small"
            variant="outlined"
            color="warning"
            label={why}
            sx={{ height: 17, "& .MuiChip-label": { px: 0.6, fontSize: 10 } }}
          />
        </Tooltip>
      )}
    </Stack>
  );
}

// The gap between the two rankings, shown where the eye already is (next to the rank).
// Up = the ring rates it higher than its all-history score does.
/**
 * "≈#1" — this row's rating is inside the ring's own noise of the leader's.
 *
 * Deliberately a mark on a strict rank rather than a shared rank number. Sharing one would
 * assert two profiles are equal when one of them beat the other head to head, which is the
 * rule the ladder exists to enforce; and statistical ties are non-transitive, so any
 * banding would put two indistinguishable profiles in different bands, with which band
 * depending on the order the grouping happened to walk. So: the order stands, and the
 * reader is told where it stops meaning anything. `pairs_to_separate` is the useful half —
 * "these are tied" invites a shrug, "four more rounds settles it" is something to act on.
 */
function TieMark({ pairs }: { pairs?: number | null }) {
  return (
    <Tooltip
      title={
        "Within the ring's own noise of #1 — the gap between the two fitted ratings is " +
        "smaller than the error on that gap, so the order between them is not evidence. " +
        (pairs
          ? `About ${pairs} more round${pairs === 1 ? "" : "s"} head to head would settle it.`
          : "More racing would settle it, but not within a few sessions.")
      }
    >
      <Typography
        variant="caption"
        sx={{ color: "text.disabled", whiteSpace: "nowrap", fontWeight: 600 }}
      >
        ≈#1
      </Typography>
    </Tooltip>
  );
}

function RankGap({ ringRank, pooledRank }: { ringRank: number; pooledRank?: number }) {
  if (!pooledRank || pooledRank === ringRank) return null;
  const up = ringRank < pooledRank;
  const gap = Math.abs(pooledRank - ringRank);
  return (
    <Tooltip
      title={
        up
          ? `Ranks ${gap} place${gap === 1 ? "" : "s"} higher in the ring than its measured Overall does — it beats profiles the raw record rates above it.`
          : `Ranks ${gap} place${gap === 1 ? "" : "s"} lower in the ring than its measured Overall does — the raw record likes it more than its opponents did.`
      }
    >
      <Typography
        variant="caption"
        sx={{ color: up ? "success.main" : "warning.main", whiteSpace: "nowrap" }}
      >
        {up ? "▲" : "▼"}
        {gap}
      </Typography>
    </Tooltip>
  );
}

function StandingHeader({
  id,
  label,
  align,
  orderBy,
  order,
  onSort,
  tip,
}: {
  id: StandingSortKey;
  label: string;
  align?: "right";
  orderBy: StandingSortKey;
  order: "asc" | "desc";
  onSort: (key: StandingSortKey) => void;
  tip?: string;
}) {
  const active = orderBy === id;
  const control = (
    <TableSortLabel active={active} direction={active ? order : "asc"} onClick={() => onSort(id)}>
      {label}
    </TableSortLabel>
  );
  return (
    // Headers stay on one line: 11 columns at a narrow width otherwise wrap mid-word
    // ("W– L–D"), and the table scrolls horizontally inside its own container anyway.
    <TableCell align={align} sortDirection={active ? order : false} sx={{ whiteSpace: "nowrap" }}>
      {tip ? (
        <Tooltip title={tip} arrow enterDelay={300}>
          <span>{control}</span>
        </Tooltip>
      ) : (
        control
      )}
    </TableCell>
  );
}

// Why a profile is in the queue, in words.
const CARD_REASON: Record<string, string> = {
  "overall-rival": "the Overall ranking can't separate it from the #1 yet — this round settles it",
  "pooled-crown": "the all-history crown, coming to take the belt",
  contender: "near the crown — the matchup that can change the answer",
  "limited-data": "could beat the crown at its best, not measured enough yet",
  stale: "confident, but its data has gone stale",
  untested: "never measured under the current methodology",
};

const PRESET_GRID = {
  display: "grid",
  gap: 2,
  gridTemplateColumns: {
    xs: "1fr",
    sm: "repeat(2, minmax(0, 1fr))",
    lg: "repeat(4, minmax(0, 1fr))",
  },
} as const;

const FIELD_GRID = {
  display: "grid",
  gap: 2,
  gridTemplateColumns: {
    xs: "1fr",
    sm: "repeat(2, minmax(0, 1fr))",
    lg: "repeat(4, minmax(0, 1fr))",
  },
} as const;

// A labelled clock input with its explanation attached underneath — on a phone there is
// no hover, so the help has to be on the page, not in a tooltip.
function TimeField({
  label,
  value,
  onChange,
  disabled,
  helper,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  helper?: string;
}) {
  return (
    <TextField
      size="small"
      type="time"
      label={label}
      value={value}
      disabled={disabled}
      helperText={helper}
      onChange={(e) => onChange(e.target.value)}
      InputLabelProps={{ shrink: true }}
      fullWidth
    />
  );
}

function NumField({
  label,
  value,
  onCommit,
  disabled,
  min = 0,
  step = 1,
  helper,
}: {
  label: string;
  value: number;
  onCommit: (v: number) => void;
  disabled?: boolean;
  min?: number;
  step?: number;
  // Plain-English explanation rendered under the field. Not a tooltip: a phone can't
  // hover, and these settings are exactly the ones that need explaining.
  helper?: string;
}) {
  // Local draft so typing doesn't fire a PUT per keystroke — committed on blur/Enter.
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  const commit = () => {
    const n = Number(draft);
    if (Number.isFinite(n) && n !== value) onCommit(Math.max(min, n));
    else setDraft(String(value));
  };
  return (
    <TextField
      size="small"
      type="number"
      label={label}
      value={draft}
      disabled={disabled}
      helperText={helper}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
      }}
      inputProps={{ min, step, inputMode: "numeric" }}
      fullWidth
    />
  );
}

// `median_delta` is stored challenger-minus-holder, which reads backwards next to a
// verdict ("t10ms wins" beside "Δ -3.00"), so the tape states the gap from the winner's
// side — and for a draw, from the challenger's, since neither side is "the winner".
function marginPhrase(m: DuelMatchup): string {
  if (m.median_delta == null) return "no usable margin";
  if (matchOutcome(m) !== "incumbent" && matchOutcome(m) !== "challenger")
    return `challenger Δ ${fmtNum(m.median_delta, 2)}`;
  return `won by ${fmtNum(Math.abs(m.median_delta), 2)} Overall pts`;
}

/**
 * A draw is a verdict — the ring fought this and says the two are equal. An ABORT is the
 * ladder failing to measure anything: the window closed, or the rounds came back with no
 * Overall to compare. They were the same word, so a ledger full of failures read as a
 * field of evenly matched profiles. Derived from the recorded reason so matches written
 * before the distinction existed still read correctly.
 */
function matchOutcome(m: DuelMatchup): "incumbent" | "challenger" | "draw" | "aborted" {
  if (m.verdict === "aborted") return "aborted";
  if (m.verdict === "draw") {
    const reason = (m.reason ?? "").trim().toLowerCase();
    if (reason.startsWith("aborted:") || reason.startsWith("window closed")) return "aborted";
    return "draw";
  }
  return m.verdict as "incumbent" | "challenger";
}

// The verdict of one match, phrased as a result rather than a raw enum.
function VerdictChip({ m }: { m: DuelMatchup }) {
  const result = matchOutcome(m);
  if (result === "aborted")
    return (
      <Tooltip title="No result — the ladder couldn't measure this match. It does not count as a draw, and the pair is not on rematch cooldown.">
        <Chip size="small" label="no result" variant="outlined" color="warning" />
      </Tooltip>
    );
  if (result === "draw")
    return <Chip size="small" label="draw" variant="outlined" color="default" />;
  const winner =
    result === "challenger"
      ? m.challenger_name || m.challenger_label
      : m.incumbent_name || m.incumbent_label;
  const chip = (
    <Chip
      size="small"
      color={m.verdict === "challenger" ? "success" : "primary"}
      label={m.narrow ? `${winner} wins (narrow)` : `${winner} wins`}
      variant={m.narrow ? "outlined" : "filled"}
      icon={<SportsMmaIcon />}
    />
  );
  // A narrow win: the side ahead when the match ended without a statistically clear
  // result. It counts as a win everywhere; the label says how much evidence is behind it.
  return m.narrow ? (
    <Tooltip title="Narrow win — this side was ahead when the match ended, but the margin was not statistically clear. A tiny win is still a win: it counts in the standings, the ratings and the combined ranking.">
      {chip}
    </Tooltip>
  ) : (
    chip
  );
}

// "Why is everything a draw?" — answered on the page instead of left to arithmetic.
//
// Each round won moves the sequential test up by ln(p1/0.5); each round lost moves it down
// by ln((1-p1)/0.5), a BIGGER step. So the round cap and the evidence bar interact: at
// p1=0.70 / alpha=0.05 with a 15-round cap, a winner needs 13 of 15 (87%) — a profile
// genuinely winning 80% of its rounds can never be declared the winner, however many
// nights it runs. That's invisible from the numbers, so the card states it outright and
// warns when the cap is set below the rule's reach.
function DecisionCost({ cfg }: { cfg: DuelConfig }) {
  const d = cfg.decision;
  if (!d) return null;
  if (cfg.method === "margins") {
    return (
      <Alert severity="info" icon={false} sx={{ mt: 2, py: 0.5 }}>
        <Typography variant="caption" component="div">
          <b>What it takes to win a match:</b> {d.streak_pairs ?? "—"} wins in a row, or a
          consistent margin over at least {d.sweep_pairs ?? "—"} rounds. More rounds only ever
          help.
          <HelpTip
            title={`Matches are judged on the size of each round's margin, not just who won it, so a profile that wins by a steady amount is called even when it drops the odd round. Testing after every round inflates false alarms, so the threshold is tightened to ${d.nominal_alpha?.toFixed(4)} (your ${cfg.alpha} error rate ÷ ${d.peek_penalty}), which holds real false verdicts near ${Math.round(cfg.alpha * 100)}%.`}
          />
        </Typography>
      </Alert>
    );
  }
  const impossible = d.wins_needed == null;
  return (
    <Alert
      severity={d.restrictive ? "warning" : "info"}
      icon={false}
      sx={{ mt: 2, py: 0.5 }}
    >
      <Typography variant="caption" component="div">
        <b>What it takes to win a match.</b> The fastest possible verdict is a{" "}
        {d.sweep_pairs}-round clean sweep.{" "}
        {impossible ? (
          <>
            At your {cfg.max_pairs}-round cap <b>no result can ever be decisive</b> — every
            match will be recorded as a draw. Raise the cap above {d.sweep_pairs}, or lower
            the evidence bar.
          </>
        ) : (
          <>
            At your {cfg.max_pairs}-round cap a winner must take{" "}
            <b>
              {d.wins_needed} of {cfg.max_pairs}
            </b>{" "}
            ({Math.round((d.win_rate_needed ?? 0) * 100)}%). Anything closer is a draw
            {d.restrictive
              ? " — that's a near-sweep, so most matches will draw. Raise the round cap (40 gives a winner room at 70%), or lower the evidence bar below."
              : "."}
          </>
        )}
      </Typography>
    </Alert>
  );
}

// ── One color per corner, everywhere ──────────────────────────────────────────────────
//
// Color answers exactly one question in the duel view: WHICH profile. The belt holder is
// blue, the challenger green — in the score, the split bar, the streak, the margin and
// the round-by-round strip, bound to the names by dots. It used to answer two: the live
// scoreboard painted whichever side was LEADING in the theme's primary blue, which is
// also the holder's side color — so a challenger ahead 6–3 showed a blue 6 above a green
// bar, the winner's tally in the other fighter's color. (The bout tape's bar used a third
// scheme again, green/orange.) The lead is carried by weight, dimming and the summary
// sentence, never by switching hues.
const HOLDER_COLOR = "primary.main";
const CHALLENGER_COLOR = "success.main";

function SideDot({ color, right = false }: { color: string; right?: boolean }) {
  return (
    <Box
      component="span"
      sx={{
        display: "inline-block",
        width: 8,
        height: 8,
        borderRadius: "50%",
        bgcolor: color,
        verticalAlign: "middle",
        ...(right ? { ml: 1 } : { mr: 1 }),
      }}
    />
  );
}

// One match on the tape: the two corners, the round scoreline, and how the sequential
// test ended it. The round bar is the actual evidence — each segment is one interleaved
// A/B round that one side won.
function BoutRow({ m }: { m: DuelMatchup }) {
  const total = Math.max(1, m.wins_incumbent + m.wins_challenger);
  const incShare = (m.wins_incumbent / total) * 100;
  return (
    <Box sx={{ py: 1 }}>
      <Stack
        direction={{ xs: "column", md: "row" }}
        spacing={1}
        alignItems={{ xs: "flex-start", md: "center" }}
        justifyContent="space-between"
      >
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="body2" sx={{ fontWeight: 500 }}>
            {m.incumbent_name || m.incumbent_label}{" "}
            <Typography component="span" variant="caption" color="text.secondary">
              (defending)
            </Typography>{" "}
            vs {m.challenger_name || m.challenger_label}
          </Typography>
          {(m.incumbent_name || m.challenger_name) && (
            <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
              {m.incumbent_label} vs {m.challenger_label}
            </Typography>
          )}
        </Box>
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="caption" color="text.secondary">
            {m.pc
              ? `${m.pc.pairs} PC pair${m.pc.pairs === 1 ? "" : "s"}`
              : `${m.wins_incumbent}–${m.wins_challenger} in ${m.pairs} rounds · ${marginPhrase(m)}`}
          </Typography>
          <VerdictChip m={m} />
          {m.lever && (
            <Tooltip
              title={`Seated to measure one lever: ${m.lever.pipe} ${m.lever.field_label} ${String(m.lever.from)} → ${String(m.lever.to)}. Every round is a paired, same-weather reading of that setting alone; the lever ledger on Explore pools it.`}
            >
              <Chip
                size="small"
                variant="outlined"
                color="info"
                label={`lever · ${m.lever.field_label} ${String(m.lever.from)} → ${String(m.lever.to)}`}
              />
            </Tooltip>
          )}
          {(m.max_leg_distance ?? 1) > 1 && (
            <Tooltip
              title={`Fought in the ring with the belt leg every ${m.belt_every} legs, so a challenger leg could be up to ${m.max_leg_distance} legs from the belt leg it was compared against.`}
            >
              <Chip size="small" variant="outlined" label={`≤${m.max_leg_distance} legs apart`} />
            </Tooltip>
          )}
          {(m.weather_shifted_rounds ?? 0) > 0 && (
            <Tooltip
              title={
                `${m.weather_shifted_rounds} of this match's rounds were fought across a ` +
                `measured weather shift (≥${m.weather_shift_threshold ?? 25} severity points ` +
                "between the two legs), so their margins deserve less trust. An audit of the " +
                "shared-weather assumption — the verdict math never reads it."
              }
            >
              <Chip
                size="small"
                variant="outlined"
                color="warning"
                label={`weather ×${m.weather_shifted_rounds}`}
              />
            </Tooltip>
          )}
        </Stack>
      </Stack>
      {!m.pc && <Tooltip
        title={`Round wins — holder ${m.wins_incumbent}, challenger ${m.wins_challenger}. LLR ${fmtNum(
          m.llr_incumbent,
          2
        )} / ${fmtNum(m.llr_challenger, 2)}.`}
      >
        <Box
          sx={{
            mt: 0.5,
            display: "flex",
            height: 6,
            borderRadius: 3,
            overflow: "hidden",
            bgcolor: "action.hover",
          }}
        >
          <Box sx={{ width: `${incShare}%`, bgcolor: HOLDER_COLOR }} />
          <Box sx={{ width: `${100 - incShare}%`, bgcolor: CHALLENGER_COLOR }} />
        </Box>
      </Tooltip>}
      <Typography variant="caption" color="text.secondary">
        {m.reason}
      </Typography>
      {!m.pc && m.median_crown_delta && Object.keys(m.median_crown_delta).length > 0 && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
          Where the margin lived (challenger − holder, median per round):{" "}
          {Object.entries(m.median_crown_delta)
            .map(([k, v]) => `${k} ${v > 0 ? "+" : ""}${fmtNum(v, 1)}`)
            .join(" · ")}
        </Typography>
      )}
    </Box>
  );
}


// ── The match in progress ───────────────────────────────────────────────────────────────
//
// "round 4 (2-1)" told you a match was happening and almost nothing else: not whose wins
// those were, not by how much, not how close a verdict was. All three are the question —
// and a card of correct numbers can still fail to answer it, which is what the first
// scoreboard did: unlabeled fractions ("9 / 3 min · 12 cap", "1/3") and a leader
// highlight in the wrong fighter's color. So now: corner colors bound to the names by
// dots and used for nothing else, a one-sentence answer to "who is winning, by how much?"
// in words, and every tile's numbers labeled with what they are counting toward.
function MatchScoreboard({ live }: { live: DuelLive }) {
  // `pairs` is the wire name (an API key, unchanged); `rounds` is what a person reads.
  const { incumbent, challenger, leader, pairs: rounds } = live;
  const decided = incumbent.wins + challenger.wins;
  // Split of the bar. Level (or nothing yet) sits at the midpoint rather than implying a
  // lead in either direction.
  const share = decided > 0 ? (challenger.wins / decided) * 100 : 50;
  const incName = incumbent.name || incumbent.label || "belt";
  const chaName = challenger.name || challenger.label || "challenger";
  const margin = live.median_margin;

  // The headline, in words. The tiles below carry the mechanics; this is the answer to
  // the only question a live scoreboard is asked, stated so it needs no decoding.
  const summary = (() => {
    if (decided === 0) return "Nothing decided yet — the first rounds are still being measured.";
    const lead =
      leader === "level"
        ? `Dead level at ${incumbent.wins}–${challenger.wins} on rounds`
        : leader === "challenger"
          ? `${chaName} leads ${challenger.wins}–${incumbent.wins} on rounds`
          : `${incName} leads ${incumbent.wins}–${challenger.wins} on rounds`;
    const by =
      margin == null || margin === 0
        ? ""
        : `; a typical round goes to ${margin > 0 ? chaName : incName} by ${fmtNum(
            Math.abs(margin),
            2
          )} Overall points`;
    return `${lead}${by}.`;
  })();

  // A corner: its dot, its name, its tally — always in its OWN color. The trailing side
  // is dimmed and lighter; the hue never moves, because color says who, not who's ahead.
  const side = (name: string, wins: number, color: string, dim: boolean, align: "left" | "right") => (
    <Box sx={{ textAlign: align, minWidth: 0, flex: 1 }}>
      <Typography
        variant="body2"
        noWrap
        sx={{ fontWeight: dim ? 500 : 700, color: dim ? "text.secondary" : "text.primary" }}
      >
        {align === "left" && <SideDot color={color} />}
        {name}
        {align === "right" && <SideDot color={color} right />}
      </Typography>
      <Typography
        variant="h4"
        sx={{
          lineHeight: 1.1,
          color,
          opacity: dim ? 0.5 : 1,
          fontWeight: dim ? 400 : 700,
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {wins}
      </Typography>
    </Box>
  );

  return (
    <Box sx={{ mt: 2, p: 2, borderRadius: 1, border: 1, borderColor: "divider" }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.5 }}>
        <Chip size="small" label={`Match ${live.bout}`} />
        <Typography variant="caption" color="text.secondary" sx={{ flexGrow: 1 }}>
          round {rounds + 1} in progress
        </Typography>
        <Tooltip title="Why this profile is in the ring at all.">
          <Typography variant="caption" color="text.secondary" noWrap sx={{ maxWidth: "50%" }}>
            {challenger.why}
          </Typography>
        </Tooltip>
      </Stack>

      <Stack direction="row" spacing={2} alignItems="flex-end">
        {side(`${incName} (belt)`, incumbent.wins, HOLDER_COLOR, leader === "challenger", "left")}
        <Typography variant="caption" color="text.secondary" sx={{ pb: 1 }}>
          vs
        </Typography>
        {side(chaName, challenger.wins, CHALLENGER_COLOR, leader === "incumbent", "right")}
      </Stack>

      {/* The split of round wins, in the corners' own colors: left the holder, right the
          challenger — the widths are the lead, so the hues never need to move. */}
      <Box
        sx={{
          mt: 1, height: 8, borderRadius: 4, overflow: "hidden", display: "flex",
          bgcolor: "action.hover",
        }}
      >
        <Box sx={{ width: `${100 - share}%`, bgcolor: HOLDER_COLOR }} />
        <Box sx={{ width: `${share}%`, bgcolor: CHALLENGER_COLOR }} />
      </Box>

      <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
        {summary}
      </Typography>

      {/* The shared-weather audit: a round's two legs run back to back precisely so they
          meet the same conditions, and each leg's measured severity now checks that
          instead of assuming it. Shown only when a round actually shifted. */}
      {(live.weather?.shifted_rounds ?? 0) > 0 && (
        <Tooltip
          title={
            "Each leg is stamped with its measured weather severity (0–100 against recent " +
            "history); a round whose two legs differ by " +
            `${live.weather?.threshold ?? 25}+ points was fought across changing conditions. ` +
            "Those rounds still count exactly as before — this flags which margins to trust less."
          }
        >
          <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
            {live.weather!.shifted_rounds} round{live.weather!.shifted_rounds === 1 ? "" : "s"} fought
            across a weather shift (max {live.weather!.max_shift ?? "—"} severity pts between legs).
          </Typography>
        </Tooltip>
      )}

      <Stack direction="row" spacing={2} sx={{ mt: 1 }} flexWrap="wrap" useFlexGap>
        <Tooltip title="The median Overall-point gap across the rounds so far. This — not the round count — is what the verdict is decided on, because it keeps the size of each win instead of throwing it away.">
          <Box>
            <Typography variant="caption" color="text.secondary">
              Typical round margin
            </Typography>
            <Typography
              variant="body1"
              sx={{
                lineHeight: 1.3,
                color:
                  margin == null || margin === 0
                    ? "text.primary"
                    : margin > 0
                      ? CHALLENGER_COLOR
                      : HOLDER_COLOR,
              }}
            >
              {margin == null ? "—" : `${fmtNum(Math.abs(margin), 2)} pts`}
              {margin != null && (
                <Typography component="span" variant="caption" color="text.secondary">
                  {" "}
                  {margin > 0 ? `to ${chaName}` : margin < 0 ? `to ${incName}` : "· level"}
                </Typography>
              )}
            </Typography>
          </Box>
        </Tooltip>

        <Tooltip
          title={`A match can't be called before ${live.min_pairs} rounds; if it reaches ${live.max_pairs} still undecided it's recorded a draw.`}
        >
          <Box>
            <Typography variant="caption" color="text.secondary">
              Rounds
            </Typography>
            <Typography variant="body1" sx={{ lineHeight: 1.3 }}>
              {rounds} of {live.max_pairs}
              <Typography component="span" variant="caption" color="text.secondary">
                {" "}
                · a call needs {live.min_pairs}+
              </Typography>
            </Typography>
          </Box>
        </Tooltip>

        <Tooltip
          title={`${live.streak.needed} round wins in a row end the match on the spot, whatever the score — a clean run is worth more than a long scrappy one. This is the current run.`}
        >
          <Box>
            <Typography variant="caption" color="text.secondary">
              Win streak
            </Typography>
            <Typography variant="body1" sx={{ lineHeight: 1.3 }}>
              {live.streak.length} of {live.streak.needed}
              {live.streak.side && (
                <Typography
                  component="span"
                  variant="caption"
                  sx={{
                    color: live.streak.side === "challenger" ? CHALLENGER_COLOR : HOLDER_COLOR,
                  }}
                >
                  {" "}
                  {live.streak.side === "challenger" ? chaName : incName}
                </Typography>
              )}
            </Typography>
          </Box>
        </Tooltip>

        {live.p_value != null && (
          <Tooltip
            title={`How unlikely this run of margins would be if the two profiles were actually equal — smaller is stronger. The match is called the moment it drops to ${live.alpha} or below (already corrected for checking after every round).`}
          >
            <Box>
              <Typography variant="caption" color="text.secondary">
                Proof so far
              </Typography>
              <Typography
                variant="body1"
                sx={{ lineHeight: 1.3, fontWeight: live.p_value <= live.alpha ? 700 : 400 }}
              >
                p {fmtNum(live.p_value, 3)}
                <Typography component="span" variant="caption" color="text.secondary">
                  {" "}
                  · needs ≤ {fmtNum(live.alpha, 3)}
                  {live.p_value <= live.alpha ? " — reached" : ""}
                </Typography>
              </Typography>
            </Box>
          </Tooltip>
        )}
      </Stack>

      {/* Every round so far, in order, mirrored around a centre line — a steady lead and
          one lucky round look nothing alike, and the median alone can't tell them apart. */}
      {live.margins.length > 1 && (
        <>
          <Box sx={{ position: "relative", height: 30, mt: 1, display: "flex", gap: "2px" }}>
            <Box
              sx={{
                position: "absolute", left: 0, right: 0, top: "50%",
                borderTop: "1px dashed", borderColor: "divider", pointerEvents: "none",
              }}
            />
            {live.margins.map((m, i) => (
              <Tooltip
                key={i}
                title={`round ${rounds - live.margins.length + i + 1}: ${
                  m === 0
                    ? "dead level"
                    : `${m > 0 ? chaName : incName} won by ${fmtNum(Math.abs(m), 2)}`
                }`}
              >
                <Box sx={{ flex: 1, minWidth: 3, position: "relative" }}>
                  <Box
                    sx={{
                      position: "absolute", left: 0, right: 0, borderRadius: 0.5,
                      bgcolor: m > 0 ? CHALLENGER_COLOR : HOLDER_COLOR, opacity: 0.9,
                      height: `${Math.min(50, 14 + Math.abs(m) * 16)}%`,
                      ...(m > 0 ? { bottom: "50%" } : { top: "50%" }),
                    }}
                  />
                </Box>
              </Tooltip>
            ))}
          </Box>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
            Round by round: <SideDot color={CHALLENGER_COLOR} />
            {chaName} up · <SideDot color={HOLDER_COLOR} />
            {incName} down — taller = won by more.
          </Typography>
        </>
      )}
    </Box>
  );
}

// ── The ring: the belt against several seats at once ────────────────────────────────
//
// The session runs as cycles: a belt leg, then `belt_every − 1` challenger legs (the seats
// taking turns), then the belt leg that closes the cycle and opens the next. Each
// challenger leg becomes one margin against the mean of the belt legs flanking it. The
// board shows exactly that: the legs in run order (tall = belt) with each leg's measured
// weather under it, then one row per seated match — because "who is winning?" is now a
// question with several answers at once, and each needs its own tally.
const SEAT_COLORS = [
  CHALLENGER_COLOR,
  "secondary.main",
  "warning.main",
  "info.main",
  "error.main",
  "text.secondary",
];

function LegStrip({
  legs,
  seats,
  reference,
}: {
  legs: DuelLeg[];
  seats: DuelLive[];
  reference?: DuelLive["reference"];
}) {
  const colorOf = (fp: string) => {
    const i = seats.findIndex((s) => s.challenger.fingerprint === fp);
    if (i >= 0) return SEAT_COLORS[i % SEAT_COLORS.length];
    return fp === reference?.fingerprint ? HOLDER_COLOR : "text.disabled";
  };
  // Height is the leg's Overall, scaled to the spread of the legs on the strip — so a
  // challenger leg standing above the belt legs beside it IS the round it won, visible
  // without a tooltip. The strip used to encode role as height, which drew every belt
  // leg tall and every seat leg short whatever they measured, so the picture said nothing
  // about how the profiles compared. Role is carried by color (and the belt's cap).
  const usable = legs.map((l) => l.overall).filter((v): v is number => v != null);
  const lo = usable.length ? Math.min(...usable) : 0;
  const hi = usable.length ? Math.max(...usable) : 0;
  const MIN_H = 6;
  const MAX_H = 26;
  const heightOf = (v: number | null) => {
    if (v == null) return MIN_H;
    if (hi <= lo) return (MIN_H + MAX_H) / 2;
    return MIN_H + ((v - lo) / (hi - lo)) * (MAX_H - MIN_H);
  };
  return (
    <Box sx={{ mb: 1 }}>
      <Box sx={{ display: "flex", gap: "3px", alignItems: "flex-end", height: MAX_H + 8 }}>
        {legs.map((leg) => (
          <Tooltip
            key={leg.index}
            title={
              `Leg ${leg.index} · ${leg.name || leg.label || leg.fingerprint.slice(0, 8)}` +
              `${leg.role === "belt" ? " (belt)" : ""} · Overall ${
                leg.pc_only ? "measured on the PC" : leg.overall == null ? "unusable" : fmtNum(leg.overall, 1)
              }${leg.severity != null ? ` · weather ${Math.round(leg.severity)}/100` : ""}`
            }
          >
            <Box
              sx={{
                flex: 1, minWidth: 6, display: "flex", flexDirection: "column",
                justifyContent: "flex-end", gap: "2px",
              }}
            >
              <Box
                sx={{
                  height: heightOf(leg.overall),
                  borderRadius: 0.5,
                  bgcolor: colorOf(leg.fingerprint),
                  opacity: leg.overall == null && !leg.pc_only ? 0.25 : 0.9,
                  borderTop: leg.role === "belt" ? 2 : 0,
                  borderColor: "common.white",
                }}
              />
              <Box
                sx={{
                  height: 4,
                  borderRadius: 2,
                  bgcolor: "warning.main",
                  opacity: leg.severity == null ? 0 : 0.15 + 0.85 * Math.min(1, leg.severity / 100),
                }}
              />
            </Box>
          </Tooltip>
        ))}
      </Box>
      <Typography variant="caption" color="text.secondary">
        Legs in run order ·{" "}
        {usable.length === 0 ? "" : "height = that leg's Overall"}
        {usable.length > 1 && hi > lo ? ` (${fmtNum(lo, 1)}–${fmtNum(hi, 1)})` : ""}
        {usable.length === 0 ? "" : " · "}
        <SideDot color={HOLDER_COLOR} />
        belt legs carry a white cap
        {usable.length === 0 ? "." : " · the bar under each leg is its measured weather."}
      </Typography>
    </Box>
  );
}

// ── Per-profile status: which profile is on the firewall, and how far its leg has got ──
//
// The board used to mark a *seat* as "measuring", which said nothing while the belt's own
// leg ran (the belt is not a seat) and never moved: a reader could not tell which of three
// names was actually being measured, or whether the measurement was ten seconds or two
// minutes in. Each participant now carries its own bar. The one whose leg is in flight
// shows the run's real progress — the same counter, measured per-iteration cost and
// countdown the jobs feed reports for that chunk, so the two can never disagree — and
// says "applying" while the profile is still being written to the firewall. The rest
// stand idle at zero, which is the honest reading: nothing of theirs is running.
const IDLE_JOB: Job = {
  id: "", kind: "", label: "", status: "running", current: null, total: null,
  message: null, error: null, href: null, started_at: "", finished_at: null,
};

function ProfileLegBar({
  fingerprint,
  leg,
  color,
}: {
  fingerprint: string | null | undefined;
  leg: DuelLegInFlight | null | undefined;
  color: string;
}) {
  const active = !!leg && !!fingerprint && leg.fingerprint === fingerprint;
  const run = active ? leg?.run ?? null : null;
  const running = !!run && run.status === "running";
  const finished = !!run && run.status !== "running";
  // One hook call whatever the state: a job for the run in flight, or an idle stand-in.
  const job: Job = running ? { ...IDLE_JOB, ...run, status: "running" } : IDLE_JOB;
  const { determinate, pct } = useSmoothProgress(job);

  let variant: "determinate" | "indeterminate" = "determinate";
  let value = 0;
  let caption: ReactNode = "waiting";
  if (active && !run) {
    variant = "indeterminate";
    caption = leg?.phase === "measuring" ? "starting the run…" : "applying to the firewall…";
  } else if (running) {
    variant = determinate ? "determinate" : "indeterminate";
    value = pct;
    const total = run!.total ?? 0;
    const cur = Math.min((run!.current ?? 0) + 1, total || 1);
    caption = (
      <>
        measuring · iteration {cur}/{total || "?"}
        {run!.eta_ms != null && !run!.queued ? (
          <>
            {" · "}
            <Countdown etaMs={run!.eta_ms} basis={run!.eta_basis} />
          </>
        ) : null}
      </>
    );
  } else if (finished) {
    value = 100;
    caption = run!.status === "finished" ? "measured · scoring the leg" : "leg failed · re-running";
  }
  return (
    <Box sx={{ mt: 0.5, opacity: active ? 1 : 0.55 }}>
      <LinearProgress
        variant={variant}
        value={value}
        sx={{
          height: 5,
          borderRadius: 1,
          bgcolor: "action.hover",
          "& .MuiLinearProgress-bar": { bgcolor: color },
        }}
      />
      <Typography variant="caption" color={active ? "text.primary" : "text.secondary"} component="div">
        {caption}
      </Typography>
    </Box>
  );
}

function SeatRow({
  board,
  color,
  incName,
  leg,
}: {
  board: DuelLive;
  color: string;
  incName: string;
  leg?: DuelLegInFlight | null;
}) {
  const cha = board.challenger;
  const inc = board.incumbent;
  const chaName = cha.name || cha.label || "challenger";
  const margin = board.median_margin;
  const tooEarly = board.pairs < board.min_pairs;
  return (
    <Box sx={{ pt: 1, mt: 1, borderTop: 1, borderColor: "divider" }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
        <Typography variant="body2" sx={{ fontWeight: 700 }}>
          <SideDot color={color} />
          {chaName}
        </Typography>
        <Chip size="small" label={`Match ${board.bout}`} sx={{ height: 20 }} />
        {(board.sessions?.length ?? 0) > 1 && (
          <Tooltip title={`Resumed from session #${board.sessions![board.sessions!.length - 2]} with its rounds carried over.`}>
            <Chip size="small" variant="outlined" color="info" label="resumed" sx={{ height: 20 }} />
          </Tooltip>
        )}
        <Tooltip title="Why this profile is in the ring at all.">
          <Typography variant="caption" color="text.secondary" noWrap sx={{ flexGrow: 1, minWidth: 0 }}>
            {cha.why}
          </Typography>
        </Tooltip>
      </Stack>
      <ProfileLegBar fingerprint={cha.fingerprint} leg={leg} color={color} />
      <Stack direction="row" spacing={2} sx={{ mt: 0.5 }} flexWrap="wrap" useFlexGap alignItems="baseline">
        <Tooltip title={`Rounds won: belt ${inc.wins}, challenger ${cha.wins}. A call needs ${board.min_pairs}+ rounds; ${board.max_pairs} undecided is a draw.`}>
          <Typography variant="body2">
            <b>{inc.wins}–{cha.wins}</b>{" "}
            <Typography component="span" variant="caption" color="text.secondary">
              belt–challenger · {board.pairs} rounds
            </Typography>
          </Typography>
        </Tooltip>
        <Tooltip title="Median Overall-point margin so far, signed from the challenger's side. This is what the verdict is decided on.">
          <Typography
            variant="body2"
            sx={{ color: margin == null || margin === 0 ? "text.primary" : margin > 0 ? color : HOLDER_COLOR }}
          >
            {margin == null ? "—" : `${margin > 0 ? "+" : ""}${fmtNum(margin, 2)}`}{" "}
            <Typography component="span" variant="caption" color="text.secondary">
              typical margin
            </Typography>
          </Typography>
        </Tooltip>
        <Tooltip title={`${board.streak.needed} wins in a row end the match on the spot.`}>
          <Typography variant="body2">
            {board.streak.length} of {board.streak.needed}{" "}
            <Typography component="span" variant="caption" color="text.secondary">
              streak{board.streak.side ? ` · ${board.streak.side === "challenger" ? chaName : incName}` : ""}
            </Typography>
          </Typography>
        </Tooltip>
        {tooEarly ? (
          <Tooltip title={`A match can't be called before ${board.min_pairs} rounds, however the early ones went. The p-value below that is not informative, so it isn't shown.`}>
            <Typography variant="body2" color="text.secondary">
              too early to call{" "}
              <Typography component="span" variant="caption" color="text.secondary">
                · {board.min_pairs - board.pairs} more round{board.min_pairs - board.pairs === 1 ? "" : "s"} before a call
              </Typography>
            </Typography>
          </Tooltip>
        ) : board.p_value != null ? (
          <Tooltip title={`How unlikely this run of margins would be if the two were equal. Called at ${fmtNum(board.alpha, 3)} or below.`}>
            <Typography variant="body2" sx={{ fontWeight: board.p_value <= board.alpha ? 700 : 400 }}>
              p {fmtNum(board.p_value, 3)}{" "}
              <Typography component="span" variant="caption" color="text.secondary">
                needs ≤ {fmtNum(board.alpha, 3)}
                {board.p_value <= board.alpha ? " — reached" : ""}
              </Typography>
            </Typography>
          </Tooltip>
        ) : null}
        {(board.weather?.shifted_rounds ?? 0) > 0 && (
          <Tooltip title="Rounds whose challenger leg and belt leg differed by a measurable weather shift. They still count; trust those margins less.">
            <Chip size="small" variant="outlined" color="warning" label={`weather ×${board.weather!.shifted_rounds}`} sx={{ height: 20 }} />
          </Tooltip>
        )}
      </Stack>
      {board.margins.length > 0 && (
        <Box sx={{ position: "relative", height: 22, mt: 0.5, display: "flex", gap: "2px" }}>
          <Box
            sx={{
              position: "absolute", left: 0, right: 0, top: "50%",
              borderTop: "1px dashed", borderColor: "divider", pointerEvents: "none",
            }}
          />
          {board.margins.map((m, i) => {
            const dist = board.leg_distances?.[i];
            return (
              <Tooltip
                key={i}
                title={`round ${board.pairs - board.margins.length + i + 1}: ${
                  m === 0 ? "dead level" : `${m > 0 ? chaName : incName} by ${fmtNum(Math.abs(m), 2)}`
                }${dist != null && dist > 1 ? ` · ${dist} legs from the belt` : ""}`}
              >
                <Box sx={{ flex: 1, minWidth: 3, position: "relative" }}>
                  <Box
                    sx={{
                      position: "absolute", left: 0, right: 0, borderRadius: 0.5,
                      bgcolor: m > 0 ? color : HOLDER_COLOR, opacity: 0.9,
                      height: `${Math.min(50, 14 + Math.abs(m) * 16)}%`,
                      ...(m > 0 ? { bottom: "50%" } : { top: "50%" }),
                    }}
                  />
                </Box>
              </Tooltip>
            );
          })}
        </Box>
      )}
    </Box>
  );
}

// ── Where things stand: every profile in the ring on ONE scale ──────────────────────
//
// The board shows each seat's tally, margin, streak and p-value, and the reported
// failure was that a person still could not see how the three profiles in the ring
// stood against each other — every number was relative to the belt and none of them
// was drawn. This is the reading: a number line in Overall points with the belt at 0,
// each seat placed at its median margin with the spread of its rounds behind it, then
// the order that implies (best first) and one sentence per seat saying whether it is
// ahead or behind, by how much, and whether that is settled yet. Seats are only ever
// measured against the belt, so two seats' order against each other is inferred through
// it — and the caption says so rather than letting the picture claim a head-to-head.
function RingStanding({
  seats,
  readings,
  belt,
  legs,
}: {
  seats: DuelLive[];
  readings: SeatReading[];
  belt: { name: string; fingerprint: string | null };
  legs?: DuelLeg[];
}) {
  const span = ringSpan(readings);
  const x = (v: number) => 50 + (50 * v) / span;
  const { order, inferred } = ringOrder(readings, belt);
  const medians = legs && legs.length ? legMedians(legs) : null;
  const beltMedian = belt.fingerprint && medians ? medians.get(belt.fingerprint) : undefined;
  const colorOf = (fp: string | null) => {
    const i = seats.findIndex((s) => s.challenger.fingerprint === fp);
    return i >= 0 ? SEAT_COLORS[i % SEAT_COLORS.length] : HOLDER_COLOR;
  };
  const measured = readings.filter((r) => r.margin != null);
  return (
    <Box sx={{ mt: 2, mb: 1 }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.5 }}>
        <Typography variant="body2" sx={{ fontWeight: 700 }}>
          Where things stand
        </Typography>
        <HelpTip title="Every profile in the ring on one scale: Overall points relative to the belt, which sits at 0. A seat's dot is its typical (median) round margin so far; the line behind it spans its best and worst round. Right of the belt is better. The order below is read off the same numbers — seats are only measured against the belt, so their order against each other is inferred through it." />
      </Stack>

      {/* The number line. One row per seat so labels never collide; the belt is the
          shared zero line running through all of them. */}
      <Box sx={{ position: "relative", pt: 0.5, pb: 2.25 }}>
        <Box
          sx={{
            position: "absolute", top: 0, bottom: 18, left: "50%", borderLeft: "2px solid",
            borderColor: HOLDER_COLOR, opacity: 0.8, pointerEvents: "none",
          }}
        />
        {readings.map((r) => {
          const color = colorOf(r.fingerprint);
          const m = r.margin;
          return (
            <Box key={r.fingerprint ?? r.name} sx={{ position: "relative", height: 40 }}>
              {/* The label lives in its own line above the track, on the dot's side of
                  the belt line and clamped to the card — a label anchored to the dot
                  ran off the edge on a phone whenever a margin was large. */}
              {m != null && (
                <Typography
                  variant="caption"
                  noWrap
                  component="div"
                  sx={{
                    position: "absolute", top: 0, left: 0, right: 0, lineHeight: "16px",
                    textAlign: m >= 0 ? "right" : "left", color, fontWeight: 600,
                    pr: m >= 0 ? 0 : "52%", pl: m >= 0 ? "52%" : 0,
                  }}
                >
                  {r.name} {m > 0 ? "+" : ""}{fmtNum(m, 2)}
                </Typography>
              )}
              <Box
                sx={{
                  position: "absolute", left: 0, right: 0, top: 28,
                  borderTop: "1px solid", borderColor: "divider", opacity: 0.6,
                }}
              />
              {m == null ? (
                <Typography
                  variant="caption"
                  color="text.secondary"
                  sx={{ position: "absolute", left: "50%", top: 28, transform: "translate(6px, -50%)" }}
                >
                  <SideDot color={color} />
                  {r.name} · no rounds yet
                </Typography>
              ) : (
                <Tooltip
                  title={`${r.name}: typical round margin ${m > 0 ? "+" : ""}${fmtNum(m, 2)} vs the belt over ${r.rounds} round${r.rounds === 1 ? "" : "s"}${
                    r.lo != null && r.hi != null && r.lo !== r.hi
                      ? ` · rounds ranged ${r.lo > 0 ? "+" : ""}${fmtNum(r.lo, 2)} to ${r.hi > 0 ? "+" : ""}${fmtNum(r.hi, 2)}`
                      : ""
                  }`}
                >
                  <Box sx={{ position: "absolute", left: 0, right: 0, top: 16, height: 24 }}>
                    {r.lo != null && r.hi != null && (
                      <Box
                        sx={{
                          position: "absolute", top: "50%", height: 4, mt: "-2px", borderRadius: 2,
                          left: `${Math.min(x(r.lo), x(r.hi))}%`,
                          width: `${Math.abs(x(r.hi) - x(r.lo))}%`,
                          bgcolor: color, opacity: 0.3,
                        }}
                      />
                    )}
                    <Box
                      sx={{
                        position: "absolute", top: "50%", left: `${x(m)}%`, width: 12, height: 12,
                        borderRadius: "50%", bgcolor: color, transform: "translate(-50%, -50%)",
                        border: "2px solid", borderColor: "background.paper",
                      }}
                    />
                  </Box>
                </Tooltip>
              )}
            </Box>
          );
        })}
        {/* Axis */}
        <Typography variant="caption" color="text.secondary" sx={{ position: "absolute", left: 0, bottom: 0 }}>
          −{fmtNum(span, 1)} worse
        </Typography>
        <Typography
          variant="caption"
          sx={{ position: "absolute", left: "50%", bottom: 0, transform: "translateX(-50%)", color: HOLDER_COLOR, fontWeight: 600 }}
          noWrap
        >
          {belt.name} (belt)
        </Typography>
        <Typography variant="caption" color="text.secondary" sx={{ position: "absolute", right: 0, bottom: 0 }}>
          +{fmtNum(span, 1)} better
        </Typography>
      </Box>

      {/* The order, best first, and what it rests on. */}
      {measured.length > 0 && (
        <Typography variant="body2" sx={{ mt: 0.5 }}>
          <Typography component="span" variant="caption" color="text.secondary">
            On the rounds so far:{" "}
          </Typography>
          {order.map((e, i) => (
            <Typography component="span" variant="body2" key={e.fingerprint ?? e.name}>
              {i > 0 && (
                <Typography component="span" variant="caption" color="text.secondary">
                  {"  ›  "}
                </Typography>
              )}
              <SideDot color={e.isBelt ? HOLDER_COLOR : colorOf(e.fingerprint)} />
              <b>{e.name}</b>
              {e.isBelt ? (
                <Typography component="span" variant="caption" color="text.secondary">
                  {" "}(belt{beltMedian ? ` · Overall ${fmtNum(beltMedian.median, 1)} over ${beltMedian.n} leg${beltMedian.n === 1 ? "" : "s"}` : ""})
                </Typography>
              ) : (
                <Typography component="span" variant="caption" color="text.secondary">
                  {" "}({e.relative > 0 ? "+" : ""}{fmtNum(e.relative, 2)})
                </Typography>
              )}
            </Typography>
          ))}
          {inferred && (
            <Typography component="span" variant="caption" color="text.secondary">
              {" "}— the seats never meet each other, so their order against one another is inferred through the belt.
            </Typography>
          )}
        </Typography>
      )}
      <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 3 }}>
        {readings.map((r) => (
          <Typography
            component="li"
            variant="caption"
            key={r.fingerprint ?? r.name}
            sx={{
              color: r.verdict === "called" ? "text.primary" : "text.secondary",
              fontWeight: r.verdict === "called" ? 600 : 400,
            }}
          >
            {r.sentence}
          </Typography>
        ))}
      </Box>
    </Box>
  );
}

// The session's exploration share: how much of the window went to Explore's bets, and which.
function ExploreShareLine({ explore }: { explore: DuelExplore }) {
  const min = (s: number) => Math.round(s / 60);
  const bets = explore.bets ?? [];
  return (
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mt: 1 }}>
      <Chip
        size="small"
        variant="outlined"
        sx={{ height: 20 }}
        label={`exploring ${Math.round(explore.share * 1000) / 10}% · ${min(explore.spent_s)}/${min(explore.budget_s)} min`}
      />
      {bets.map((b) => (
        <Tooltip
          key={b.test_id ?? b.label}
          title={`${b.summary || b.label}${b.predicted != null ? ` · predicted ${b.predicted.toFixed(1)}` : ""} · ${b.iterations} iterations`}
        >
          <Chip
            size="small"
            sx={{ height: 20, maxWidth: 260 }}
            color={b.status === "complete" ? "success" : b.status === "failed" ? "error" : "default"}
            label={`${b.kind === "mature" ? "mature · " : ""}${b.label} · ${b.status ?? "queued"}`}
          />
        </Tooltip>
      ))}
      {bets.length === 0 && explore.note && (
        <Typography variant="caption" color="text.secondary">
          {explore.note}
        </Typography>
      )}
      <HelpTip title="A share of every session's window goes to Explore. Its turns alternate: a bet — the untried profile Explore would back, not merely look at — then a top-up (marked 'mature') of the thinnest profile whose ceiling still reaches the crown, so the thin profiles the bets mint get settled rather than only added to. Each is paced across the window, runs as an ordinary profile test, and once it lands the ring re-reads the field so the profile can be duelled the same session." />
    </Stack>
  );
}

// When the PC decides, a match is its back-to-back page loads and nothing the NAS scored.
function PcRingBoard({ live, incName }: { live: DuelLive; incName: string }) {
  const leg = live.leg ?? null;
  return (
    <Box sx={{ mt: 2, p: 2, borderRadius: 1, border: 1, borderColor: "divider" }}>
      <Typography variant="body2" sx={{ fontWeight: 700 }}>
        <SideDot color={HOLDER_COLOR} />
        {incName} (defending)
      </Typography>
      <ProfileLegBar fingerprint={live.reference?.fingerprint ?? null} leg={leg} color={HOLDER_COLOR} />
      {(live.seats ?? []).map((b, i) => {
        const color = SEAT_COLORS[i % SEAT_COLORS.length];
        const pairs = b.pc?.pairs ?? 0;
        return (
          <Box key={b.challenger.fingerprint ?? i} sx={{ pt: 1, mt: 1, borderTop: 1, borderColor: "divider" }}>
            <Typography variant="body2" sx={{ fontWeight: 700 }}>
              <SideDot color={color} />
              {b.challenger.name || b.challenger.label || "challenger"}
            </Typography>
            <ProfileLegBar fingerprint={b.challenger.fingerprint} leg={leg} color={color} />
            <Typography variant="body2">
              {pairs === 0 ? "No finished back-to-back pair on the PC yet." : `So far on the PC: ${b.pc!.detail}.`}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {b.challenger.why}
            </Typography>
          </Box>
        );
      })}
      {live.legs && live.legs.length > 0 && (
        <Box sx={{ mt: 1 }}>
          <LegStrip legs={live.legs} seats={live.seats ?? []} reference={live.reference} />
        </Box>
      )}
    </Box>
  );
}

function RingBoard({ live }: { live: DuelLive }) {
  const seats = live.seats ?? [];
  const incName =
    live.reference?.name || live.reference?.label || live.incumbent.name || live.incumbent.label || "belt";
  if (live.design?.pc_decides) return <PcRingBoard live={live} incName={incName} />;
  // A single seat keeps the full one-match scoreboard, with the leg strip above it when
  // the ring reports one. Sessions recorded by the pair engine carry neither.
  const leg = live.leg ?? null;
  if (seats.length <= 1) {
    const board = seats[0] ?? live;
    const chaName = board.challenger.name || board.challenger.label || "challenger";
    return (
      <Box>
        {live.legs && live.legs.length > 0 && (
          <Box sx={{ mt: 2 }}>
            <LegStrip legs={live.legs} seats={seats} reference={live.reference} />
          </Box>
        )}
        {leg && (
          <Stack direction={{ xs: "column", sm: "row" }} spacing={{ xs: 0.5, sm: 2 }} sx={{ mt: 1 }}>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography variant="caption" sx={{ fontWeight: 700 }} noWrap>
                <SideDot color={HOLDER_COLOR} />
                {incName} (belt)
              </Typography>
              <ProfileLegBar fingerprint={live.reference?.fingerprint ?? board.incumbent.fingerprint} leg={leg} color={HOLDER_COLOR} />
            </Box>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography variant="caption" sx={{ fontWeight: 700 }} noWrap>
                <SideDot color={CHALLENGER_COLOR} />
                {chaName}
              </Typography>
              <ProfileLegBar fingerprint={board.challenger.fingerprint} leg={leg} color={CHALLENGER_COLOR} />
            </Box>
          </Stack>
        )}
        <MatchScoreboard live={board} />
      </Box>
    );
  }
  const d = live.design;
  const readings = seats.map((b) => readSeat(b, incName));
  return (
    <Box sx={{ mt: 2, p: 2, borderRadius: 1, border: 1, borderColor: "divider" }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <Typography variant="body2" sx={{ fontWeight: 700 }}>
          <SideDot color={HOLDER_COLOR} />
          {incName} (belt)
        </Typography>
        <Typography variant="caption" color="text.secondary">
          defends {seats.length} seats at once
        </Typography>
        {d && (
          <Chip
            size="small"
            variant="outlined"
            sx={{ height: 20 }}
            label={`belt every ${d.belt_every} legs${d.browser_only ? " · browser-only" : ""}`}
          />
        )}
        <HelpTip title="A cycle is a belt leg, then the seats' legs in turn, then the belt leg that closes it. Each challenger leg becomes one margin against the mean of the belt legs flanking it, so every seat is measured in the same weather window. Each name's bar shows whether that profile is the one on the firewall right now, and how far its run has got." />
      </Stack>
      <ProfileLegBar fingerprint={live.reference?.fingerprint ?? live.incumbent.fingerprint} leg={leg} color={HOLDER_COLOR} />
      <RingStanding
        seats={seats}
        readings={readings}
        belt={{ name: incName, fingerprint: live.reference?.fingerprint ?? live.incumbent.fingerprint }}
        legs={live.legs}
      />
      {live.legs && live.legs.length > 0 && (
        <Box sx={{ mt: 1 }}>
          <LegStrip legs={live.legs} seats={seats} reference={live.reference} />
        </Box>
      )}
      {seats.map((b, i) => (
        <SeatRow
          key={b.challenger.fingerprint ?? String(i)}
          board={b}
          color={SEAT_COLORS[i % SEAT_COLORS.length]}
          incName={incName}
          leg={leg}
        />
      ))}
    </Box>
  );
}

// ── The crown, and the ring's #1 beside it ──────────────────────────────────────────
//
// One chain names the best profile: the crown. It stands in the ring and changes hands
// only when a challenger beats it in a match (a narrow win counts, a draw keeps it), and
// the title the ring replays starts from the crown itself, so the two can no longer name
// different profiles. The ring's #1 by fitted rating is evidence beside it, not a rival
// claim: when it is a different profile it is the crown's next challenger. The pooled
// all-time Overall used to sit here as a third "claim to best"; it is the observational
// record, not a claim the ring answers, and it read as a contradiction on the crown card.
function CrownClaims({
  table,
  crowns,
  live,
}: {
  table: DuelStandings | null;
  crowns: CrownsOut | null;
  live: DuelLive | null | undefined;
}) {
  const nameOf = (x: { name?: string | null; label?: string | null; fingerprint?: string | null } | null) =>
    x ? x.name || x.label || (x.fingerprint ? x.fingerprint.slice(0, 8) : null) : null;
  const rows = table?.standings ?? [];
  const belt = table?.belt ?? (table?.champion?.holds_belt ? table.champion : null);
  const crownFp = crowns?.governing?.fingerprint ?? belt?.fingerprint ?? null;
  const crownRow = rows.find((r) => r.fingerprint === crownFp) ?? (belt?.fingerprint === crownFp ? belt : null);
  const crownName = crownRow ? nameOf(crownRow) : crownFp ? crownFp.slice(0, 8) : null;
  const leader = rows[0] ?? null;
  const leaderFp = leader?.fingerprint ?? null;
  const leaderName = nameOf(leader);
  const shown = [crownFp, leaderFp].filter((fp): fp is string => !!fp);
  // Each one's price against the field's fastest FCP and LCP (same-era pooled runs) —
  // evidence about speed, not the ring's budget check, which crowning applies on its own.
  const gaps = useFastestGaps(shown);
  if (!crownFp || !crownName) return null;

  const same = !leaderFp || leaderFp === crownFp;
  const liveTesting =
    live && leaderFp && !same &&
    new Set([live.incumbent.fingerprint, live.challenger.fingerprint]).has(crownFp) &&
    new Set([live.incumbent.fingerprint, live.challenger.fingerprint]).has(leaderFp);
  const tip =
    table?.ranked_by === "rating_floor"
      ? "Top of the standings on the proven (floor) rating, over the whole ledger of matches."
      : "Top of the standings on the fitted head-to-head rating, over the whole ledger of matches.";

  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="caption" color="text.secondary" component="div">
        <Tooltip title="The crown stands in the ring and changes hands only when a challenger wins a match against it. A draw keeps it.">
          <span>
            Crown: <b>{crownName}</b>
          </span>
        </Tooltip>
        {leaderFp && leaderName && (
          <>
            {" · "}
            <Tooltip title={tip}>
              <span>
                Ring #1 by rating: <b>{leaderName}</b>
              </span>
            </Tooltip>
          </>
        )}
        {" — "}
        {same ? (
          <Typography component="span" variant="caption" color="success.main">
            the crown also leads the ring's ratings.
          </Typography>
        ) : (
          <Typography component="span" variant="caption">
            {liveTesting
              ? "the live match is the ring's #1 challenging the crown."
              : "the ring's #1 challenges the crown next; only a match win moves the crown."}
          </Typography>
        )}
      </Typography>
      {shown
        .filter((fp, i, all) => all.indexOf(fp) === i)
        .map((fp) =>
          gaps.gaps[fp] ? (
            <Box key={`gap-${fp}`} sx={{ display: "flex", gap: 1, alignItems: "baseline" }}>
              <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>
                {fp === crownFp ? (fp === leaderFp ? "Crown + Ring #1" : "Crown") : "Ring #1"} vs the fastest (pooled):
              </Typography>
              <FastestGapLine gaps={gaps.gaps[fp]} fastest={gaps.fastest} />
            </Box>
          ) : null
        )}
    </Box>
  );
}


export default function Duels() {
  const navigate = useNavigate();
  const [cfg, setCfg] = useState<DuelConfig | null>(null);
  const [status, setStatus] = useState<DuelSession | null>(null);
  const [table, setTable] = useState<DuelStandings | null>(null);
  const [crowns, setCrowns] = useState<CrownsOut | null>(null);
  const [ledger, setLedger] = useState<DuelSession[]>([]);
  const [liveFp, setLiveFp] = useState<string | null>(null);
  const [health, setHealth] = useState<DuelHealth | null>(null);
  const [dismissing, setDismissing] = useState(false);

  /** Clear the round-health banner for the situation we were actually shown, then re-read
   *  so the muted line reflects the server's answer rather than an optimistic guess. */
  const dismissHealth = useCallback(async () => {
    if (!health?.alert) return;
    setDismissing(true);
    try {
      await api.ackAlert(health.alert.key, health.alert.signature, health.alert.state ?? null);
      setHealth(await api.duelHealth());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDismissing(false);
    }
  }, [health]);

  const restoreHealth = useCallback(async () => {
    if (!health?.alert) return;
    try {
      await api.unackAlert(health.alert.key);
      setHealth(await api.duelHealth());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [health]);
  const [standingsError, setStandingsError] = useState<string | null>(null);
  const [pcLoads, setPcLoads] = useState("");
  const [askDuration, setAskDuration] = useState(false);
  const [dialogMinutes, setDialogMinutes] = useState(120);
  const [card, setCard] = useState<DuelCard | null>(null);
  // What the ring can currently settle. The power alone is one ledger query, so it loads
  // with the page; pricing tonight's queue against it costs a field pass and is asked for.
  const [decide, setDecide] = useState<DecidabilityReport | null>(null);
  const [decideBusy, setDecideBusy] = useState(false);
  const [cardBusy, setCardBusy] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showRules, setShowRules] = useState(false);
  const [loadingStandings, setLoadingStandings] = useState(true);
  const [loadingLedger, setLoadingLedger] = useState(true);
  const [orderBy, setOrderBy] = useState<StandingSortKey>("rank");
  const [order, setOrder] = useState<"asc" | "desc">("asc");
  // A long ladder is both unreadable and slow to paint (every row carries several
  // tooltips), so the table pages like Settings Impact rather than rendering everything.
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(25);
  // How many sessions of the match tape to render — the rest are a click away.
  const [tapeShown, setTapeShown] = useState(5);
  // A session is a *night* of matches, and on a continuous ladder that is dozens of them.
  // Paging the tape by session was only half the job: five sessions rendered whole is
  // still hundreds of rows, which is the same as not being able to read any of them. Each
  // session shows its most recent matches and expands on request.
  const [expandedTape, setExpandedTape] = useState<Set<number>>(new Set());
  // Same for the session in progress, which grows all night.
  const [liveShown, setLiveShown] = useState(BOUTS_PER_SESSION);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The shared "add a job" policy: when the pipeline is busy this asks whether to
  // queue, and either way reports which happened in the same words as every other page.
  const queue = useQueuedAction(setError);
  const [toast, setToast] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);

  const active = isRunning(status);

  // The running session's entry in the jobs feed. The feed already prices every duel as
  // a time-boxed job — its deadline, the window's length, whether it is queued or
  // stalled — and the dropdown draws a real bar from that. Reading the same entry here
  // means the status card's bar is the dropdown's bar, not a second opinion.
  const [duelJob, setDuelJob] = useState<Job | null>(null);
  // Weather shift by leg distance — the number behind the belt-cadence setting. Fetched
  // on demand: it stamps every recent leg against the severity yardstick.
  const [distance, setDistance] = useState<DuelWeatherDistance | null>(null);
  const [distanceBusy, setDistanceBusy] = useState(false);
  const loadDistance = useCallback(async () => {
    setDistanceBusy(true);
    try {
      setDistance(await api.duelWeatherDistance());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDistanceBusy(false);
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      const s = await api.duelStatus();
      setStatus(s.status ? s : null);
      if (s.status && isRunning(s)) {
        try {
          const r = await api.jobs();
          setDuelJob(r.jobs.find((j) => j.id === `duel-${s.id}`) ?? null);
        } catch {
          /* keep the last bar; the feed is best-effort */
        }
      } else {
        setDuelJob(null);
      }
    } catch {
      /* transient */
    }
  }, []);

  const loadAll = useCallback(() => {
    // Fired independently rather than awaited together: the controls and the live status
    // come back in milliseconds while the standings and the tape take longer, and
    // Promise.all made the whole page wait for the slowest of them — showing an empty
    // scaffold that read as "no data" until everything landed. It also meant one failing
    // endpoint blanked the entire page; now each section fails on its own.
    const report = (e: unknown) => setError(e instanceof Error ? e.message : String(e));

    void api
      .duelConfig()
      .then((c) => {
        setCfg(c);
      })
      .catch(report);

    void api
      .duelStatus()
      .then((s) => setStatus(s.status ? s : null))
      .catch(() => undefined); // status is a nice-to-have; never block the page on it

    setLoadingStandings(true);
    setStandingsError(null);
    void api
      .duelStandings()
      .then((t) => {
        setTable(t);
        setStandingsError(null);
      })
      .catch((e) => {
        // Kept separate from the page-level error so the card can say "couldn't load"
        // instead of "nothing here" — see the empty state below.
        setStandingsError(e instanceof Error ? e.message : String(e));
        report(e);
      })
      .finally(() => setLoadingStandings(false));

    void api
      .duelHealth()
      .then(setHealth)
      .catch(() => undefined); // a diagnostic must never be why the page fails

    // The pooled side of the claims strip. Deliberately the cheap ledger read
    // (/settings/crowns), never a compute_profiles pass — and never a reason the
    // page fails.
    void api
      .crowns()
      .then(setCrowns)
      .catch(() => undefined);

    setLoadingLedger(true);
    void api
      .duelHistory(20)
      .then((h) =>
        setLedger(h.duels.filter((d) => (d.matchups?.length ?? 0) > 0 || d.status === "failed"))
      )
      .catch(report)
      .finally(() => setLoadingLedger(false));
  }, []);

  useEffect(() => {
    void loadAll();
    api
      .crownFollow()
      .then((cf) => {
        // Which profile the firewall is actually on right now. The standings are a table
        // of records; without this there is nothing on the page saying which of them you
        // are currently running, which is the first thing you want to know.
        setLiveFp(cf.status.last_result?.live_fingerprint ?? null);
      })
      .catch(() => undefined);
    // Cheap by construction — one query over the stored per-round margins. Best-effort:
    // a ladder that cannot measure itself still runs, it just refuses nothing.
    api.duelDecidability().then(setDecide).catch(() => undefined);
  }, [loadAll]);

  // Poll the live stage while a duel is running; refresh the whole view when it ends.
  useEffect(() => {
    if (!active) {
      if (pollRef.current) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
        void loadAll();
      }
      return;
    }
    pollRef.current = window.setInterval(loadStatus, 3000);
    return () => {
      if (pollRef.current) window.clearInterval(pollRef.current);
      pollRef.current = null;
    };
  }, [active, loadStatus, loadAll]);

  const patch = async (body: Partial<DuelConfig>) => {
    setBusy(true);
    setError(null);
    try {
      setCfg(
        await api.duelConfigSave({
          ...body,
          // Bind the schedule to the zone it was set from (like the baseline test).
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        })
      );
      setToast("Duel settings saved");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  // The line-up costs a full ranking pass, so it's fetched when asked for, not on load.
  const loadCard = async () => {
    setCardBusy(true);
    try {
      setCard(await api.duelCard());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCardBusy(false);
    }
  };

  // Pricing every queued bout against the resolution costs a profile-ranking pass, the
  // same bargain as the fight card.
  const priceCard = async () => {
    setDecideBusy(true);
    try {
      setDecide(await api.duelDecidability(true));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDecideBusy(false);
    }
  };

  const startDuel = async (minutes: number) => {
    setBusy(true);
    setError(null);
    setAskDuration(false);
    try {
      const started = await api.duelStart(minutes);
      if (!started.queued) {
        setStatus(started);
        setToast(`Duel started · running for ${fmtWindow(minutes)}`);
      }
      return started;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const startNow = (minutes: number) =>
    queue.submit({
      label: `Duel ladder · ${fmtWindow(minutes)}`,
      run: () => startDuel(minutes),
    });

  const cancelNow = async () => {
    try {
      await api.duelCancel();
      setToast("Cancelling after the current round — your settings are restored either way");
      await loadStatus();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const rawStandings = table?.standings ?? [];
  const standings = useMemo(
    () => [...rawStandings].sort((a, b) => compareStandings(a, b, orderBy, order)),
    [rawStandings, orderBy, order]
  );
  const pooledRank = useMemo(() => pooledRanking(rawStandings), [rawStandings]);
  const pagedStandings = useMemo(
    () => standings.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage),
    [standings, page, rowsPerPage]
  );
  // First click on a new column sorts "best first" (descending), except the two columns
  // where ascending IS best: the ladder rank and the alphabetical name.
  const handleSort = (key: StandingSortKey) => {
    setPage(0); // re-sorting should land you on the first page
    if (orderBy === key) {
      setOrder((o) => (o === "asc" ? "desc" : "asc"));
      return;
    }
    setOrderBy(key);
    setOrder(key === "rank" || key === "name" ? "asc" : "desc");
  };
  const champion = table?.champion ?? null;
  // How much faster or slower the champion paints than the field's fastest — the price
  // of a ring win, stated beside it (the same line every crown view carries).
  const championGaps = useFastestGaps([champion?.fingerprint]);

  // The head-to-head grid only makes sense for profiles that have actually met, so it's
  // capped at the top of the table (a full N×N over every profile ever dueled is mostly
  // empty cells).
  const gridRows = useMemo(() => standings.slice(0, 8), [standings]);
  const hasGrid = gridRows.length >= 2 && !!table?.head_to_head;

  return (
    <Box>
      <PageHeader
        title="Duels"
        icon={<SportsMmaIcon />}
        lead={
          <>
            Profiles measured head to head, back to back, so both meet the same network conditions.
            Ranked by what they <b>beat</b>, not what they averaged.
          </>
        }
        more={
          <>
            The champion defends every match against whichever profile is most likely to beat
            it, re-decided before each match. Win and you take the title and defend next. The two
            sides trade runs A/B/B/A so neither gets the better conditions, and each match ends
            the moment it is decided. A <b>session</b> is a night of matches; a <b>match</b> is
            two profiles; a <b>round</b> is one paired pair of runs.
          </>
        }
        compact
        actions={
          active ? (
            <Button color="warning" variant="outlined" startIcon={<StopIcon />} onClick={cancelNow}>
              Cancel duel
            </Button>
          ) : (
            <Tooltip title="Start a session now. You choose how long it runs; your settings are restored when it ends.">
              <Button
                variant="contained"
                startIcon={<PlayArrowIcon />}
                onClick={() => {
                  // Seed with the nightly window's length, but ASK. The button used to
                  // inherit that length silently and start immediately, so it read as an
                  // arbitrary "5h 59m" — the nightly window is an agreement about when the
                  // ladder may run unattended, which is a different decision from how long
                  // you want it to run right now.
                  setDialogMinutes(cfg?.duration_minutes ?? 120);
                  setAskDuration(true);
                }}
                disabled={busy}
                sx={{ whiteSpace: "nowrap", flexShrink: 0 }}
              >
                Duel now
              </Button>
            </Tooltip>
          )
        }
      />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}

      {/* Is the ladder actually measuring anything? A duel spends two benchmark runs per
          round, and a round with no Overall on either side is discarded — three in a row
          abort the match. That used to be recorded as a draw, so a ladder burning its
          nights on unusable rounds was indistinguishable from a field of evenly matched
          profiles. Shown only when it is actually happening. */}
      {health && health.aborted > 0 && (health.aborted_share ?? 0) >= 0.1 &&
        !health.alert?.acknowledged && (
        <Alert
          severity="warning"
          sx={{ mb: 2 }}
          action={
            health.alert ? (
              <Button
                size="small"
                color="inherit"
                disabled={dismissing}
                onClick={() => void dismissHealth()}
              >
                Dismiss
              </Button>
            ) : undefined
          }
        >
          {/* Why a cleared banner is back. A warning that reappears without saying what
              changed teaches the reader to ignore it, which is the failure mode this whole
              dismissal exists to fix. */}
          {health.alert?.why && (
            <Typography variant="caption" display="block" sx={{ mb: 0.5, fontStyle: "italic" }}>
              {health.alert.why}
            </Typography>
          )}
          <b>
            {Math.round((health.aborted_share ?? 0) * 100)}% of matches produced no result
          </b>{" "}
          ({health.aborted} of {health.matches} across {health.sessions_analyzed} sessions
          {health.unusable_rounds > 0
            ? `, ${health.unusable_rounds} round${health.unusable_rounds === 1 ? "" : "s"} discarded`
            : ""}
          ).
          <HelpTip title="Not draws: the ladder couldn't measure these matches, so nothing was decided and the pairs stay eligible to race again. A match still open when the window closes is now carried to the next session with its rounds, so 'window closed' aborts only come from sessions before that change." />
          {(health.abort_reasons?.length ?? 0) > 0 && (
            <Box component="ul" sx={{ m: 0, mt: 1, pl: 3 }}>
              {health.abort_reasons!.slice(0, 4).map((r) => (
                <li key={r.reason}>
                  <Typography variant="caption">
                    {r.matches} match{r.matches === 1 ? "" : "es"} — {r.reason}
                  </Typography>
                </li>
              ))}
            </Box>
          )}
          {health.reasons.length > 0 && (
            <Box component="ul" sx={{ m: 0, mt: 1, pl: 3 }}>
              {health.reasons.slice(0, 4).map((r) => (
                <li key={r.reason}>
                  <Typography variant="caption">
                    {r.reason} — {r.legs} run{r.legs === 1 ? "" : "s"}
                  </Typography>
                </li>
              ))}
            </Box>
          )}
          {health.reasons.length === 0 && (health.abort_reasons?.length ?? 0) === 0 && (
            <Typography variant="caption" display="block" sx={{ mt: 0.5 }}>
              No causes recorded yet — the next session will say why.
            </Typography>
          )}
          <Typography variant="caption" display="block" sx={{ mt: 1, opacity: 0.75 }}>
            Dismissing clears this until a new kind of failure appears, or the share gets
            materially worse — not merely until the counts move.
          </Typography>
        </Alert>
      )}

      {/* A cleared alert is muted, never invisible: it says what it is hiding and offers the
          way back, so "no warnings" can't mean "somebody silenced this in March". */}
      {health?.alert?.acknowledged && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
          Round-health alert cleared
          {health.alert.acked_at ? ` ${fmtDateTime(health.alert.acked_at)}` : ""} —{" "}
          {Math.round((health.aborted_share ?? 0) * 100)}% of matches still produce no result.{" "}
          <Link component="button" type="button" onClick={() => void restoreHealth()}>
            Show it again
          </Link>
        </Typography>
      )}

      {cfg && !active && (
        <Blurb
          variant="body2"
          sx={{ mb: 2 }}
          more={
            <>
              The champion defends against the top {cfg.contender_top_n}{" "}
              {cfg.contenders === "leaders" ? "profiles nearest the best" : "contenders"},{" "}
              {cfg.seats ?? 2} at a time with a champion leg every {cfg.belt_every ?? 3} legs,{" "}
              {cfg.iterations_per_round ?? 3} iteration(s) a leg. A match ends after{" "}
              {cfg.decision?.streak_pairs ?? "—"} straight wins or a clear run of margins, then
              the next challenger steps up.
              {cfg.crown_rule === "lineal" ? (
                <>
                  {" "}
                  <b>The title is lineal</b>: beat the holder, and lead your shared record with
                  it on both matches and rounds, to take the belt.
                </>
              ) : cfg.crown_rule === "rating" ? (
                <>
                  {" "}
                  <b>The title holder defends; the winner is read off the fitted rating</b> —
                  the standings' #1 over every match fought, which names the true best more often
                  than the title alone.
                </>
              ) : null}
            </>
          }
        >
          <b>Duel now</b> asks how long to run and starts a session; the nightly schedule is under{" "}
          <b>Duel settings</b> below.
        </Blurb>
      )}

      {/* ── The belt ─────────────────────────────────────────────────────────────── */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            alignItems={{ xs: "flex-start", sm: "center" }}
            justifyContent="space-between"
          >
            <Stack direction="row" spacing={2} alignItems="center">
              <MilitaryTechIcon color={champion ? "warning" : "disabled"} sx={{ fontSize: 40 }} />
              <Box>
                <Typography variant="overline" color="text.secondary">
                  Current duel champion
                </Typography>
                {champion ? (
                  <>
                    <Typography variant="h6" sx={{ lineHeight: 1.2 }}>
                      <Link
                        component="button"
                       
                        onClick={() =>
                          navigate(`/profiles/${encodeURIComponent(champion.fingerprint)}`)
                        }
                        sx={{ font: "inherit" }}
                      >
                        {champion.name || champion.label || champion.fingerprint}
                      </Link>
                    </Typography>
                    <Typography variant="caption" color="text.secondary">
                      {/* Under the lineal rule the belt is a record of results, so say how
                          it was won and how often it has been kept — a champion that has
                          defended eleven times and one that took the title in its first
                          match are both "champion", and that difference is the whole
                          story. */}
                      {champion.rule === "rating"
                        ? champion.holds_belt
                          ? "#1 by fitted head-to-head rating — and holds the belt"
                          : "#1 by fitted head-to-head rating"
                        : champion.rule === "rating_floor"
                        ? "Top of the ladder"
                        : (champion.defences ?? 0) > 0
                          ? `Held the title through ${champion.defences} defence${
                              champion.defences === 1 ? "" : "s"
                            }`
                          : (champion.undecided_defences ?? 0) > 0
                            ? `Kept the title through ${champion.undecided_defences} undecided title bout${
                                champion.undecided_defences === 1 ? "" : "s"
                              } — none of them won`
                            : "Took the title in its most recent match"}
                      {/* The wins and the non-wins, apart. They used to be one number, and
                          on a ladder where most matches cannot reach a verdict that number
                          read as a dominance nobody demonstrated: "57 defences" of which
                          ~51 were draws is a champion nobody could be shown to have beaten,
                          which is a different fact and belongs on screen as one. */}
                      {(champion.defences ?? 0) > 0 && (champion.undecided_defences ?? 0) > 0
                        ? ` (and ${champion.undecided_defences} undecided)`
                        : ""}
                      {champion.consecutive_sessions > 0
                        ? ` · ${champion.consecutive_sessions} consecutive session${
                            champion.consecutive_sessions === 1 ? "" : "s"
                          }`
                        : ""}
                      {champion.duel_id != null ? ` · duel #${champion.duel_id}` : ""}
                      {champion.finished_at ? ` · ${fmtDateTime(champion.finished_at)}` : ""}
                      {champion.decisive ? "" : " · draws only, nothing proven"}
                      {champion.provisional ? " · provisional record" : ""}
                    </Typography>
                    <FastestGapLine
                      gaps={championGaps.gaps[champion.fingerprint]}
                      fastest={championGaps.fastest}
                    />
                    {/* The two verdicts, one line apart. The belt says who beat whom; the
                        ranking says what a record has demonstrated. They are allowed to
                        disagree, and when they do that IS the finding — so the card states
                        the disagreement rather than leaving the reader to spot it. */}
                    {champion.rule === "lineal" && champion.rank != null && (
                      <Typography variant="caption" color="text.secondary" display="block">
                        {champion.rank === 1
                          ? "Also #1 in the standings."
                          : `#${champion.rank} in the standings: it beat the holder, but others have proved more.`}
                      </Typography>
                    )}
                    {/* Under the rating rule the winner and the title can part: the belt
                        records who beat whom and its holder defends, the rating reads the
                        whole ledger. State the split rather than leave it to be spotted. */}
                    {champion.rule === "rating" && !champion.holds_belt && table?.belt && (
                      <Typography variant="caption" color="text.secondary" display="block">
                        The belt is with{" "}
                        <b>{table.belt.name || table.belt.label || table.belt.fingerprint.slice(0, 8)}</b>
                        {table.belt.rank != null ? ` (#${table.belt.rank} in the standings)` : ""}, who
                        defends; the whole ledger rates this profile higher.
                      </Typography>
                    )}
                  </>
                ) : loadingStandings ? (
                  <Typography variant="body2" color="text.secondary">
                    Loading the ladder…
                  </Typography>
                ) : standingsError ? (
                  <Typography variant="body2" color="error.main">
                    Couldn't load the ladder — see the standings below.
                  </Typography>
                ) : (
                  <Typography variant="body2" color="text.secondary">
                    No duel has crowned one yet — press <b>Duel now</b> to start.
                  </Typography>
                )}
              </Box>
            </Stack>
            <Stack spacing={0.5} alignItems={{ xs: "flex-start", sm: "flex-end" }}>
              <Chip size="small" color="warning" variant="filled" label="The ring decides the crown" />
              <Typography variant="caption" color="text.secondary">
                The firewall is kept on the crown when Auto-apply is on.
              </Typography>
              {table && (
                <Typography variant="caption" color="text.secondary">
                  {table.matchups_analyzed} match{table.matchups_analyzed === 1 ? "" : "es"} (
                  {table.decisive_matchups} decisive) across {table.sessions_analyzed} session
                  {table.sessions_analyzed === 1 ? "" : "s"}
                </Typography>
              )}
            </Stack>
          </Stack>

          <CrownClaims table={table} crowns={crowns} live={status?.live} />

          {active && (
            <Box sx={{ mt: 2 }}>
              {/* The window bar and countdown from the jobs feed: the share of the session's
                  window already spent, ticking on the browser's clock between polls, and
                  how long is left — instead of an indeterminate sweep that read the same
                  at minute one and minute three hundred. */}
              {status?.mode === "levers" && (
                <Alert
                  severity="info"
                  variant="outlined"
                  sx={{ mb: 1 }}
                  action={
                    <Button size="small" component={RouterLink} to="/levers">
                      Open
                    </Button>
                  }
                >
                  A lever session is in the ring: the champion against single-setting variants of
                  itself, measuring one setting at a time rather than hunting the best profile. The
                  Lever duels page has its board and its book.
                </Alert>
              )}
              <JobProgressBar job={duelJob} sx={{ mb: 1 }} />
              {/* The scoreboard when a match is actually under way; the stage sentence is
                  the fallback for the moments between matches (applying a profile, ranking
                  the field, restoring settings) where there is no score to show. */}
              {status?.live ? (
                <RingBoard live={status.live} />
              ) : (
                <Typography variant="body2" sx={{ mt: 0.5 }}>
                  {status?.stage || "starting…"}
                </Typography>
              )}
              {status?.explore && <ExploreShareLine explore={status.explore} />}
              <Typography variant="caption" color="text.secondary">
                {status?.iterations_run ?? 0} iteration(s) ·{" "}
                {status?.matchups?.length ?? 0} match{status?.matchups?.length === 1 ? "" : "es"}{" "}
                decided
                {(status?.open_matches?.length ?? 0) > 0 && (
                  <>
                    {" "}· {status!.open_matches!.length} open match
                    {status!.open_matches!.length === 1 ? "" : "es"} carried to the next session
                    <HelpTip title="A match still open when the window closes keeps every round it has fought. The next session seats it first, against the same defender, and it resumes where it stopped." />
                  </>
                )}
                {" "}· settings restored when the window closes
              </Typography>
              {/* The ring's named winner changes mid-session — re-read from the ledger
                  between matches — so show who it is right now rather than waiting for the
                  session to end. */}
              {status?.champion_label && (
                <Typography variant="body2" sx={{ mt: 0.5 }}>
                  The ring's answer so far: <b>{status.champion_label}</b>
                  <Typography component="span" variant="caption" color="text.secondary">
                    {" "}
                    (provisional until the session ends)
                  </Typography>
                </Typography>
              )}
              {/* How the belt got where it is. The defender is whoever the ledger ranks #1
                  at that moment, so by match six the name holding it can be neither the
                  profile that walked in with it nor the pooled crown — which reads as
                  "random profiles" unless you can see the chain that got them there. */}
              {!!status?.matchups?.length && (
                <Box sx={{ mt: 1 }}>
                  <Typography variant="caption" color="text.secondary">
                    This session so far:
                  </Typography>
                  {status.matchups.length > liveShown && (
                    <Button
                      size="small"
                      sx={{ display: "block", mb: 0.5 }}
                      onClick={() => setLiveShown((n) => n + 20)}
                    >
                      Show earlier matches ({status.matchups.length - liveShown} more)
                    </Button>
                  )}
                  {status.matchups.slice(-liveShown).map((m, sliceIdx) => {
                    // The list is windowed to the most recent matches, so the lookahead
                    // below has to index the FULL array — reading `sliceIdx + 1` would look
                    // up the wrong match (and read the belt off it) as soon as anything was
                    // hidden.
                    const i = status.matchups!.length - Math.min(liveShown, status.matchups!.length) + sliceIdx;
                    // Winning a match is NOT the same as taking the belt: under the lineal
                    // rule the belt moves only when the winner leads the holder on their
                    // whole shared record, so beating the champion once when it has beaten
                    // you once leaves the title where it is. Saying "takes the belt" on
                    // every challenger win is how the tape ended up contradicting the
                    // standings. Read the actual belt from who defends the NEXT match (or,
                    // for the newest match, from the session's current holder).
                    const next = status.matchups?.[i + 1];
                    const beltAfter = next ? next.incumbent : status.champion_fingerprint;
                    const beltAfterName = next
                      ? next.incumbent_name || next.incumbent_label
                      : status.champion_label;
                    const winner =
                      m.verdict === "challenger"
                        ? m.challenger_name || m.challenger_label
                        : m.verdict === "incumbent"
                          ? m.incumbent_name || m.incumbent_label
                          : null;
                    // Three outcomes, not two. Asking only "did the old holder keep it?"
                    // credits the belt to whoever won this match whenever the defender
                    // changes — but the defender is re-read before every match, so it can
                    // pass to a profile that wasn't in this match at all (an unreachable
                    // champion, for one, is stood in for). That reads as random unless it
                    // is said out loud.
                    let beltNote = "";
                    if (beltAfter && beltAfter === m.challenger) {
                      beltNote = " · and takes the belt";
                    } else if (beltAfter && beltAfter !== m.incumbent && beltAfterName) {
                      beltNote = ` · ${beltAfterName} defends next`;
                    } else if (beltAfter && m.verdict === "challenger") {
                      beltNote =
                        " · belt stays — it doesn't lead the champion on their whole record yet";
                    }
                    return (
                      <Typography
                        key={i}
                        variant="caption"
                        color="text.secondary"
                        sx={{ display: "block", fontFamily: "monospace" }}
                      >
                        {i + 1}. {m.incumbent_name || m.incumbent_label} vs{" "}
                        {m.challenger_name || m.challenger_label}
                        {m.challenger_why ? ` (${m.challenger_why})` : ""} →{" "}
                        {winner ? `${winner} wins the match` : "draw"}
                        {beltNote}
                      </Typography>
                    );
                  })}
                </Box>
              )}
            </Box>
          )}
          {!active && status?.status === "failed" && status.error && (
            <Alert severity="warning" sx={{ mt: 2 }}>
              <b>Last session didn't finish.</b> {status.error}
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* ── The ladder ───────────────────────────────────────────────────────────── */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6">Standings</Typography>
          <Blurb
            more={
              <>
                <b>Rating</b> is a strength fitted to every round fought. Who you beat is what
                moves it: beating the top profile is worth far more than beating the bottom one.
                1500 is the middle of the field, ± is the error bar, and an amber tag marks a thin
                record.
                <br />
                <b>Proven</b> is the rating minus its error bar: what a record has demonstrated,
                not just what it won.
                <br />
                <b>Overall</b> and <b>Overall rank</b> are the pooled all-history score, so the
                two verdicts sit side by side. The ▲▼ next to a rank is how far they disagree.
                <br />
                <b>≈#1</b> marks a profile inside the ring&apos;s own noise of the leader. Expect
                many: nine rounds carries about ±100 points. Hover it to see how many more rounds
                would settle it.
              </>
            }
          >
            Ranked by <b>Rating</b>: a strength fitted from every round fought, where beating a
            strong profile counts for more. Hover a column header for its meaning; click to sort.
          </Blurb>
          {loadingStandings && standings.length === 0 ? (
            <Box sx={{ mt: 2 }}>
              <LinearProgress />
              <Typography variant="caption" color="text.secondary">
                Reading the ledger…
              </Typography>
            </Box>
          ) : standingsError ? (
            // "Nothing here" and "we couldn't load it" are different facts, and this card
            // used to print the first for both: `table` stays null when the request fails,
            // so a failed load rendered as an empty ledger. That sends you looking for a
            // missing duel when what you have is a broken request — which is exactly what
            // happened, with a full match tape visible directly underneath.
            <Alert
              severity="error"
              sx={{ mt: 2 }}
              action={
                <Button size="small" onClick={() => void loadAll()}>
                  Retry
                </Button>
              }
            >
              Couldn&apos;t load the ladder standings. {standingsError}
            </Alert>
          ) : standings.length === 0 ? (
            <Alert severity="info" sx={{ mt: 2 }}>
              No matches on the ledger yet. A duel needs a confident pooled crown to defend and
              at least one reachable heir to challenge it.
            </Alert>
          ) : (
            <TableContainer sx={{ mt: 2 }}>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <StandingHeader id="rank" label="Duel rank" orderBy={orderBy} order={order} onSort={handleSort} tip="Standing in the ring, by fitted Rating. Nothing pooled goes into it." />
                    <StandingHeader id="name" label="Profile" orderBy={orderBy} order={order} onSort={handleSort} />
                    <StandingHeader id="rating" label="Rating" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Strength fitted to every round fought (Elo scale: 1500 is mid-field, +400 wins 10 rounds per 1 lost against an average opponent). Beating a strong profile moves it a lot; beating a weak one barely at all. ± is the error bar." />
                    <StandingHeader id="rating_floor" label="Proven" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Rating minus one error bar: what the record has demonstrated, not what it suggests. A thin record scores low here even after a win." />
                    <StandingHeader id="wins" label="W–L–D" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Match record across every duel session: wins–losses–draws. Sorts by wins." />
                    <StandingHeader id="points" label="Pts" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Match points: 3 for a win, 1 for a draw." />
                    <StandingHeader id="win_rate" label="Win rate" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Share of DECIDED matchups won (draws excluded)." />
                    <StandingHeader id="pair_win_rate" label="Rounds" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Individual interleaved A/B rounds won — the raw evidence under the verdicts. Sorts by round-win rate." />
                    <StandingHeader id="median_margin" label="Margin" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Median Overall-point gap in this profile's own favour, across its matches." />
                    <StandingHeader id="overall" label="Overall" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="The pooled all-history score across every run, not just its matches." />
                    <StandingHeader id="pooled_rank" label="Overall rank" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Rank on the pooled score among the profiles that have duelled. A big gap from Duel rank means the two verdicts disagree." />
                    <StandingHeader id="opponents" label="Opponents" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Distinct profiles faced." />
                    <StandingHeader id="championships" label="Titles" align="right" orderBy={orderBy} order={order} onSort={handleSort} tip="Sessions ended holding the belt." />
                    <StandingHeader id="last_dueled_at" label="Last match" align="right" orderBy={orderBy} order={order} onSort={handleSort} />
                  </TableRow>
                </TableHead>
                <TableBody>
                  {pagedStandings.map((r: DuelStanding) => (
                    <TableRow
                      key={r.fingerprint}
                      hover
                      sx={{
                        ...(r.is_champion ? { bgcolor: "action.selected" } : null),
                        // A gentle marker for the profile the firewall is on — an accent
                        // rule down the edge rather than a fill, so it reads at a glance
                        // and still composes with the champion's row highlight.
                        ...(r.fingerprint === liveFp
                          ? {
                              boxShadow: (t: Theme) => `inset 3px 0 0 ${t.palette.info.main}`,
                            }
                          : null),
                      }}
                    >
                      <TableCell>
                        <Stack direction="row" spacing={1} alignItems="baseline">
                          {r.rank != null ? (
                            <Typography variant="body2">{r.rank}</Typography>
                          ) : (
                            <Tooltip title="Unranked: a provisional rating (under 20 rounds, or only one opponent). Listed with its rating, but not ranked until the ring has enough evidence to place it.">
                              <Typography variant="caption" color="text.secondary">
                                unranked
                              </Typography>
                            </Tooltip>
                          )}
                          {r.tied_with_leader && r.rank != null && <TieMark pairs={r.pairs_to_separate} />}
                          {r.rank != null && <RankGap ringRank={r.rank} pooledRank={pooledRank.get(r.fingerprint)} />}
                        </Stack>
                      </TableCell>
                      <TableCell sx={{ minWidth: 210 }}>
                        <Stack direction="row" spacing={0.5} alignItems="center">
                          {r.is_champion && (
                            <MilitaryTechIcon color="warning" sx={{ fontSize: 18 }} />
                          )}
                          <Link
                            component="button"
                           
                            onClick={() =>
                              navigate(`/profiles/${encodeURIComponent(r.fingerprint)}`)
                            }
                            sx={{ font: "inherit", textAlign: "left", whiteSpace: "nowrap" }}
                            title={r.label}
                          >
                            {r.name || r.label}
                          </Link>
                          {r.fingerprint === liveFp && (
                            <Chip
                              size="small"
                              label="live"
                              color="info"
                              variant="outlined"
                              title="This profile is currently on the firewall."
                              sx={{ height: 18, "& .MuiChip-label": { px: 1, fontSize: 11 } }}
                            />
                          )}
                        </Stack>
                        {r.name && (
                          <Typography
                            variant="caption"
                            color="text.secondary"
                            sx={{ display: "block" }}
                          >
                            {r.label}
                          </Typography>
                        )}
                        {(r.beaten.length > 0 || r.lost_to.length > 0) && (
                          <Typography variant="caption" color="text.secondary">
                            {r.beaten.length > 0 && `beat ${r.beaten.join(", ")}`}
                            {r.beaten.length > 0 && r.lost_to.length > 0 && " · "}
                            {r.lost_to.length > 0 && `lost to ${r.lost_to.join(", ")}`}
                          </Typography>
                        )}
                      </TableCell>
                      <TableCell align="right">
                        <RatingCell row={r} />
                      </TableCell>
                      {/* What the record has demonstrated — and what the rank is built on,
                          so it is printed rather than left implied in a sort order. */}
                      <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>
                        {r.rating_floor == null ? "—" : Math.round(r.rating_floor)}
                      </TableCell>
                      <TableCell align="right">
                        {r.wins}–{r.losses}–{r.draws}
                      </TableCell>
                      <TableCell align="right">{r.points}</TableCell>
                      <TableCell align="right">{pct(r.win_rate)}</TableCell>
                      <TableCell align="right">
                        <Tooltip title={`${r.pair_wins} won / ${r.pair_losses} lost`}>
                          <span>
                            {r.pair_wins}–{r.pair_losses}{" "}
                            <Typography component="span" variant="caption" color="text.secondary">
                              ({pct(r.pair_win_rate)})
                            </Typography>
                          </span>
                        </Tooltip>
                      </TableCell>
                      <TableCell align="right" sx={{ color: marginColor(r.median_margin) }}>
                        {fmtMargin(r.median_margin)}
                      </TableCell>
                      <TableCell align="right">
                        <Tooltip
                          title={
                            r.overall == null
                              ? "No comparable runs under the current methodology."
                              : `Pooled across ${r.pooled_iterations ?? 0} iteration(s) of all-history data.`
                          }
                        >
                          <span>{fmtNum(r.overall, 1)}</span>
                        </Tooltip>
                      </TableCell>
                      <TableCell align="right">
                        <Typography variant="body2" color="text.secondary">
                          {pooledRank.get(r.fingerprint) ?? "—"}
                        </Typography>
                      </TableCell>
                      <TableCell align="right">{r.opponents}</TableCell>
                      <TableCell align="right">{r.championships || "—"}</TableCell>
                      <TableCell align="right">
                        <Typography variant="caption" color="text.secondary">
                          {fmtDateTime(r.last_dueled_at)}
                        </Typography>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {standings.length > rowsPerPage && (
                <TablePagination
                  component="div"
                  count={standings.length}
                  page={page}
                  onPageChange={(_, p) => setPage(p)}
                  rowsPerPage={rowsPerPage}
                  onRowsPerPageChange={(e) => {
                    setRowsPerPage(parseInt(e.target.value, 10));
                    setPage(0);
                  }}
                  rowsPerPageOptions={[25, 50, 100]}
                />
              )}
            </TableContainer>
          )}
        </CardContent>
      </Card>

      {/* ── The mission's own check: what each device measured at home per profile ── */}
      {/* ── What can tonight actually settle? ────────────────────────────────────────
          The ring had machinery for ANSWERING a question and none for deciding whether one
          was answerable, so it spent its nights on pairs it had no power to separate and
          recorded a draw — which reads identically to "these two are equal". This says the
          margin it can call, measured from its own stored per-round margins, and on request
          prices every queued bout against it. */}
      {decide && (
        <FoldCard
          icon={<StraightenIcon fontSize="small" color="action" />}
          title="What a duel can settle"
          summary={
            decide.power.min_margin != null
              ? `Smallest gap this ladder can resolve: ${decide.power.min_margin.toFixed(2)} Overall points`
              : "How small a difference the ladder can tell apart"
          }
          actions={
            <Button size="small" onClick={priceCard} disabled={decideBusy}>
              {decideBusy ? "Checking…" : decide.card ? "Re-check matchups" : "Check matchups"}
            </Button>
          }
        >
            <Typography variant="body2" color="text.secondary">
              {decide.power.verdict}
              <HelpTip title="Measured from the per-round margins already on record, not configured: the spread of successive rounds within a match cancels that match's true edge and leaves the measurement error. A real difference smaller than this cannot reach a verdict however long the ladder runs." />
            </Typography>

            {decide.card && (
              <Box sx={{ mt: 2 }}>
                <Typography variant="body2" sx={{ mb: 1 }}>
                  {decide.card.verdict}
                </Typography>
                <Stack spacing={1}>
                  {(decide.card.entries ?? []).map((e) => (
                    <Stack
                      key={e.fingerprint}
                      direction={{ xs: "column", sm: "row" }}
                      spacing={1}
                      alignItems={{ xs: "flex-start", sm: "center" }}
                    >
                      <Chip
                        size="small"
                        variant={e.verdict === "yes" ? "filled" : "outlined"}
                        color={
                          e.verdict === "yes"
                            ? "success"
                            : e.verdict === "cannot_differ"
                              ? "error"
                              : e.verdict === "below_resolution"
                                ? "warning"
                                : "default"
                        }
                        label={VERDICT_LABEL[e.verdict] ?? e.verdict}
                        sx={{ minWidth: 116 }}
                      />
                      <Typography variant="body2" sx={{ minWidth: 0 }}>
                        <b>{e.name ?? e.fingerprint.slice(0, 8)}</b>{" "}
                        <Typography component="span" variant="caption" color="text.secondary">
                          — {e.why}
                        </Typography>
                      </Typography>
                    </Stack>
                  ))}
                </Stack>
              </Box>
            )}
        </FoldCard>
      )}

      {/* ── Settings ──────────────────────── */}
      <Accordion
        expanded={showRules}
        onChange={(_, open) => setShowRules(open)}
        disableGutters
        sx={{ mb: 2, "&:before": { display: "none" }, borderRadius: 1, overflow: "hidden" }}
      >
        <AccordionSummary expandIcon={<ExpandMoreIcon />}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <GavelIcon fontSize="small" color="action" />
            <Typography variant="subtitle2">Duel settings</Typography>
            <HelpTip title="A session is a night of matches. A match is two profiles head to head, decided over rounds. A round is one pair of runs, one per profile, back to back so they share conditions." />
            {/* The summary states the settings themselves, so the common case — checking
                what's set — needs no click at all. */}
            <Typography variant="caption" color="text.secondary">
              {cfg
                ? `${PRESET_NAME[cfg.preset] ?? cfg.preset} · ${
                    cfg.decision?.streak_pairs ?? "—"
                  } rounds in a row ends it · ${
                    cfg.continuous
                      ? `running continuously (${fmtWindow(cfg.duration_minutes)} sessions)`
                      : cfg.enabled
                        ? `nightly ${hhmm(cfg.hour, cfg.minute)}–${hhmm(cfg.end_hour, cfg.end_minute)}`
                        : "nightly schedule off"
                  }`
                : "loading…"}
            </Typography>
          </Stack>
        </AccordionSummary>
        <AccordionDetails sx={{ pt: 0 }}>
          <Box>
          <Typography variant="caption" color="text.secondary">
            When duels happen, and how much proof it takes to call a winner.
          </Typography>

          {/* ── When ───────────────────────────────────────────────────────────────── */}
          <Divider sx={{ my: 2 }} />
          <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 2 }}>
            <ScheduleIcon fontSize="small" color="action" />
            <Typography variant="subtitle2">Nightly window</Typography>
            <FormControlLabel
              sx={{ ml: 0.5 }}
              control={
                <Switch
                  size="small"
                  checked={cfg?.enabled ?? false}
                  disabled={!cfg || busy}
                  onChange={(e) => void patch({ enabled: e.target.checked })}
                />
              }
              label={
                <Typography variant="body2" color="text.secondary">
                  {cfg?.enabled ? "Armed" : "Off"}
                  {cfg?.timezone ? ` · ${cfg.timezone}` : ""}
                </Typography>
              }
            />
            <Tooltip title="Keep duelling around the clock instead of once a night — the standings keep accruing evidence, so a better profile can surface at any hour. Sessions still take turns with your other benchmarks and always restore your settings.">
              <FormControlLabel
                control={
                  <Switch
                    size="small"
                    checked={cfg?.continuous ?? false}
                    disabled={!cfg || busy}
                    onChange={(e) => void patch({ continuous: e.target.checked })}
                  />
                }
                label={
                  <Typography variant="body2" color="text.secondary">
                    Run continuously
                  </Typography>
                }
              />
            </Tooltip>
          </Stack>
          {cfg?.continuous && (
            <Typography variant="caption" color="info.main" sx={{ display: "block", mb: 1 }}>
              Running continuously — the times below are ignored until you switch it off.
              Each session lasts {fmtWindow(cfg.duration_minutes)}, with a{" "}
              {cfg.continuous_gap_minutes}-minute pause between them for your other runs.
            </Typography>
          )}
          <Box sx={FIELD_GRID}>
            <TimeField
              label="Start"
              value={cfg ? hhmm(cfg.hour, cfg.minute) : "03:00"}
              disabled={!cfg || busy}
              helper="Duelling begins at this time, in your timezone."
              onChange={(v) => {
                const [h, m] = v.split(":").map((x) => parseInt(x, 10));
                if (!cfg || !Number.isFinite(h) || !Number.isFinite(m)) return;
                // Send both ends together: the backend derives the length from the round,
                // so moving the start keeps the finish time you chose.
                void patch({ hour: h, minute: m, end_hour: cfg.end_hour, end_minute: cfg.end_minute });
              }}
            />
            <TimeField
              label="Finish"
              value={cfg ? hhmm(cfg.end_hour, cfg.end_minute) : "05:00"}
              disabled={!cfg || busy}
              helper={
                cfg
                  ? `Stops here — ${fmtWindow(cfg.duration_minutes)} of duelling${
                      crossesMidnight(cfg) ? ", ending the next morning" : ""
                    }.`
                  : "Duelling stops at this time."
              }
              onChange={(v) => {
                const [h, m] = v.split(":").map((x) => parseInt(x, 10));
                if (!cfg || !Number.isFinite(h) || !Number.isFinite(m)) return;
                void patch({ hour: cfg.hour, minute: cfg.minute, end_hour: h, end_minute: m });
              }}
            />
          </Box>

          {/* ── Who wins ───────────────────────────────────────────────────────────── */}
          <Divider sx={{ my: 2 }} />
          <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.5 }}>
            <GavelIcon fontSize="small" color="action" />
            <Typography variant="subtitle2">How sure before calling a winner</Typography>
          </Stack>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
            Shorter streaks decide sooner but get it wrong more often.
            <HelpTip title="A match ends when one side wins enough rounds back to back, or wins most of them convincingly. A wrong call costs little on a ladder that runs every night: the next match corrects it, and the standings are what you read." />
          </Typography>
          {/* The measured floor, stated where the rule that ignores it is set. A streak can
              call a match at any margin — including one this ring cannot resolve — and that
              is a real trade, not a defect. It was only ever invisible because the setting
              and the number lived on different parts of the page. */}
          {decide?.power?.min_margin != null && (
            <Alert
              severity="info"
              variant="outlined"
              icon={<StraightenIcon fontSize="small" />}
              sx={{ mb: 2, py: 0.5 }}
            >
              <Typography variant="caption">
                This ring resolves <b>{decide.power.min_margin.toFixed(2)} Overall pts</b>
                {decide.power.noise
                  ? ` (±${decide.power.noise.sigma.toFixed(2)} per round, measured over ${decide.power.noise.rounds} rounds)`
                  : ""}
                . A streak can end a match at any margin, so a win smaller than that is a
                real verdict the ring cannot independently demonstrate — raise{" "}
                <i>Ignore wins smaller than</i> below if you would rather record those as
                draws.
              </Typography>
            </Alert>
          )}
          <Box sx={PRESET_GRID}>
            {(cfg?.presets ?? []).map((preset) => {
              const selected = cfg?.preset === preset.key;
              return (
                <Box
                  key={preset.key}
                  onClick={() => !busy && void patch({ preset: preset.key })}
                  sx={{
                    p: 2,
                    borderRadius: 2,
                    border: 2,
                    borderColor: selected ? "primary.main" : "divider",
                    bgcolor: selected ? "action.selected" : "transparent",
                    cursor: busy ? "default" : "pointer",
                    "&:hover": { borderColor: busy ? undefined : "primary.light" },
                  }}
                >
                  <Typography variant="subtitle2">{preset.label}</Typography>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                    {preset.summary}
                  </Typography>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                    {preset.detail}
                  </Typography>
                </Box>
              );
            })}
          </Box>
          {cfg?.preset === "custom" && (
            <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 1 }}>
              Custom settings (min {cfg.min_pairs} · max {cfg.max_pairs} rounds · error rate{" "}
              {cfg.alpha}) — pick an option above to go back to a standard one.
            </Typography>
          )}

          {/* Everything below is the same question expressed in its parts. Kept for
              anyone who wants it, out of the way of everyone who doesn't. */}
          <Button
            size="small"
            onClick={() => setShowAdvanced((v) => !v)}
            sx={{ mt: 2, textTransform: "none" }}
          >
            {showAdvanced ? "Hide" : "Show"} advanced settings
          </Button>
          <Collapse in={showAdvanced}>
            <Box sx={{ ...FIELD_GRID, mt: 2 }}>
              <NumField
                label="Min rounds"
                value={cfg?.min_pairs ?? 8}
                disabled={!cfg || busy}
                min={2}
                onCommit={(v) => void patch({ min_pairs: Math.round(v) })}
                helper="Fewest head-to-heads before anyone can be declared the winner."
              />
              <NumField
                label="Max rounds"
                value={cfg?.max_pairs ?? 30}
                disabled={!cfg || busy}
                min={2}
                onCommit={(v) => void patch({ max_pairs: Math.round(v) })}
                helper="Give up after this many and call it a draw, so one matchup can't eat the night."
              />
              <NumField
                label="Error rate"
                value={cfg?.alpha ?? 0.05}
                disabled={!cfg || busy}
                step={0.01}
                onCommit={(v) => void patch({ alpha: Math.min(0.49, Math.max(0.001, v)) })}
                helper="How often you'll accept a wrong verdict (0.05 = 1 in 20)."
              />
              <TextField
                select
                size="small"
                label="How the winner is named"
                value={cfg?.crown_rule ?? "rating"}
                disabled={!cfg || busy}
                onChange={(e) => void patch({ crown_rule: e.target.value as DuelConfig["crown_rule"] })}
                helperText={
                  (cfg?.crown_rule ?? "rating") === "rating"
                    ? "The standings' #1 by fitted head-to-head rating — measured to name the true best 7–11 points more often than the belt over a month. The belt-holder still defends."
                    : (cfg?.crown_rule ?? "rating") === "rating_floor"
                      ? "Top of the standings by the conservative floor. Rarely changes hands."
                      : "Beat the holder, and lead your shared record with it, to take the belt — the belt is the winner."
                }
              >
                <MenuItem value="rating">Ring's #1 (fitted rating) — recommended</MenuItem>
                <MenuItem value="lineal">Lineal title (beat the holder)</MenuItem>
                <MenuItem value="rating_floor">Ring's #1 (proven floor)</MenuItem>
              </TextField>
              <TextField
                select
                size="small"
                label="Who challenges"
                value={cfg?.contenders ?? "ring"}
                disabled={!cfg || busy}
                onChange={(e) => void patch({ contenders: e.target.value as DuelConfig["contenders"] })}
                helperText={
                  (cfg?.contenders ?? "ring") === "ring"
                    ? "Whoever the ring's own ratings say is most likely to unseat the belt. To measure one setting at a time, start a lever session from the Lever duels page."
                    : (cfg?.contenders ?? "ring") === "leaders"
                      ? "The profiles nearest the crown on the pooled Overall."
                      : "The exploring order: under-sampled and untested profiles first."
                }
              >
                <MenuItem value="ring">Ring rating (most likely to unseat the belt)</MenuItem>
                <MenuItem value="leaders">Pooled leaders (nearest the crown)</MenuItem>
                <MenuItem value="heirs">Heirs (exploring order)</MenuItem>
              </TextField>
              <NumField
                label="Contenders to race"
                value={cfg?.contender_top_n ?? 8}
                disabled={!cfg || busy}
                min={1}
                onCommit={(v) => void patch({ contender_top_n: Math.round(v) })}
                helper="How many of the top profiles the champion defends against, closest first. The rest still get a turn afterwards."
              />
              <NumField
                label="Pause between sessions"
                value={cfg?.continuous_gap_minutes ?? 5}
                disabled={!cfg || busy}
                onCommit={(v) => void patch({ continuous_gap_minutes: v })}
                helper="Minutes to leave the pipeline free between continuous sessions, for monitoring and manual runs."
              />
              <NumField
                label="Exploration share (%)"
                value={Math.round((cfg?.explore_share ?? 0.05) * 1000) / 10}
                disabled={!cfg || busy}
                onCommit={(v) => void patch({ explore_share: Math.max(0, Math.min(50, v)) / 100 })}
                helper="Share of every session's window spent measuring Explore's top bet, so the ring keeps getting the smartest untried profiles to duel. Scales with the window: about two bets in two hours, five or six in a night. 0 turns it off."
              />
              <NumField
                label="Iterations per Explore bet"
                value={cfg?.explore_iterations ?? 5}
                disabled={!cfg || busy}
                min={1}
                onCommit={(v) => void patch({ explore_iterations: Math.round(v) })}
                helper="Enough to place a new profile in the field (Explore's own “Test now” length). The ring matures it from there."
              />
              <NumField
                label="Wins in a row that end it"
                value={cfg?.streak_wins ?? 0}
                disabled={!cfg || busy}
                onCommit={(v) => void patch({ streak_wins: Math.round(v) })}
                helper="0 = work it out from the error rate. Set it (min 2) to call a match the moment one side takes that many rounds back to back."
              />
              <NumField
                label="Ignore wins smaller than"
                value={cfg?.min_margin ?? 0}
                disabled={!cfg || busy}
                step={0.5}
                onCommit={(v) => void patch({ min_margin: v })}
                helper="Overall points; 0 = a consistent win counts however small (matching the crown). Raise it to record hair-thin wins as draws instead."
              />
              <NumField
                label="Rematch after (hours)"
                value={cfg?.rematch_hours ?? 6}
                disabled={!cfg || busy}
                onCommit={(v) => void patch({ rematch_hours: v })}
                helper="Hours before the same two profiles fight again. A cooled pair is raced last among its equals, never skipped. Keep it short: the leaders are fought first, so a long cooldown empties the ring of the profiles you care about."
              />
              <NumField
                label="Champion goes stale after (days)"
                value={cfg?.champion_freshness_days ?? 7}
                disabled={!cfg || busy}
                onCommit={(v) => void patch({ champion_freshness_days: v })}
                helper="How old the duel champion may get before Auto-apply stops acting on it and falls back to the pooled best."
              />
              <NumField
                label="Iterations per leg of a round"
                value={cfg?.iterations_per_round ?? 3}
                disabled={!cfg || busy}
                min={1}
                onCommit={(v) => void patch({ iterations_per_round: Math.round(v) })}
                helper="More iterations per leg means less noise per round and fewer rounds to a verdict. Roughly break-even on wall clock, and far more matches actually get decided. Try 3 to 5."
              />
              <NumField
                label="NAS iterations when a PC is measuring"
                value={cfg?.nas_iterations_with_pc ?? 0}
                disabled={!cfg || busy}
                min={0}
                onCommit={(v) => void patch({ nas_iterations_with_pc: Math.round(v) })}
                helper="Used when your PC decides the winner and is free to measure. The NAS's scores decide nothing then, so 0 skips its turn and leaves the most time for your PC. With no PC free, the number above applies."
              />
              <NumField
                label="Belt leg every N legs"
                value={cfg?.belt_every ?? 3}
                disabled={!cfg || busy}
                min={2}
                onCommit={(v) => void patch({ belt_every: Math.round(v) })}
                helper="3 (the default) = two challenger legs per belt leg: a third more challenger measurements per hour, up to two legs from the belt. 2 = a belt leg between every challenger leg, the strongest shared-weather guarantee at the cost of a third of the night. Measure the weather shift by distance below before choosing."
              />
              <NumField
                label="Seats in the ring"
                value={cfg?.seats ?? 2}
                disabled={!cfg || busy}
                min={1}
                onCommit={(v) => void patch({ seats: Math.round(v) })}
                helper="Challengers fighting the belt at once. They share the belt legs and the weather window, and a seat refills the moment its match decides."
              />
              <Tooltip title="Every crown metric is browser-derived, and the weather stamp still reads the browser's own DNS/TCP/TLS phases. Skipping the probe plugins cuts each leg's time with no change to the verdict; duel runs then stop contributing Completion metrics to the pooled record.">
                <FormControlLabel
                  control={
                    <Switch
                      size="small"
                      checked={cfg?.browser_only ?? false}
                      disabled={!cfg || busy}
                      onChange={(e) => void patch({ browser_only: e.target.checked })}
                    />
                  }
                  label={
                    <Typography variant="body2" color="text.secondary">
                      Browser-only legs
                    </Typography>
                  }
                />
              </Tooltip>
              <NumField
                label="Rating prior (virtual rounds)"
                value={cfg?.rating_prior_pairs ?? 4}
                disabled={!cfg || busy}
                onCommit={(v) => void patch({ rating_prior_pairs: v })}
                helper="Virtual rounds against an average opponent, added to every record. Raise it if thin records keep topping the table: it pulls a one-match record toward the middle of the field."
              />
              <NumField
                label="Settle before measuring"
                value={cfg?.settle_seconds ?? 3}
                disabled={!cfg || busy}
                min={0}
                onCommit={(v) => void patch({ settle_seconds: Math.round(v) })}
                helper="Seconds to wait after writing a profile to the firewall before measuring it. Both sides wait equally. 0 = measure immediately."
              />
              {cfg?.method === "pair_wins" && (
                <NumField
                  label="Edge to detect"
                  value={cfg?.p1 ?? 0.7}
                  disabled={!cfg || busy}
                  min={0.51}
                  step={0.05}
                  onCommit={(v) => void patch({ p1: Math.min(0.99, v) })}
                  helper="Round-wins rule only: how lopsided a win to look for (0.7 = wins 70% of rounds)."
                />
              )}
            </Box>
            {/* The number that prices raising the belt cadence: how much the measured
                weather actually moves between legs 1–4 apart, from this link's own duel
                runs. On demand — it stamps every recent leg. */}
            <Box sx={{ mt: 2 }}>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Button size="small" variant="outlined" onClick={() => void loadDistance()} disabled={distanceBusy}>
                  {distanceBusy ? "Stamping legs…" : "Measure weather shift by distance"}
                </Button>
                <Typography variant="caption" color="text.secondary">
                  Should the belt leg recur less often? This answers it from your own runs.
                </Typography>
              </Stack>
              {distance && !distance.available && (
                <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
                  {distance.reason ?? "Not enough stamped legs yet."}
                </Typography>
              )}
              {distance?.available && (
                <TableContainer sx={{ mt: 1, maxWidth: 560 }}>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Legs apart</TableCell>
                        <TableCell align="right">Pairs</TableCell>
                        <TableCell align="right">Median shift</TableCell>
                        <TableCell align="right">p75</TableCell>
                        <TableCell align="right">≥ {distance.threshold} pts</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {distance.by_distance.map((row) => (
                        <TableRow key={row.distance}>
                          <TableCell>{row.distance}</TableCell>
                          <TableCell align="right">{row.pairs}</TableCell>
                          <TableCell align="right">{row.median_shift == null ? "—" : fmtNum(row.median_shift, 1)}</TableCell>
                          <TableCell align="right">{row.p75_shift == null ? "—" : fmtNum(row.p75_shift, 1)}</TableCell>
                          <TableCell align="right">
                            {row.shifted_share == null ? "—" : `${Math.round(row.shifted_share * 100)}%`}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
                    Severity is 0–100 against recent history; a shift of {distance.threshold}+ points between two
                    legs is the flag the tape uses. If legs two apart shift no more often than adjacent ones, a belt
                    leg every 3 costs nothing the current design isn&apos;t already paying. {distance.legs_stamped ?? 0}{" "}
                    legs over {distance.sessions_analyzed} session{distance.sessions_analyzed === 1 ? "" : "s"}.
                  </Typography>
                </TableContainer>
              )}
            </Box>
            <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 2 }} flexWrap="wrap" useFlexGap>
              <Typography variant="caption" color="text.secondary">
                Judge matches by:
              </Typography>
              <Tooltip title="Judge by HOW MUCH each round was won (signed-rank on the margins). Against a true 1-point edge this calls the winner about 2.4x as often as counting round wins.">
                <Chip
                  size="small"
                  label="By margin"
                  color={cfg?.method === "margins" ? "primary" : "default"}
                  variant={cfg?.method === "margins" ? "filled" : "outlined"}
                  onClick={() => void patch({ method: "margins" })}
                  disabled={!cfg || busy}
                />
              </Tooltip>
              <Tooltip title="Judge by WHO won each round, ignoring the size of the margin (a sign test). Distribution-free, but it discards most of the evidence.">
                <Chip
                  size="small"
                  label="By round wins"
                  color={cfg?.method === "pair_wins" ? "primary" : "default"}
                  variant={cfg?.method === "pair_wins" ? "filled" : "outlined"}
                  onClick={() => void patch({ method: "pair_wins" })}
                  disabled={!cfg || busy}
                />
              </Tooltip>
            </Stack>
            {cfg && <DecisionCost cfg={cfg} />}
          </Collapse>

          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 2 }}>
            A duel never writes a winner to the firewall. Your pre-duel settings are always
            restored.
          </Typography>
          </Box>
        </AccordionDetails>
      </Accordion>

      <PhoneStanding />

      {/* ── Head-to-head grid ────────────────────────────────────────────────────── */}
      {hasGrid && (
        <FoldCard
          title="Head-to-head"
          summary={`Top ${gridRows.length} profiles, W–L–D against each other. Blank = never met.`}
        >
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell />
                    {gridRows.map((c) => (
                      <TableCell key={c.fingerprint} align="center">
                        <Tooltip title={c.label}>
                          <Typography variant="caption" noWrap sx={{ maxWidth: 110, display: "block" }}>
                            {c.name || c.label}
                          </Typography>
                        </Tooltip>
                      </TableCell>
                    ))}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {gridRows.map((r) => (
                    <TableRow key={r.fingerprint} hover>
                      <TableCell sx={{ whiteSpace: "nowrap" }}>
                        <Tooltip title={r.label}>
                          <Typography variant="caption">{r.name || r.label}</Typography>
                        </Tooltip>
                      </TableCell>
                      {gridRows.map((c) => {
                        if (c.fingerprint === r.fingerprint)
                          return (
                            <TableCell key={c.fingerprint} align="center" sx={{ bgcolor: "action.hover" }} />
                          );
                        const cell = table?.head_to_head?.[r.fingerprint]?.[c.fingerprint];
                        if (!cell)
                          return (
                            <TableCell key={c.fingerprint} align="center">
                              <Typography variant="caption" color="text.disabled">
                                —
                              </Typography>
                            </TableCell>
                          );
                        const color =
                          cell.wins > cell.losses
                            ? "success.main"
                            : cell.losses > cell.wins
                              ? "error.main"
                              : "text.secondary";
                        return (
                          <TableCell key={c.fingerprint} align="center">
                            <Tooltip
                              title={`${cell.pairs} rounds · median Δ ${fmtMargin(cell.median_margin)} in ${r.name || r.label}'s favour`}
                            >
                              <Typography variant="caption" sx={{ color }}>
                                {cell.wins}–{cell.losses}–{cell.draws}
                              </Typography>
                            </Tooltip>
                          </TableCell>
                        );
                      })}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
        </FoldCard>
      )}

      <LabArrivalsCard onChanged={setPcLoads} />
      <LabLoadsCard version={pcLoads} />

      {/* ── The card: who fights whom, in order ──────────────────────────────────── */}
      <FoldCard
        title="Who would fight next"
        summary="The line-up a duel started now would run, in order. A projection: the defender and the next challenger are re-decided before every match."
        openWhen={card != null}
        actions={
          <Button size="small" variant="outlined" onClick={() => void loadCard()} disabled={cardBusy}>
            {cardBusy ? "Working it out…" : card ? "Refresh" : "Show line-up"}
          </Button>
        }
      >

          {card?.reason && (
            <Alert severity="info" sx={{ mt: 2 }}>
              {card.reason}
            </Alert>
          )}

          {card?.incumbent && (
            <Box sx={{ mt: 2 }}>
              <Typography variant="body2">
                <MilitaryTechIcon sx={{ fontSize: 16, verticalAlign: "text-bottom", color: "warning.main" }} />{" "}
                <b>{card.incumbent.name || card.incumbent.label}</b> defends
                {card.contenders === "pc" ? (
                  "."
                ) : (
                  <>
                    {card.incumbent.overall != null
                      ? ` (Overall ${fmtNum(card.incumbent.overall, 1)})`
                      : ""}
                    {" "}as the ring&apos;s current #1.
                  </>
                )}
              </Typography>
              {card.contenders === "pc" && (
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  Your PC decides these matches. Unfinished matches go first, then profiles it hasn&apos;t tested,
                  in an order suggested by the old scores.
                  <HelpTip title="The old scores take turns: the old head-to-head rating, the fastest first paint, the fastest largest paint, the old Overall, then the profile whose settings differ most. Once your PC has tested a profile, only the PC's results place it. A profile that falls behind steps aside and is tried again after the others." />
                </Typography>
              )}
              {card.contenders === "ring" && (
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  Challengers ordered by the match most likely to unseat the belt
                  {card.incumbent_rating != null
                    ? ` (bar to clear: ${Math.round(card.incumbent_rating)})`
                    : ""}
                  .
                  <HelpTip title="Each challenger is ranked by the optimistic ceiling on its head-to-head rating. A profile the ladder has already beaten waits its turn rather than being struck off. The pooled score only orders profiles that have never been in the ring." />
                </Typography>
              )}
              {card.incumbent.why && (
                <Typography variant="caption" color="text.secondary">
                  {card.incumbent.why}.
                </Typography>
              )}
              <TableContainer sx={{ mt: 1 }}>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>#</TableCell>
                      <TableCell>Challenger</TableCell>
                      <TableCell align="right">{card.contenders === "pc" ? "Old Overall" : "Overall"}</TableCell>
                      <TableCell align="right">Iterations</TableCell>
                      <TableCell>Why it's in the queue</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {card.queue.map((c) => (
                      <TableRow key={c.fingerprint} hover>
                        <TableCell>{c.position}</TableCell>
                        <TableCell>
                          <Link
                            component="button"
                           
                            onClick={() => navigate(`/profiles/${encodeURIComponent(c.fingerprint)}`)}
                            sx={{ font: "inherit", textAlign: "left" }}
                            title={c.label ?? undefined}
                          >
                            {c.name || c.label}
                          </Link>
                        </TableCell>
                        <TableCell align="right">{fmtNum(c.overall, 1)}</TableCell>
                        <TableCell align="right">{c.iterations ?? "—"}</TableCell>
                        <TableCell>
                          <Typography variant="caption" color="text.secondary">
                            {/* Under the "ring" model the queue is ordered by the ladder's
                                own findings, so the reason should be stated in those terms
                                — the pooled label is the fallback for the older modes. */}
                            {c.ring_why || CARD_REASON[c.reason] || c.reason}
                            {c.on_cooldown
                              ? ` · fought within ${card.rematch_hours ?? 6}h, goes last among its equals`
                              : ""}
                          </Typography>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
              {(card.total ?? 0) > card.queue.length && (
                <Typography variant="caption" color="text.secondary">
                  …and {(card.total ?? 0) - card.queue.length} more behind them, if the window lasts.
                </Typography>
              )}
            </Box>
          )}
      </FoldCard>

      {/* ── The tape ─────────────────────────────────────────────────────────────── */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6">Every match</Typography>
          <Typography variant="caption" color="text.secondary">
            Every match, newest session first. In each round bar,{" "}
            <SideDot color={HOLDER_COLOR} />
            the defending champion&apos;s round wins, <SideDot color={CHALLENGER_COLOR} />
            the challenger&apos;s.
          </Typography>
          {loadingLedger && ledger.length === 0 ? (
            <Box sx={{ mt: 2 }}>
              <LinearProgress />
            </Box>
          ) : ledger.length === 0 ? (
            <Alert severity="info" sx={{ mt: 2 }}>
              No duel sessions recorded yet.
            </Alert>
          ) : (
            <Stack spacing={2} sx={{ mt: 2 }}>
              {ledger.slice(0, tapeShown).map((d) => (
                <Box key={d.id}>
                  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                    <Typography variant="subtitle2">Duel #{d.id}</Typography>
                    <Chip
                      size="small"
                      variant="outlined"
                      label={d.status ?? "—"}
                      color={
                        d.status === "complete"
                          ? "success"
                          : d.status === "failed"
                            ? "error"
                            : d.status === "cancelled"
                              ? "warning"
                              : "info"
                      }
                    />
                    <Typography variant="caption" color="text.secondary">
                      {d.trigger} · {fmtDateTime(d.finished_at ?? d.started_at)} ·{" "}
                      {d.iterations_run} iteration(s)
                      {d.champion_label ? ` · champion: ${d.champion_label}` : ""}
                    </Typography>
                  </Stack>
                  {d.error && (
                    <Typography variant="caption" color="error.main">
                      {d.error}
                    </Typography>
                  )}
                  <Divider sx={{ my: 0.5 }} />
                  {(() => {
                    const all = d.matchups ?? [];
                    const open = expandedTape.has(d.id);
                    const hidden = open ? 0 : Math.max(0, all.length - BOUTS_PER_SESSION);
                    // The most RECENT matches, not the first: a session's latest bouts are
                    // the ones that decided where the belt ended up.
                    const shown = open ? all : all.slice(hidden);
                    return (
                      <>
                        {hidden > 0 && (
                          <Button
                            size="small"
                            sx={{ mb: 0.5 }}
                            onClick={() =>
                              setExpandedTape((prev) => new Set(prev).add(d.id))
                            }
                          >
                            Show {hidden} earlier match{hidden === 1 ? "" : "es"} in this session
                          </Button>
                        )}
                        {/* The API caps how many matches it sends per session, so say when
                            there are more than the tape can reach — otherwise a session
                            that ran forty matches silently reads as if it ran twenty-five. */}
                        {open && (d.matchups_total ?? all.length) > all.length && (
                          <Typography variant="caption" color="text.secondary" display="block">
                            Showing the {all.length} most recent of{" "}
                            {d.matchups_total} matches in this session.
                          </Typography>
                        )}
                        {shown.map((m, i) => (
                          <BoutRow key={hidden + i} m={m} />
                        ))}
                      </>
                    );
                  })()}
                </Box>
              ))}
            </Stack>
          )}
          {ledger.length > tapeShown && (
            <Button size="small" sx={{ mt: 1 }} onClick={() => setTapeShown((n) => n + 10)}>
              Show earlier sessions ({ledger.length - tapeShown} more)
            </Button>
          )}
        </CardContent>
      </Card>

      {/* How long should this run? Asked, not assumed. */}
      <Dialog open={askDuration} onClose={() => setAskDuration(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Run a duel session for how long?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            The session stops at the end of the match in progress. Your settings are restored
            afterwards.
          </Typography>
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
            {DUEL_LENGTHS.map((m) => (
              <Chip
                key={m}
                label={fmtWindow(m)}
                onClick={() => setDialogMinutes(m)}
                color={dialogMinutes === m ? "primary" : "default"}
                variant={dialogMinutes === m ? "filled" : "outlined"}
              />
            ))}
          </Stack>
          <TextField
            fullWidth
            size="small"
            type="number"
            label="Minutes"
            value={dialogMinutes}
            onChange={(e) => setDialogMinutes(Math.max(1, Math.round(Number(e.target.value) || 0)))}
            helperText={
              dialogMinutes < 30
                ? "Short windows often close mid-match, which decides nothing."
                : `Finishes about ${formatClock(clockIn(dialogMinutes))}.`
            }
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAskDuration(false)}>Cancel</Button>
          <Button
            variant="contained"
            startIcon={<PlayArrowIcon />}
            disabled={busy || dialogMinutes < 1}
            onClick={() => void startNow(dialogMinutes)}
          >
            Start · {fmtWindow(dialogMinutes)}
          </Button>
        </DialogActions>
      </Dialog>

      <Snackbar
        open={!!toast}
        autoHideDuration={4000}
        onClose={() => setToast(null)}
        message={toast ?? ""}
      />
      {queue.dialog}
    </Box>
  );
}


/** The mission's own check on the crown. The crown is ranked by a wired headless Chromium;
 * the person feels the Internet on a warm browser on Wi-Fi. Every home run a phone uploads
 * from the Away test is stamped with the profile the firewall was on, so per device, per
 * profile, the phone's own readings have been accruing all along — this reads them, ranks
 * the profiles by the device's portable score, and says whether the device agrees with the
 * crown. Agreement is about ranking: the portable score is the device's own instrument, never
 * the Overall. Read-only; nothing here touches the ladder or the pooled record. */
function PhoneStanding() {
  const [data, setData] = useState<PortableStandings | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api
      .portableStandings()
      .then(setData)
      .catch((e) => setErr(e instanceof Error ? e.message : String(e)));
  }, []);
  const phones = (data?.devices ?? []).filter((d) => !d.is_server);
  const server = (data?.devices ?? []).find((d) => d.is_server) ?? null;
  const shown = [...phones, ...(server ? [server] : [])];
  const hasPhoneData = phones.some((d) => d.confident_profiles > 0);
  return (
    <FoldCard
      title="What your phone measured"
      summary="Per device, per profile: the Away test's own readings at home, ranked — and whether the device agrees with the crown."
      openWhen={hasPhoneData}
    >
      <Stack spacing={2}>
        <Typography variant="body2" color="text.secondary">
          The crown is ranked by PathBrain's wired headless Chromium. The person feels the Internet on a warm browser
          on Wi-Fi. Every home run a phone uploads is stamped with the profile the firewall was on, so this is the
          mission's own check: does the device in your hand rank the profiles the way the crown does? Run the Away test
          at home under different profiles (at least {data?.min_home_runs ?? 5} runs each) and the answer fills in.
        </Typography>
        {err && <Alert severity="warning">Could not load the phone standing: {err}</Alert>}
        {data && shown.length === 0 && (
          <Alert severity="info">
            No home runs on the current test version yet. Open the Away test on a phone at home and run it a few times.
          </Alert>
        )}
        {shown.map((d) => (
          <Box key={d.device_id}>
            <Typography variant="subtitle2" sx={{ mb: 0.5 }}>
              {d.device_label ?? d.device_id}
              {d.is_server ? " · PathBrain's own wired Chromium" : ""} · {d.runs} home run{d.runs === 1 ? "" : "s"}
            </Typography>
            <Alert
              severity={
                d.confident_profiles === 0
                  ? "info"
                  : d.agreement.agree
                    ? "success"
                    : d.agreement.crown_rank_on_device == null
                      ? "info"
                      : "warning"
              }
              variant="outlined"
              sx={{ mb: 1 }}
            >
              {d.agreement.verdict}
            </Alert>
            {d.profiles.length > 0 && (
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>#</TableCell>
                      <TableCell>Profile</TableCell>
                      <TableCell align="right">Runs</TableCell>
                      <TableCell align="right">
                        <Tooltip title="This device's portable score under the profile: median, with the IQR beneath. Its own instrument — not the Overall.">
                          <span>Score here</span>
                        </Tooltip>
                      </TableCell>
                      <TableCell align="right">
                        <Tooltip title="The pooled Overall the crown is ranked on, for the same profile.">
                          <span>Pooled Overall</span>
                        </Tooltip>
                      </TableCell>
                      <TableCell align="right">
                        <Tooltip title="Burst interleave, median on this device under the profile: a small object's byte rate beside a large flow, over the large flow's. 1.0 = it moved at the large flow's pace (fair share); well below 1 = it waited behind the bulk; above 1 = small flows favoured. The round-robin mechanism itself, read on the portable recipe.">
                          <span>Interleave</span>
                        </Tooltip>
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {d.profiles.map((pr) => (
                      <TableRow key={pr.fingerprint} hover sx={{ opacity: pr.confident ? 1 : 0.55 }}>
                        <TableCell>{pr.rank ?? "—"}</TableCell>
                        <TableCell>
                          <Tooltip title={pr.summary ?? pr.fingerprint}>
                            <span>{pr.name ?? pr.fingerprint.slice(0, 8)}</span>
                          </Tooltip>
                          {pr.is_crown && <Chip size="small" label="crown" color="primary" variant="outlined" sx={{ ml: 0.5 }} />}
                          {!pr.confident && (
                            <Chip size="small" label={`${pr.runs}/${data?.min_home_runs ?? 5}`} variant="outlined" sx={{ ml: 0.5 }} />
                          )}
                        </TableCell>
                        <TableCell align="right">{pr.runs}</TableCell>
                        <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
                          {pr.score != null ? pr.score.toFixed(1) : "—"}
                          {pr.score_p25 != null && pr.score_p75 != null && (
                            <Typography variant="caption" color="text.secondary" display="block">
                              {pr.score_p25.toFixed(1)}–{pr.score_p75.toFixed(1)}
                            </Typography>
                          )}
                        </TableCell>
                        <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>
                          {pr.pooled_overall != null ? pr.pooled_overall.toFixed(1) : "—"}
                        </TableCell>
                        <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
                          {pr.metrics?.interleave_index != null ? `${pr.metrics.interleave_index.toFixed(2)}×` : "—"}
                          {pr.metrics?.bulk_share != null && (
                            <Typography variant="caption" color="text.secondary" display="block">
                              bulk {Math.round(pr.metrics.bulk_share * 100)}%
                            </Typography>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
          </Box>
        ))}
        {data && <Typography variant="caption" color="text.secondary">{data.note}</Typography>}
      </Stack>
    </FoldCard>
  );
}
