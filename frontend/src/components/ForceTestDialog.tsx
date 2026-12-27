// The warning before Force test now: what is about to happen on that PC, and that it's disruptive.
import { useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { QueueStatus } from "../api/types";
import { aboutTime } from "../utils/format";

export default function ForceTestDialog({ name, seconds, action = "Force test now", onCancel, onConfirm }: {
  name: string;
  /** About how long the test takes on that PC; null: unknown. */
  seconds: number | null;
  /** The confirm button. */
  action?: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const [queue, setQueue] = useState<QueueStatus | null>(null);
  useEffect(() => {
    // Best effort: without it the test still queues, and the page says so.
    api.jobQueue().then(setQueue).catch(() => undefined);
  }, []);
  const waits = queue && (queue.busy || queue.queue_depth > 0);
  return (
    <Dialog open onClose={onCancel} maxWidth="sm" fullWidth>
      <DialogTitle>Test now on {name}?</DialogTitle>
      <DialogContent>
        <Typography variant="body2">It runs even if someone is using {name}. Their own tab stays in front.</Typography>
        <Box component="ul" sx={{ pl: 2.5, my: 1.5, typography: "body2", "& li": { mb: 0.5 } }}>
          <li>A tab group named PathBrain opens in their browser and loads pages{seconds === null ? "" : ` for ${aboutTime(seconds)}`}. The browser shows a bar saying PathBrain is debugging it. That's expected.</li>
          <li>Heavy use, such as a video call or a download, can spoil the results. Pages loaded while the PC is very busy aren't used.</li>
          <li>Firewall settings don't change. It measures the ones in use now.</li>
          <li>Its page loads count for the profile in use now, but not in head-to-heads, because someone may be using the PC.</li>
          <li>To stop it, press Stop here, or on {name} close the PathBrain tab group or press Cancel on that bar.</li>
        </Box>
        {waits && (
          <Alert severity="warning">
            PathBrain is busy{queue.blocked_by ? ` with ${queue.blocked_by}` : ""}. The test starts when that ends. If it
            takes more than 10 minutes, the test is dropped.
          </Alert>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onCancel}>Cancel</Button>
        <Button variant="contained" color="warning" onClick={onConfirm}>{action}</Button>
      </DialogActions>
    </Dialog>
  );
}
