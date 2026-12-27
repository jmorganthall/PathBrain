// Page loads from the test PC as they arrive, newest first, and what the PC is doing now.
import { useEffect, useRef, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Link from "@mui/material/Link";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { alpha } from "@mui/material/styles";

import { api } from "../api/client";
import type { LabArrival, LabArrivals, LabStatus } from "../api/types";
import { COLORS } from "../theme";
import { fmtTimeShort, parseApiDate } from "../utils/format";
import { SqmOffChip } from "./SqmOff";

const POLL_MS = 3_000;
const FIRST_ROWS = 15;
const FEW_ROWS = 5;
/** How long a load that just arrived stays highlighted. */
const NEW_MS = 12_000;

const COLUMNS = {
  xs: "minmax(0, 1fr) 72px 72px 64px",
  md: "88px minmax(120px, 1fr) minmax(150px, 1.2fr) 80px 80px 96px minmax(150px, 1.2fr)",
};

type Unit = LabArrivals["smoothness_unit"];

function fmt(v: number | null, unit: Unit): string {
  if (v == null) return "—";
  if (unit === "ms") return `${Math.round(v).toLocaleString()} ms`;
  return unit === "score" ? v.toFixed(3) : String(v);
}

function clock(iso: string): string {
  const d = parseApiDate(iso);
  if (d.toDateString() !== new Date().toDateString()) return fmtTimeShort(iso);
  return d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit", second: "2-digit" });
}

const CHIPS: Record<LabStatus["state"], { label: string; color: "success" | "info" | "warning" | "default" }> = {
  measuring: { label: "Measuring now", color: "info" },
  ready: { label: "Connected", color: "success" },
  in_use: { label: "Connected, in use", color: "warning" },
  off_hours: { label: "Outside its testing hours", color: "default" },
  gone: { label: "Offline", color: "default" },
  never_seen: { label: "Not connected", color: "default" },
  off: { label: "Turned off", color: "default" },
  no_token: { label: "Can't connect", color: "warning" },
};

/** What the PC is doing, and what happens next. */
function doing({ status, testing, testing_profile, round_loads, arrivals }: LabArrivals): string {
  const pc = status.check_in?.device ?? "The PC";
  const profile = testing_profile ?? "the current settings";
  switch (status.state) {
    case "measuring": {
      const done = arrivals.filter((x) => x.live).length;
      return `${pc} is loading pages on ${profile}: ${done ? `${done} of ${round_loads} so far` : `${round_loads} in this round`}.`;
    }
    case "ready":
      if (arrivals[0]?.state === "waiting") return `${pc} sent its loads for ${profile}. They count once the test finishes.`;
      return testing ? `The NAS is testing ${profile}. ${pc} goes next.` : `${pc} is ready. No test is running.`;
    case "in_use":
      return `Someone is using ${pc}. It can measure after 5 minutes with nobody at it.`;
    case "off_hours":
      return `${pc} is connected, but outside its testing hours.`;
    case "gone":
      return `${pc} last checked in ${fmtTimeShort(status.check_in?.at)}. Its test browser may be closed, or the PC asleep.`;
    case "never_seen":
      return "No PC has checked in since PathBrain started. Open the browser that has the PathBrain extension.";
    case "off":
      return "Testing on PCs is off. Turn on \"Use PCs in tests\" on the Devices page.";
    case "no_token":
      return "No PC is connected yet. On the Devices page, press Connect this browser.";
  }
}

function Row({ x, unit, isNew, compact }: { x: LabArrival; unit: Unit; isNew: boolean; compact: boolean }) {
  const plain = x.state === "counted" && !x.under_load && !x.forced && !x.any_time;
  const use =
    x.state === "waiting" ? "Waiting for its test to finish"
      : x.state === "left_out" ? `Not usable: ${x.reason}`
        : x.under_load ? "Used in busy-line results" : x.forced ? "Used, but not in head-to-heads" : x.any_time ? "Used apart: the PC may have been in use" : "Used";
  const color = x.state === "left_out" ? COLORS.amber : x.state === "counted" ? COLORS.green : "text.secondary";
  return (
    <Box
      role="listitem"
      sx={{
        display: "grid",
        gridTemplateColumns: COLUMNS,
        gridTemplateAreas: {
          xs: '"site site time time" "profile fcp lcp smooth" "state state state state"',
          md: '"time site profile fcp lcp smooth state"',
        },
        columnGap: 1,
        rowGap: { xs: 0.5, md: 0 },
        alignItems: "center",
        px: 1,
        py: 1,
        borderTop: 1,
        borderColor: "divider",
        bgcolor: isNew ? alpha(COLORS.accent, 0.22) : "transparent",
        transition: "background-color 1.5s ease-out",
        "@media (prefers-reduced-motion: reduce)": { transition: "none" },
        fontVariantNumeric: "tabular-nums",
      }}
    >
      <Typography variant="body2" color="text.secondary" sx={{ gridArea: "time", whiteSpace: "nowrap", textAlign: { xs: "right", md: "left" } }}>{clock(x.at)}</Typography>
      <Typography variant="body2" sx={{ gridArea: "site", fontWeight: 600, overflowWrap: "anywhere" }}>{x.site}</Typography>
      <Stack direction="row" spacing={0.5} alignItems="center" flexWrap="wrap" useFlexGap sx={{ gridArea: "profile", minWidth: 0 }}>
        <Typography variant="body2">{x.profile ?? "Unknown settings"}</Typography>
        {x.sqm_off && <SqmOffChip />}
      </Stack>
      <Typography variant="body2" align="right" sx={{ gridArea: "fcp", whiteSpace: "nowrap" }}>{fmt(x.first_paint, "ms")}</Typography>
      <Typography variant="body2" align="right" sx={{ gridArea: "lcp", whiteSpace: "nowrap" }}>{fmt(x.largest_paint, "ms")}</Typography>
      <Typography variant="body2" align="right" sx={{ gridArea: "smooth", whiteSpace: "nowrap" }}>{fmt(x.smoothness, unit)}</Typography>
      <Typography variant="body2" sx={{ gridArea: "state", color, pl: { md: 1 }, display: { xs: compact && plain ? "none" : "block", md: "block" } }}>{use}</Typography>
    </Box>
  );
}

/** `compact` is for the Devices page, which already says how each PC is: fewer rows, no status
 *  unless a test is on. `onChanged` runs with a new value whenever loads arrive or start to count, so other cards re-read. */
export default function LabArrivalsCard({ onChanged, compact = false }: { onChanged?: (version: string) => void; compact?: boolean }) {
  const [data, setData] = useState<LabArrivals | null>(null);
  const [failed, setFailed] = useState(false);
  const [all, setAll] = useState(false);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const newest = useRef<number | null>(null); // null until the first answer, so old loads aren't "new"

  useEffect(() => {
    let live = true;
    let asking = false;
    let fade = 0;
    const ask = async () => {
      if (asking || document.visibilityState !== "visible") return;
      asking = true;
      try {
        const d = await api.labArrivals();
        if (!live) return;
        const before = newest.current;
        const came = before === null ? [] : d.arrivals.filter((x) => x.id > before).map((x) => x.id);
        newest.current = d.arrivals[0]?.id ?? 0;
        if (came.length) {
          setFresh(new Set(came));
          window.clearTimeout(fade);
          fade = window.setTimeout(() => setFresh(new Set()), NEW_MS);
        }
        setData(d);
        setFailed(false);
      } catch {
        if (live) setFailed(true);
      } finally {
        asking = false;
      }
    };
    void ask();
    const id = window.setInterval(ask, POLL_MS);
    document.addEventListener("visibilitychange", ask);
    return () => {
      live = false;
      window.clearInterval(id);
      window.clearTimeout(fade);
      document.removeEventListener("visibilitychange", ask);
    };
  }, []);

  // Loads of a round still going are not stored, so other cards have nothing new to read yet.
  const stored = data?.arrivals.filter((x) => !x.live) ?? [];
  const version = data ? `${stored[0]?.id ?? 0}:${stored.filter((x) => x.state === "waiting").length}` : null;
  useEffect(() => {
    if (version) onChanged?.(version);
  }, [version, onChanged]);

  if (!data) return failed ? <Alert severity="error" sx={{ mb: 2 }}>Couldn&apos;t read the page loads from the PC. Trying again every few seconds.</Alert> : null;

  const { status, arrivals } = data;
  const chip = CHIPS[status.state];
  const round = status.last_round;
  const smooth = data.smoothness_metric?.replace(/_/g, " ");
  const rows = compact ? FEW_ROWS : FIRST_ROWS;
  const shown = all ? arrivals : arrivals.slice(0, rows);
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Typography variant="h6" component="h2">{compact ? "Latest page loads" : "Coming in from the browser extension"}</Typography>
          {!compact && <Chip size="small" variant="outlined" label={chip.label} color={chip.color} />}
        </Stack>
        <Box role="status">
          {(!compact || data.testing) && <Typography variant="body2" sx={{ mt: 1 }}>{doing(data)}</Typography>}
          {fresh.size > 0 && (
            <Typography variant="body2" sx={{ mt: 0.5, fontWeight: 700, color: "primary.light" }}>
              {fresh.size} new load{fresh.size === 1 ? "" : "s"} just arrived.
            </Typography>
          )}
        </Box>
        {failed && <Alert severity="warning" sx={{ mt: 1 }}>PathBrain isn&apos;t answering, so this may be old. Still trying.</Alert>}
        {round && round.loads < round.expected && (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
            {round.loads} of {round.expected} loads in the last round were usable. The list says what was wrong with the others. Extensions before 0.8.0 don&apos;t send those.
          </Typography>
        )}
        {arrivals.length === 0 ? (
          compact ? <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>None yet. Start a test, then leave the PC alone and watch them land here.</Typography> : <Typography variant="body2" sx={{ mt: 2 }}>
            No page loads have arrived yet. To get some, press &quot;Start a test&quot; on the{" "}
            <Link component={RouterLink} to="/devices">Devices page</Link>, or &quot;Run now&quot; in the extension on the PC. Then leave the PC alone and watch from here.
          </Typography>
        ) : (
          <>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              {data.loads_today.toLocaleString()} load{data.loads_today === 1 ? "" : "s"} in the last 24 hours.
              {smooth && ` Smoothness is ${smooth} for now.`} Lower is better for all three.{compact ? " Every load is used in its profile's results unless it says otherwise." : " A used load is part of its profile's results."}
            </Typography>
            <Box
              aria-hidden
              sx={{ display: "grid", gridTemplateColumns: COLUMNS, columnGap: 1, px: 1, mt: 2, pb: 1, "& > *": { typography: "caption", fontWeight: 700, color: "text.secondary" } }}
            >
              <Box sx={{ display: { xs: "none", md: "block" } }}>Time</Box>
              <Box sx={{ display: { xs: "none", md: "block" } }}>Site</Box>
              <Box>Profile</Box>
              <Box sx={{ textAlign: "right" }}>FCP</Box>
              <Box sx={{ textAlign: "right" }}>LCP</Box>
              <Box sx={{ textAlign: "right" }}>Smooth</Box>
              <Box sx={{ display: { xs: "none", md: "block" }, pl: 1 }}>What it&apos;s used for</Box>
            </Box>
            <Box role="list">
              {shown.map((x) => <Row key={x.id} x={x} unit={data.smoothness_unit} isNew={fresh.has(x.id)} compact={compact} />)}
            </Box>
            {arrivals.length > rows && (
              <Button size="small" sx={{ mt: 1 }} onClick={() => setAll((v) => !v)}>
                {all ? `Show the latest ${rows}` : `Show the latest ${arrivals.length}`}
              </Button>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
