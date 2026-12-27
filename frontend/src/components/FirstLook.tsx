// The first look: one PC test each for the top profiles, each against the next, with no crown.
import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Checkbox from "@mui/material/Checkbox";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import LinearProgress from "@mui/material/LinearProgress";
import Radio from "@mui/material/Radio";
import RadioGroup from "@mui/material/RadioGroup";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { FirstLookNeighbor, FirstLookPlan, FirstLookRow, FirstLookView } from "../api/types";
import { aboutTime, fmtDateTime, parseApiDate } from "../utils/format";
import Loading from "./Loading";

const POLL_MS = 5_000;
const FEW = 15;
/** The server takes at most this many. All of them are asked for once, so typing a number costs nothing. */
const MOST = 1000;

const ms = (v: number | null) => (v === null ? "—" : `${Math.round(v)} ms`);
const list = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

function gap(name: string, v: number | null): string {
  if (v === null) return `${name} not measured`;
  return Math.round(v) === 0 ? `${name} even` : `${name} ${Math.abs(Math.round(v))} ms ${v > 0 ? "faster" : "slower"}`;
}

const against = (n: FirstLookNeighbor) =>
  `Against ${n.profile.name}: ${gap("first paint", n.first_paint_ms)}, ${gap("largest paint", n.largest_paint_ms)}`;

const evidence = (row: FirstLookRow) => `${row.tests} test${row.tests === 1 ? "" : "s"}, ${row.loads} page load${row.loads === 1 ? "" : "s"}`;

const COLUMNS = { xs: "1fr auto auto", sm: "minmax(0,2fr) 90px 90px minmax(0,1.5fr)" };

function Row({ row }: { row: FirstLookRow }) {
  const [open, setOpen] = useState(false);
  const standing = row.ahead_pct === null ? "No neighbor yet"
    : Math.abs(row.ahead_pct) < 0.05 ? "Even with its neighbors"
      : `${Math.abs(row.ahead_pct).toFixed(1)}% ${row.ahead_pct > 0 ? "faster" : "slower"} than its neighbors`;
  return (
    <Box sx={{ borderBottom: 1, borderColor: "divider" }}>
      <Box component="button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        sx={{ display: "grid", gridTemplateColumns: COLUMNS, columnGap: 2, width: 1, py: 1, px: 0, minHeight: 44, alignItems: "center", textAlign: "left", font: "inherit", color: "inherit", bgcolor: "transparent", border: 0, cursor: "pointer" }}>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>{row.profile.name}<Typography component="span" variant="caption" color="text.secondary" sx={{ display: "block" }}>{evidence(row)}</Typography></Typography>
        <Typography variant="body2" sx={{ textAlign: "right", fontVariantNumeric: "tabular-nums" }}>{ms(row.first_paint_ms)}</Typography>
        <Typography variant="body2" sx={{ textAlign: "right", fontVariantNumeric: "tabular-nums" }}>{ms(row.largest_paint_ms)}</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ gridColumn: { xs: "1 / -1", sm: "auto" } }}>{standing}</Typography>
      </Box>
      {open && (
        <Box sx={{ pb: 1.5 }}>
          {row.neighbors.map((n, i) => <Typography key={i} variant="body2" color="text.secondary">{against(n)}.</Typography>)}
        </Box>
      )}
    </Box>
  );
}

/** What the first looks found, without the crown. Needs nothing but the rows, so any page can show it. */
export function FirstLookTable({ rows }: { rows: FirstLookRow[] }) {
  const [all, setAll] = useState(false);
  if (rows.length === 0) return null;
  return (
    <Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        Each profile was only compared with the ones tested right before and after it. These are a few page loads each, so read the order as a hint, not a ranking.
      </Typography>
      <Box sx={{ display: "grid", gridTemplateColumns: COLUMNS, columnGap: 2, pb: 0.5, borderBottom: 1, borderColor: "divider", typography: "caption", color: "text.secondary" }}>
        <span>Profile</span>
        <Box sx={{ textAlign: "right" }}>First paint</Box>
        <Box sx={{ textAlign: "right" }}>Largest paint</Box>
        <Box sx={{ display: { xs: "none", sm: "block" } }}>Against its neighbors</Box>
      </Box>
      {(all ? rows : rows.slice(0, FEW)).map((r) => <Row key={r.profile.fingerprint} row={r} />)}
      {rows.length > FEW && <Button onClick={() => setAll(!all)} sx={{ mt: 1 }}>{all ? "Show fewer" : `Show all ${rows.length}`}</Button>}
    </Box>
  );
}

function Start({ onClose, onStart }: { onClose: () => void; onStart: (ask: { top: number; loads: number; untimed: boolean; tonight: boolean }) => void }) {
  const [typed, setTyped] = useState("");
  const [loads, setLoads] = useState(1);
  const [plan, setPlan] = useState<FirstLookPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [when, setWhen] = useState<"now" | "tonight">("now");
  const [untimed, setUntimed] = useState(false);
  useEffect(() => {
    api.firstLookPlan(MOST).then((p) => { setPlan(p); setTyped(String(p.choices.length)); }).catch((e) => setError(e instanceof Error ? e.message : "Couldn't read the profiles"));
  }, []);

  const most = plan?.choices.length ?? MOST;
  const top = /^\d+$/.test(typed) ? Number(typed) : 0;
  const wrong = plan !== null && (top < 2 || top > most);
  const chosen = plan?.choices.slice(0, top) ?? [];
  const count = (can: string) => chosen.filter((c) => c.can === can).length;
  const [free, held] = [count("any_time"), count("untimed")];
  const tonight = when === "tonight";
  const tests = tonight ? free + held + 1 : free + (untimed ? held : 0);
  const settings = list([...new Set(chosen.flatMap((c) => (c.can === "untimed" ? c.settings : [])))].sort());
  const once = plan ? tests * plan.turn_seconds[loads - 1] : 0;
  const night = plan?.night_from && plan.night_to ? (parseApiDate(plan.night_to).getTime() - parseApiDate(plan.night_from).getTime()) / 1000 : 0;
  const passes = once > 0 ? Math.floor(night / once) : 0;
  const eta = tonight
    ? passes >= 1
      ? `One pass of ${tests} tests takes ${aboutTime(once)}, so about ${passes} pass${passes === 1 ? " fits" : "es fit"} before the end.`
      : `One pass of ${tests} tests takes ${aboutTime(once)}, longer than the night, so not every profile gets a test.`
    : `${tests} tests take ${aboutTime(once)} of PC time.`;
  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>First look: a quick test of each profile</DialogTitle>
      <DialogContent>
        <Typography variant="body2">
          The profiles are shuffled and tested once each on a PC, one after another. Each is compared with the one before and after it. None is treated as the best, and this can&apos;t change your winner.
        </Typography>
        <TextField size="small" label="How many profiles" value={typed} onChange={(e) => setTyped(e.target.value.trim())}
          inputProps={{ inputMode: "numeric" }} error={wrong} helperText={wrong ? `Type a number from 2 to ${most}.` : plan ? `${most} is all of them. A smaller number takes the best of the old rankings.` : " "}
          sx={{ mt: 2.5, mb: 1, width: 1, maxWidth: 360 }} />
        <RadioGroup row aria-label="Page loads per site" value={loads} onChange={(e) => setLoads(Number(e.target.value))} sx={{ mb: 1 }}>
          <FormControlLabel value={1} control={<Radio />} label="1 load per site" />
          <FormControlLabel value={2} control={<Radio />} label="2 loads per site" />
        </RadioGroup>
        {error && <Alert severity="error">{error}</Alert>}
        {!plan && !error && <Loading />}
        {plan && !wrong && (
          <>
            <Typography variant="body2" sx={{ fontWeight: 700 }} role="status">{tests < 2 ? "Fewer than two of these can be tested this way." : eta}</Typography>
            <Typography variant="body2" sx={{ mt: 1 }}>
              {free} of these {chosen.length} can be tested in the daytime.
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {held > 0 && `${held} change ${settings}, which nobody has timed on your connection yet. `}
              {plan.never > 0 && `${plan.never} more can't be set on this firewall. `}
              {plan.already > 0 && `${plan.already} the PC has already raced are left out.`}
            </Typography>
            <RadioGroup value={when} onChange={(e) => setWhen(e.target.value as "now" | "tonight")} sx={{ mt: 1.5 }}>
              <FormControlLabel value="now" control={<Radio />} label="Now, whenever a PC is free" />
              {!tonight && held > 0 && (
                <FormControlLabel sx={{ ml: 3 }} control={<Checkbox checked={untimed} onChange={(e) => setUntimed(e.target.checked)} />}
                  label={`Also test the ${held} that change ${settings}. If one interrupts your connection twice, that setting isn't switched again.`} />
              )}
              {plan.night_from && plan.night_to && (
                <FormControlLabel value="tonight" control={<Radio />} label={`Instead of the nightly race, ${fmtDateTime(plan.night_from)} to ${fmtDateTime(plan.night_to)}`} />
              )}
            </RadioGroup>
            <Alert severity="info" sx={{ mt: 1.5 }}>
              {tonight
                ? "The race sits out this one night, and so does any check of SQM off against your current winner. SQM off is in this list instead. When every profile has had its test, they're shuffled and go again until the end. Your firewall settings change for each test and go back at the end."
                : `Your live firewall settings change for each test, for everyone on your network. It stops for anything else that's waiting, puts your settings back, and carries on after.`}
            </Alert>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!plan || wrong || tests < 2} onClick={() => onStart({ top, loads, untimed, tonight })}>
          {tonight ? "Book it" : `Test ${tests}`}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export default function FirstLook({ onError }: { onError: (message: string) => void }) {
  const [view, setView] = useState<FirstLookView | null>(null);
  const [starting, setStarting] = useState(false);
  const [saving, setSaving] = useState(false);
  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setView(await api.firstLook());
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);
  const send = async (what: () => Promise<FirstLookView>) => {
    setSaving(true);
    setStarting(false);
    try {
      setView(await what());
    } catch (e) {
      onError(e instanceof Error ? e.message : "Couldn't start it");
    } finally {
      setSaving(false);
    }
  };

  if (!view) return null;
  const open = ["booked", "waiting", "testing", "restoring"].includes(view.state);
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Typography variant="h6" component="h2">First look, without the crown</Typography>
        <Typography variant="body2" role="status">
          {view.state === "none" ? "Tests many old profiles once each, each against the next, to see where to look." : view.says}
        </Typography>
        {view.state !== "none" && view.state !== "booked" && (
          <Box sx={{ mt: 1 }}>
            {open && <LinearProgress variant="determinate" aria-label="Tests done" value={view.total ? (100 * view.done) / view.total : 0} sx={{ mb: 0.5 }} />}
            <Typography variant="body2" color="text.secondary">
              {view.done} of {view.total} tests done.
              {open && view.seconds_left ? ` ${aboutTime(view.seconds_left).replace(/^./, (c) => c.toUpperCase())} of PC time left.` : ""}
            </Typography>
          </Box>
        )}
        {view.skipped.map((s) => <Typography key={s} variant="body2" color="text.secondary">Passed over: {s}</Typography>)}
        <Stack direction="row" spacing={1} sx={{ mt: 1.5, mb: view.rows.length ? 2.5 : 0 }}>
          {open
            ? <Button variant="outlined" disabled={saving || view.state === "restoring"} onClick={() => void send(api.stopFirstLook)}>{view.state === "booked" ? "Cancel it" : "Stop"}</Button>
            : <Button variant="contained" disabled={saving} onClick={() => setStarting(true)}>{view.state === "none" ? "Start a first look" : "Go again with new neighbors"}</Button>}
        </Stack>
        <FirstLookTable rows={view.rows} />
      </CardContent>
      {starting && <Start onClose={() => setStarting(false)} onStart={(ask) => void send(() => api.startFirstLook(ask))} />}
    </Card>
  );
}
