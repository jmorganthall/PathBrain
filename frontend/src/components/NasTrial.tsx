// The NAS's Edge against the PC: book a night, then read both side by side. It judges the NAS,
// never a profile.
import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { NasTrialView, TrialCall, TrialGap, TrialMatch, TrialSide } from "../api/types";
import { fmtDateTime } from "../utils/format";

const POLL_MS = 15_000;

const ms = (v: number | null | undefined) => (v === null || v === undefined ? "none yet" : `${Math.round(v)} ms`);
const share = (s: TrialSide | undefined) => (s && s.loads ? `${Math.round((100 * s.usable) / s.loads)}% of ${s.loads.toLocaleString()}` : "none yet");
const size = (v: number) => (Math.round(v) === 0 ? "even" : `${Math.abs(Math.round(v))} ms ${v > 0 ? "faster" : "slower"}`);
/** "12 ms faster, won 15 of 20". */
const faster = (g: TrialGap, pairs: number) => (g.ms === null ? "not measured" : `${size(g.ms)}, won ${g.wins} of ${pairs}`);

const SAYS: Record<TrialCall, string> = { same: "Same winner", opposite: "Names the other one", unclear: "Not settled" };
const cell = { py: 0.75, pl: 1.5, borderTop: 1, borderColor: "divider", textAlign: "right", verticalAlign: "top" } as const;
const head = { py: 0.5, pl: 1.5, textAlign: "right", fontWeight: 400, color: "text.secondary" } as const;

/** Rows down, the NAS and the PC across. */
function Beside({ label, rows }: { label: string; rows: [string, ReactNode, ReactNode][] }) {
  return (
    <Box component="table" sx={{ width: "100%", borderCollapse: "collapse", mt: 0.5, typography: "body2", fontVariantNumeric: "tabular-nums" }}>
      <thead>
        <tr>
          <Box component="th" scope="col" sx={{ ...head, pl: 0, textAlign: "left" }}>{label}</Box>
          <Box component="th" scope="col" sx={head}>NAS</Box>
          <Box component="th" scope="col" sx={head}>PC</Box>
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, nas, pc]) => (
          <tr key={name}>
            <Box component="th" scope="row" sx={{ ...cell, pl: 0, textAlign: "left", fontWeight: 400 }}>{name}</Box>
            <Box component="td" sx={cell}>{nas}</Box>
            <Box component="td" sx={cell}>{pc}</Box>
          </tr>
        ))}
      </tbody>
    </Box>
  );
}

function Match({ match }: { match: TrialMatch }) {
  const says = (c: TrialCall) => (match.enough ? SAYS[c] : "Too few pairs to settle");
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="body2">
        The PC had found <strong>{match.winner.name}</strong> better than <strong>{match.loser.name}</strong>. {match.pairs} pair{match.pairs === 1 ? "" : "s"} on each since.
      </Typography>
      <Beside label={match.winner.name} rows={[
        ["First paint", faster(match.nas_first_paint, match.pairs), faster(match.pc_first_paint, match.pairs)],
        ["Largest paint", faster(match.nas_largest_paint, match.pairs), faster(match.pc_largest_paint, match.pairs)],
        ["Answer", says(match.nas_says), says(match.pc_says)],
      ]} />
    </Box>
  );
}

function Results({ view }: { view: NasTrialView }) {
  const nas = view.sides.find((s) => s.device === "nas");
  const pc = view.sides.find((s) => s.device === "pc");
  if (!nas || !pc) return null;
  const judged = view.matches.filter((m) => m.enough);
  const agree = judged.filter((m) => m.nas_says === m.pc_says).length;
  return (
    <Box sx={{ mt: 1.5 }}>
      {judged.length > 0 && (
        <Typography variant="body2" sx={{ fontWeight: 700 }}>
          The NAS and the PC gave the same answer in {agree} of {judged.length} matchup{judged.length === 1 ? "" : "s"}.
        </Typography>
      )}
      <Beside label="Side by side" rows={[
        ["Usable page loads", share(nas), share(pc)],
        ["First paint: same profile twice differs by", ms(nas.first_paint_ms), ms(pc.first_paint_ms)],
        ["Largest paint: same profile twice differs by", ms(nas.largest_paint_ms), ms(pc.largest_paint_ms)],
      ]} />
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
        {nas.same_pairs} of {view.same_target} same-profile pairs measured.
        {nas.left_out.length > 0 && ` Left out on the NAS: ${nas.left_out.map((x) => `${x.loads} ${x.reason}`).join(", ")}.`}
        {view.unfinished > 0 && ` ${view.unfinished} pair${view.unfinished === 1 ? "" : "s"} broke off.`}
      </Typography>
      {view.matches.map((m) => <Match key={`${m.winner.fingerprint}:${m.loser.fingerprint}`} match={m} />)}
    </Box>
  );
}

export default function NasTrial() {
  const [view, setView] = useState<NasTrialView | null>(null);
  const [asking, setAsking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setView(await api.nasTrial());
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);
  const send = async (what: () => Promise<NasTrialView>) => {
    setSaving(true);
    setAsking(false);
    setError(null);
    try {
      setView(await what());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't do that");
    } finally {
      setSaving(false);
    }
  };

  if (!view) return null;
  const open = ["booked", "testing", "waiting"].includes(view.state);
  return (
    <Box>
      <Typography variant="body2" component="h3" sx={{ fontWeight: 700 }}>Can it stand in for the PC?</Typography>
      <Typography variant="body2" color="text.secondary" role="status" sx={{ mb: 1 }}>
        {view.says || (view.state === "none" ? "Give it a night beside the PC, on the same profiles, and compare the two." : "The last trial night is over.")}
      </Typography>
      {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
      {open
        ? <Button variant="outlined" disabled={saving} onClick={() => void send(api.stopNasTrial)}>{view.state === "booked" ? "Cancel it" : "Stop"}</Button>
        : <Button variant="outlined" disabled={saving || view.cannot !== null} onClick={() => setAsking(true)}>{view.state === "none" ? "Book a trial night" : "Book another night"}</Button>}
      {!open && view.cannot && <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>{view.cannot}</Typography>}
      <Results view={view} />
      <Dialog open={asking} onClose={() => setAsking(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Try the NAS beside the PC tonight?</DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            {view.night_from && view.night_to && `${fmtDateTime(view.night_from)} to ${fmtDateTime(view.night_to)}, instead of the nightly race. `}
            The PC and the NAS take turns, never at the same time. First your live profile against itself, {view.same_target} times, to see how much each machine varies on its own. Then your fastest profiles against your slowest, to see whether the NAS names the same winners.
          </Typography>
          <Alert severity="info" sx={{ mt: 1.5 }}>
            Your firewall settings change during the matchups and go back at the end. Nothing from this night can change your winner.
          </Alert>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAsking(false)}>Not now</Button>
          <Button variant="contained" onClick={() => void send(api.bookNasTrial)}>Book it</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
