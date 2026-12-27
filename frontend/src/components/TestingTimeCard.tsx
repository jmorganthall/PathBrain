// How testing time on a PC is split between the best profiles, their challengers and untested ones.
import { useEffect, useState } from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { TestingTime } from "../api/types";

type Part = "top" | "challengers" | "untested";
const PARTS: { part: Part; title: string; says: string }[] = [
  { part: "top", title: "Top profiles", says: "race each other, closest rivals first" },
  { part: "challengers", title: "Challengers", says: "each race a top profile" },
  { part: "untested", title: "Untested profiles", says: "get one quick test, only at night" },
];

export default function TestingTimeCard({ onError }: { onError: (message: string) => void }) {
  const [saved, setSaved] = useState<TestingTime | null>(null);
  const [now, setNow] = useState<TestingTime | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    api.testingTime().then((t) => { setSaved(t); setNow(t); }).catch(() => { /* the page already says when PathBrain doesn't answer */ });
  }, []);
  if (!now || !saved) return null;

  const sum = (o: Record<string, number>) => Object.values(o).reduce((a, b) => a + b, 0);
  const day = sum(now.day), night = sum(now.night);
  const wrong = day !== 100 ? `The day adds up to ${day}%. Make it 100%.` : night !== 100 ? `The night adds up to ${night}%. Make it 100%.` : null;
  const outside = now.rest_hours < 1 || now.rest_hours > 72 || now.top < 2 || now.top > 50 || now.challengers < 0 || now.challengers > 200;
  const changed = JSON.stringify(now) !== JSON.stringify(saved);

  const save = async () => {
    setSaving(true);
    try {
      const t = await api.setTestingTime(now);
      setSaved(t);
      setNow(t);
    } catch (e) {
      onError(e instanceof Error ? e.message : "Couldn't save");
    } finally {
      setSaving(false);
    }
  };
  const field = (label: string, value: number, set: (n: number) => void, max: number, unit: string) => (
    <TextField type="number" size="small" value={value} disabled={saving} onChange={(e) => set(Math.max(0, Math.round(Number(e.target.value))))}
      inputProps={{ "aria-label": label, min: 0, max, style: { textAlign: "right" } }} sx={{ width: 88 }} InputProps={{ endAdornment: unit || undefined }} />
  );
  const cell = { py: 1, borderTop: 1, borderColor: "divider" };

  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Typography variant="h6" component="h2">Testing time</Typography>
        <Typography variant="body2" color="text.secondary">How a PC&apos;s testing time is split. A group with nothing left to play gives its time to the others.</Typography>
        <Box component="table" sx={{ width: "100%", maxWidth: 560, borderCollapse: "collapse", mt: 1.5, typography: "body2" }}>
          <thead>
            <tr>
              <th aria-label="Group" />
              {["Day", "Night"].map((h) => <Box component="th" scope="col" key={h} sx={{ pb: 0.5, pl: 1, fontWeight: 400, color: "text.secondary", textAlign: "right" }}>{h}</Box>)}
            </tr>
          </thead>
          <tbody>
            {PARTS.map(({ part, title, says }) => (
              <tr key={part}>
                <Box component="th" scope="row" sx={{ ...cell, textAlign: "left", fontWeight: 400 }}>
                  <Box component="span" sx={{ fontWeight: 600, display: "block" }}>{title}</Box>
                  <Box component="span" sx={{ color: "text.secondary" }}>{says}</Box>
                </Box>
                <Box component="td" sx={{ ...cell, pl: 1, textAlign: "right" }}>
                  {part === "untested" ? <Box component="span" sx={{ color: "text.secondary", pr: 1.5 }}>None</Box>
                    : field(`${title} by day, percent`, now.day[part], (n) => setNow({ ...now, day: { ...now.day, [part]: n } }), 100, "%")}
                </Box>
                <Box component="td" sx={{ ...cell, pl: 1, textAlign: "right" }}>
                  {field(`${title} at night, percent`, now.night[part], (n) => setNow({ ...now, night: { ...now.night, [part]: n } }), 100, "%")}
                </Box>
              </tr>
            ))}
          </tbody>
        </Box>
        <Box sx={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) auto", alignItems: "center", rowGap: 1, columnGap: 1, maxWidth: 560, mt: 1.5, typography: "body2" }}>
          <span>Profiles in the top group</span>{field("Profiles in the top group", now.top, (n) => setNow({ ...now, top: n }), 50, "")}
          <span>Challengers after them</span>{field("Challengers after them", now.challengers, (n) => setNow({ ...now, challengers: n }), 200, "")}
          <span>Hours before the same two meet again</span>{field("Hours before the same two meet again", now.rest_hours, (n) => setNow({ ...now, rest_hours: n }), 72, "")}
        </Box>
        {wrong && <Typography variant="body2" color="warning.main" role="status" sx={{ mt: 1 }}>{wrong}</Typography>}
        {outside && <Typography variant="body2" color="warning.main" role="status" sx={{ mt: 1 }}>The top group takes 2 to 50 profiles, challengers 0 to 200, and the hours 1 to 72.</Typography>}
        {changed && (
          <Box sx={{ mt: 1.5, display: "flex", gap: 1 }}>
            <Button variant="contained" disabled={saving || !!wrong || outside} onClick={() => void save()}>Save</Button>
            <Button disabled={saving} onClick={() => setNow(saved)}>Undo</Button>
          </Box>
        )}
      </CardContent>
    </Card>
  );
}
