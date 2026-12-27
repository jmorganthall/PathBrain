// When a PC may run tests by itself: one or more times of the week, each idle only or any time.
import { useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Typography from "@mui/material/Typography";

import type { TestDevice, TestingHours, TestingWindow } from "../api/types";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const LONG = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const WORKDAY: TestingWindow = { days: [0, 1, 2, 3, 4], start: "09:00", end: "17:00", needs_idle: true };
/** Offered beside the workday, so setting hours doesn't take the PC out of the nightly race. */
const NIGHT: TestingWindow = { days: [0, 1, 2, 3, 4, 5, 6], start: "22:00", end: "06:00", needs_idle: true };
const MOST = 14;

function daysText(days: number[]): string {
  const d = [...days].sort();
  if (d.length === 7) return "Every day";
  if (d.length > 2 && d[d.length - 1] - d[0] === d.length - 1) return `${DAYS[d[0]]} to ${DAYS[d[d.length - 1]]}`;
  return d.map((x) => DAYS[x]).join(", ");
}

function clock(t: string): string {
  const [h, m] = t.split(":").map(Number);
  return new Date(2000, 0, 1, h, m).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

/** Each time in words, such as "Mon to Fri, 9:00 AM to 5:00 PM, only when idle". */
export const hoursText = (hours: TestingHours): string[] =>
  hours.windows.map((w) => `${daysText(w.days)}, ${w.start === w.end ? "all day" : `${clock(w.start)} to ${clock(w.end)}`}, ${w.needs_idle ? "only when idle" : "even in use"}`);

function Window({ w, n, onChange, onRemove }: { w: TestingWindow; n: number; onChange: (w: TestingWindow) => void; onRemove: () => void }) {
  const label = `Time ${n}`;
  return (
    <Box role="group" aria-label={label} sx={{ py: 2, borderTop: 1, borderColor: "divider" }}>
      <ToggleButtonGroup size="small" fullWidth value={w.days} aria-label={`${label}, days`} onChange={(_e, days: number[]) => onChange({ ...w, days })}>
        {DAYS.map((d, i) => <ToggleButton key={d} value={i} aria-label={LONG[i]} sx={{ px: 0, minHeight: 40, textTransform: "none" }}>{d}</ToggleButton>)}
      </ToggleButtonGroup>
      <Stack direction="row" spacing={1.5} sx={{ mt: 2 }}>
        <TextField type="time" size="small" label="From" value={w.start} fullWidth InputLabelProps={{ shrink: true }} onChange={(e) => onChange({ ...w, start: e.target.value })} />
        <TextField type="time" size="small" label="To" value={w.end} fullWidth InputLabelProps={{ shrink: true }} onChange={(e) => onChange({ ...w, end: e.target.value })}
          helperText={w.end && w.start && w.end <= w.start ? "The next day" : undefined} />
      </Stack>
      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mt: 1 }}>
        <FormControlLabel control={<Switch checked={w.needs_idle} onChange={(e) => onChange({ ...w, needs_idle: e.target.checked })} />} label="Only when idle" />
        <Button size="small" color="inherit" aria-label={`Remove time ${n}`} onClick={onRemove}>Remove</Button>
      </Stack>
      {!w.needs_idle && (
        <Typography variant="body2" color="text.secondary">
          A PathBrain tab group opens behind your own tabs while it tests. These page loads are kept apart and don&apos;t pick the winner.
        </Typography>
      )}
    </Box>
  );
}

export default function TestingHoursDialog({ device, onClose, onSave }: {
  device: TestDevice;
  onClose: () => void;
  /** Rejects with the reason when the hours can't be saved. */
  onSave: (hours: TestingHours) => Promise<void>;
}) {
  const [windows, setWindows] = useState<TestingWindow[]>(device.hours?.windows ?? [WORKDAY, NIGHT]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const incomplete = windows.some((w) => !w.days.length || !w.start || !w.end);

  const save = async () => {
    setSaving(true);
    try {
      await onSave({ windows, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save the hours");
      setSaving(false);
    }
  };

  return (
    <Dialog open onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle>Testing hours for {device.name ?? "this PC"}</DialogTitle>
      <DialogContent>
        <Typography variant="body2" sx={{ mb: 2 }}>
          {windows.length
            ? "PathBrain starts tests on this PC only at these times. That includes the nightly race, so keep a time for the night."
            : "No times set, so PathBrain tests on this PC whenever it's idle."}
        </Typography>
        {windows.map((w, i) => (
          <Window key={i} w={w} n={i + 1} onChange={(x) => setWindows(windows.map((o, j) => (j === i ? x : o)))} onRemove={() => setWindows(windows.filter((_o, j) => j !== i))} />
        ))}
        {windows.length < MOST && (
          <Button size="small" onClick={() => setWindows([...windows, WORKDAY])}>
            Add a time
          </Button>
        )}
        {error && <Alert severity="error" sx={{ mt: 1.5 }}>{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={saving || incomplete} onClick={() => void save()}>Save</Button>
      </DialogActions>
    </Dialog>
  );
}
