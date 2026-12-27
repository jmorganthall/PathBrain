// The night: when it runs, how far it is, who is playing whom, and Stop.
import { useCallback, useEffect, useState } from "react";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import LinearProgress from "@mui/material/LinearProgress";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { NightView } from "../api/types";
import { fmtDateTime } from "../utils/format";

const POLL_MS = 5_000;

export default function NightCard({ onError }: { onError: (message: string) => void }) {
  const [view, setView] = useState<NightView | null>(null);
  const [saving, setSaving] = useState(false);
  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setView(await api.night());
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);
  const stop = async () => {
    setSaving(true);
    try {
      setView(await api.stopNight());
    } catch (e) {
      onError(e instanceof Error ? e.message : "Couldn't stop it");
    } finally {
      setSaving(false);
    }
  };

  if (!view || view.state === "off") return null;
  const all = view.tested + view.untried;
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Typography variant="h6" component="h2">Tonight</Typography>
        <Typography variant="body2" role="status">{view.says}</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
          {fmtDateTime(view.starts_at)} to {fmtDateTime(view.ends_at)}.{" "}
          {view.state === "booked" && "Every profile the PC hasn't tried gets one light test. The fastest then play each other until morning."}
        </Typography>
        {all > 0 && (
          <>
            <LinearProgress variant="determinate" aria-label="Profiles tested" value={(100 * view.tested) / all} sx={{ mt: 1.5, mb: 0.5 }} />
            <Typography variant="body2" color="text.secondary">{view.tested} of {all} profiles have been tested on the PC.</Typography>
          </>
        )}
        {view.playing.length > 0 && (
          <Typography variant="body2" sx={{ mt: 1 }}>
            Fastest so far, now playing each other: {view.playing.map((p) => p.name).join(", ")}. A first impression, not a result.
          </Typography>
        )}
        {(view.state === "waiting" || view.state === "testing") && (
          <Button variant="outlined" disabled={saving} onClick={() => void stop()} sx={{ mt: 1.5 }}>Stop for tonight</Button>
        )}
      </CardContent>
    </Card>
  );
}
