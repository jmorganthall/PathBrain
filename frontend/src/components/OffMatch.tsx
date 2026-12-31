// Does shaping help at all? SQM off races the profiles in front once each, then stops by itself.
import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { OffMatchView } from "../api/types";

const POLL_MS = 15_000;
const WORDS = { first_paint: "First paint", largest_paint: "Largest paint" };

export default function OffMatch() {
  const [view, setView] = useState<OffMatchView | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setView(await api.offMatch());
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);
  const send = async (what: () => Promise<OffMatchView>) => {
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
  return (
    <Box sx={{ my: 2 }}>
      <Typography variant="body1" component="h2" sx={{ fontWeight: 700 }}>SQM off match</Typography>
      <Typography variant="body2" color="text.secondary">
        Races SQM off against the profiles in front, one page at a time. Your connection runs without shaping for a few
        minutes at a time, other tests wait, and your firewall settings go back after.
      </Typography>
      <Typography variant="body2" role="status" sx={{ my: 1 }}>
        {view.state !== "none" && `${view.pairs} of ${view.pairs_planned} comparisons done. `}{view.says}
      </Typography>
      {view.gaps.map((g) => {
        const ms = Math.round(g.slower_ms);
        return (
          <Typography key={g.measure} variant="body2">
            {WORDS[g.measure]}: SQM off is {ms === 0 ? "level" : `${Math.abs(ms)} ms ${ms > 0 ? "slower" : "faster"}`}, and
            was faster in {g.faster_in} of {view.compared} comparisons.
          </Typography>
        );
      })}
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
      <Button variant="outlined" disabled={saving} sx={{ mt: 1 }}
        onClick={() => void send(open ? api.stopOffMatch : api.startOffMatch)}>{open ? "Stop" : "Start"}</Button>
    </Box>
  );
}
