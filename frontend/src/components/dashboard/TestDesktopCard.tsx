// The test desktop: is the PC that measures pages connected, and is it measuring?
import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Collapse from "@mui/material/Collapse";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Typography from "@mui/material/Typography";

import DownloadIcon from "@mui/icons-material/Download";

import { api } from "../../api/client";
import type { LabStatus } from "../../api/types";
import { fmtDateTime } from "../../utils/format";
import { HelpTip } from "../Explain";

const POLL_MS = 10_000;

const SAYS: Record<LabStatus["state"], string> = {
  no_token: "PathBrain has no upload token, so a PC can't connect. Set PATHBRAIN_FIELD_INGEST_TOKEN on the server.",
  off: "Off. Only the NAS is measuring.",
  never_seen: "No PC has connected since PathBrain started.",
  gone: "The PC stopped checking in. Its test browser may be closed, or the PC asleep.",
  in_use: "Connected. Someone is using the PC, so it waits until it has been idle for 5 minutes.",
  ready: "Connected and ready. It measures in the next test.",
  measuring: "Loading pages now.",
};

export default function TestDesktopCard() {
  const [status, setStatus] = useState<LabStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [steps, setSteps] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setStatus(await api.labStatus());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't read the test PC's status");
    }
  }, []);

  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);

  const toggle = async (enabled: boolean) => {
    setSaving(true);
    try {
      await api.updateConfig({ lab: { enabled } });
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save");
    } finally {
      setSaving(false);
    }
  };

  const seen = status?.check_in;
  const round = status?.last_round;
  const shipped = status?.extension_version;
  const outdated = !!(shipped && seen?.version && seen.version !== shipped);
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" useFlexGap>
          <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
            Test PC{seen?.device ? ` · ${seen.device}` : ""}
            <HelpTip title="A wired desktop that loads real pages in Edge or Chrome. In each test the NAS measures first, then the PC gets a turn with the same profile still applied, which makes each test longer." />
          </Typography>
          <FormControlLabel
            control={
              <Switch
                checked={status?.enabled ?? false}
                disabled={!status || saving}
                onChange={(e) => void toggle(e.target.checked)}
              />
            }
            label="Measure on the PC"
          />
        </Stack>
        {status && <Typography variant="body2">{SAYS[status.state]}</Typography>}
        {(seen || round) && (
          <Typography variant="body2" color="text.secondary">
            {seen ? `Last heard from ${fmtDateTime(seen.at)}.` : ""}
            {round ? ` Last round ${fmtDateTime(round.at)}: ${round.loads} of ${round.expected} pages recorded.` : ""}
          </Typography>
        )}
        {status && (
          <Typography variant="body2" color="text.secondary">
            {status.decides_crown
              ? "The PC's results pick the crown. If Auto-apply is on, the winner is written to the firewall."
              : "The PC's results are recorded but don't pick the crown."}
          </Typography>
        )}
        {outdated && (
          <Alert severity="info" sx={{ mt: 1 }}>
            The PC runs extension {seen?.version}; this PathBrain comes with {shipped}. Download it, replace the files
            in the same folder, then press Reload on edge://extensions.
          </Alert>
        )}
        {shipped && (
          <>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mt: 1.5 }}>
              <Button size="small" variant="outlined" startIcon={<DownloadIcon />} href={api.labExtensionUrl()} download>
                Download the extension
              </Button>
              <Button size="small" onClick={() => setSteps((s) => !s)} aria-expanded={steps}>
                {steps ? "Hide setup steps" : "Setup steps"}
              </Button>
            </Stack>
            <Collapse in={steps} unmountOnExit>
              <Box component="ol" sx={{ pl: 3, my: 1, typography: "body2", maxWidth: 720, "& li": { mb: 0.5 } }}>
                <li>On the PC, unzip the download somewhere it can stay.</li>
                <li>
                  Double-click <code>start-lab-browser.cmd</code>. It opens a separate Edge used only for testing.
                </li>
                <li>
                  In that Edge, open <code>edge://extensions</code>, turn on Developer mode, choose Load unpacked and
                  pick the <code>pathbrain-extension</code> folder.
                </li>
                <li>
                  Click the extension's toolbar icon, then Settings. PathBrain's address is filled in; enter the token
                  set as <code>PATHBRAIN_FIELD_INGEST_TOKEN</code> on the server and save.
                </li>
                <li>Turn on Lab mode, save, and press Test it now.</li>
                <li>Press Test while locked, then lock the PC for 4 minutes, to check it can measure while locked.</li>
                <li>Turn on Measure on the PC above. To measure right away, press Run now in the extension.</li>
              </Box>
            </Collapse>
          </>
        )}
        {status?.clock_skewed && (
          <Alert severity="warning" sx={{ mt: 1 }}>
            The PC's clock is {Math.abs(seen?.clock_skew_s ?? 0)} s off the server's, so some page loads may not count.
            Sync the clock on both.
          </Alert>
        )}
        {error && (
          <Alert severity="error" sx={{ mt: 1 }}>
            {error}
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}
