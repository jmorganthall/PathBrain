// The one step between looking at a ranking and letting it pick the winner: says who would win and
// what happens to the firewall, before anything changes.
import { useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { GradePreview, RankMeasure } from "../api/types";

function firewall(p: GradePreview): string {
  const same = p.winner?.fingerprint === p.now?.fingerprint;
  if (!p.auto_apply) return "Auto-apply is off, so your firewall stays as it is.";
  const later = "After that, Auto-apply follows whoever wins by this rule.";
  if (same || !p.winner) return `Your firewall stays as it is for now. ${later}`;
  return `Auto-apply is on, so your firewall switches to ${p.winner.name} at its next check, or when a running test ends. ${later}`;
}

export default function GradeRuleDialog({ measures, days, onClose, onUsed }: { measures: RankMeasure[]; days: number; onClose: () => void; onUsed: () => void }) {
  const [seen, setSeen] = useState<GradePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const look = () =>
    api.gradePreview(measures, days).then(setSeen).catch((e: unknown) => setError(e instanceof Error ? e.message : "Couldn't work out the winner"));
  useEffect(() => {
    void look();
    // The rule is fixed while the dialog is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const press = async () => {
    if (!seen) return;
    setSaving(true);
    setError(null);
    try {
      await api.useGradeRule(seen.measures, seen.days, seen.winner?.fingerprint ?? null);
      onUsed();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Couldn't save the rule");
      setSaving(false);
      void look();
    }
  };

  const same = seen != null && seen.winner?.fingerprint === seen.now?.fingerprint;
  const title = !seen
    ? "Working out the winner…"
    : seen.refused
      ? `${seen.label.charAt(0).toUpperCase()}${seen.label.slice(1)} can't pick the winner yet`
      : same
        ? `${seen.winner?.name ?? "No profile"} stays the winner`
        : `${seen.winner?.name ?? "No profile"} becomes the winner`;

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={1.5}>
          {error && <Alert severity="error">{error}</Alert>}
          {seen?.refused && <Typography variant="body1">{seen.refused}</Typography>}
          {seen && !seen.refused && (
            <>
              <Typography variant="body1">
                {same ? "" : `It takes over from ${seen.now?.name ?? "no one"}. `}
                {firewall(seen)}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Judged by {seen.label} on {seen.days ? `the last ${seen.days} days of pairs` : "every pair so far"}: {seen.detail}
              </Typography>
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{seen?.refused ? "Close" : "Cancel"}</Button>
        {seen && !seen.refused && (
          <Button variant="contained" disabled={saving} onClick={() => void press()}>
            {same || !seen.auto_apply ? "Use this rule" : `Switch to ${seen.winner?.name ?? "it"}`}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
