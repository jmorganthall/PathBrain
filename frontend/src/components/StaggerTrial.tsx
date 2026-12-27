// Do pages compete when they load beside one another? Start the experiment, then read both ways side
// by side. It judges a way of loading pages, never a profile.
import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { StaggerMeasure, StaggerTrialView } from "../api/types";

const POLL_MS = 15_000;

const MEASURES: [StaggerMeasure, string][] = [
  ["first_paint", "First paint"], ["largest_paint", "Largest paint"],
  ["wait_after_first_paint", "Wait after first paint"], ["longest_freeze", "Longest freeze"],
];
const cell = { py: 0.75, pl: 1.5, borderTop: 1, borderColor: "divider", textAlign: "right" } as const;
const head = { py: 0.5, pl: 1.5, textAlign: "right", fontWeight: 400, color: "text.secondary", verticalAlign: "bottom" } as const;

const ms = (v: number) => `${Math.round(v)} ms`;
const signed = (v: number) => (Math.round(v) === 0 ? "same" : `${Math.abs(Math.round(v))} ms ${v > 0 ? "slower" : "faster"}`);

function Table({ caption, columns, rows }: { caption: string; columns: string[]; rows: string[][] }) {
  if (rows.length === 0) return null;
  return (
    <Box sx={{ overflowX: "auto", mt: 1.5 }}>
      <Box component="table" sx={{ width: "100%", borderCollapse: "collapse", typography: "body2", fontVariantNumeric: "tabular-nums" }}>
        <Box component="caption" sx={{ captionSide: "top", textAlign: "left", fontWeight: 700, color: "text.primary" }}>{caption}</Box>
        <thead>
          <tr>{columns.map((c, i) => <Box key={c} component="th" scope="col" sx={i ? head : { ...head, pl: 0, textAlign: "left" }}>{c}</Box>)}</tr>
        </thead>
        <tbody>
          {rows.map(([name, ...rest]) => (
            <tr key={name}>
              <Box component="th" scope="row" sx={{ ...cell, pl: 0, textAlign: "left", fontWeight: 400 }}>{name}</Box>
              {rest.map((v, i) => <Box key={columns[i + 1]} component="td" sx={cell}>{v}</Box>)}
            </tr>
          ))}
        </tbody>
      </Box>
    </Box>
  );
}

function Results({ view }: { view: StaggerTrialView }) {
  if (view.sites.length === 0) return null;
  return (
    <>
      {MEASURES.map(([measure, title]) => (
        <Box key={measure}>
          <Table
            caption={`${title}, per site`}
            columns={["Site", "One at a time", "Staggered", "Varies, one at a time", "Varies, staggered"]}
            rows={view.sites.filter((s) => s.measure === measure).map((s) => [
              s.site, ms(s.one_at_a_time), signed(s.slower_staggered), ms(s.scatter_one_at_a_time), ms(s.scatter_staggered)])}
          />
          <Table
            caption={`${title}, against SQM off`}
            columns={["Profile", "One at a time", "Staggered"]}
            rows={view.profiles.filter((p) => p.measure === measure).map((p) => [
              view.names[p.fingerprint] ?? p.fingerprint, signed(p.one_at_a_time), signed(p.staggered)])}
          />
        </Box>
      ))}
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
        {view.loads.map((l) => `${l.staggered ? "Staggered" : "One at a time"}: ${l.usable} of ${l.loads} page loads usable.`).join(" ")}
      </Typography>
    </>
  );
}

export default function StaggerTrial() {
  const [view, setView] = useState<StaggerTrialView | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setView(await api.staggerTrial());
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);
  const send = async (what: () => Promise<StaggerTrialView>) => {
    setSaving(true);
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
  const open = view.state === "waiting" || view.state === "testing";
  const pairs = view.trial?.pairs.length ?? 0;
  return (
    <Box>
      <Typography variant="body1" component="h2" sx={{ fontWeight: 700 }}>Staggered loading test</Typography>
      <Typography variant="body2" color="text.secondary">
        Loads your test sites one at a time, then 2 seconds apart, on SQM off and up to three profiles. Your firewall
        settings change while it runs and go back after. Other tests wait for it, and nothing it measures can change your winner.
      </Typography>
      <Typography variant="body2" role="status" sx={{ my: 1 }}>
        {view.trial && `${view.trial.device}: ${pairs}${view.pairs_planned ? ` of ${view.pairs_planned}` : ""} comparisons done. `}{view.says}
      </Typography>
      {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
      {open
        ? <Button variant="outlined" disabled={saving} onClick={() => void send(api.stopStaggerTrial)}>Stop</Button>
        : (
          <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
            {view.cannot === null && view.devices.map((d) => (
              <Button key={d} variant="outlined" disabled={saving} onClick={() => void send(() => api.startStaggerTrial(d))}>Start on {d}</Button>
            ))}
          </Stack>
        )}
      {!open && view.cannot && <Typography variant="body2" color="text.secondary">{view.cannot}</Typography>}
      <Results view={view} />
    </Box>
  );
}
