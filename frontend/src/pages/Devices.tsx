// Devices: every machine that can run tests, what each is doing now, and a way to start one.
import { useCallback, useEffect, useRef, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import DevicesIcon from "@mui/icons-material/Devices";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";

import { api } from "../api/client";
import type { DevicesView, PcLink, TestDevice, TestingHours, TestPlan } from "../api/types";
import ForceTestDialog from "../components/ForceTestDialog";
import ConnectBrowser, { JustConnected } from "../components/ConnectBrowser";
import AlldayCard from "../components/AlldayCard";
import FirstLook from "../components/FirstLook";
import LineUp from "../components/LineUp";
import OffMatch from "../components/OffMatch";
import StaggerTrial from "../components/StaggerTrial";
import DeviceRow, { forcing } from "../components/DeviceRow";
import { ExtensionDownloadIcon } from "../components/ExtensionDownload";
import NightCard from "../components/NightCard";
import TestingTimeCard from "../components/TestingTimeCard";
import LabArrivalsCard from "../components/LabArrivalsCard";
import Loading from "../components/Loading";
import PageHeader from "../components/PageHeader";
import TestingHoursDialog from "../components/TestingHoursDialog";
import { useQueuedAction } from "../hooks/useQueuedAction";
import { aboutTime } from "../utils/format";

const POLL_MS = 10_000;
/** While a forced test runs, so its progress keeps up. */
const FAST_POLL_MS = 1_500;
/** The select's value for "no PC chosen"; a device name can't be empty. */
const ANY = "";

const lasts = (m: number) => `${m} minute${m === 1 ? "" : "s"}`;
export default function Devices() {
  const [view, setView] = useState<DevicesView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [minutes, setMinutes] = useState(30);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState<{ device: string | null; minutes: number | null } | null>(null);
  const [hoursOf, setHoursOf] = useState<TestDevice | null>(null);
  const queue = useQueuedAction(setToast);

  const refresh = useCallback(async () => {
    try {
      setView(await api.devices());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't read the devices");
    }
  }, []);
  // The timer skips a turn while its last look is still on its way, so a slow server isn't asked
  // again and again.
  const asked = useRef(false);
  const poll = useCallback(async () => {
    if (asked.current || document.visibilityState !== "visible") return;
    asked.current = true;
    await refresh();
    asked.current = false;
  }, [refresh]);

  const busy = forcing(view?.forced);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void poll(), busy ? FAST_POLL_MS : POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh, poll, busy]);

  const save = async (lab: { enabled?: boolean; device?: string | null }) => {
    setSaving(true);
    try {
      await api.updateConfig({ lab });
      await refresh();
    } catch (e) {
      setToast(e instanceof Error ? e.message : "Couldn't save");
    } finally {
      setSaving(false);
    }
  };

  const plan: TestPlan | undefined = view?.plans.find((p) => p.minutes === minutes);

  const start = async () => {
    if (plan?.start === "confirm") {
      setAsking({ device: plan.device, minutes });
      return;
    }
    if (plan?.start === "quick") {
      await force(plan.device, minutes);
      return;
    }
    await queue.submit({ label: `Test current profile · ${minutes} min`, run: () => api.currentTestStart(minutes) });
    await refresh();
  };

  const force = async (device: string | null, length: number | null) => {
    setAsking(null);
    // The warning already said whether something else is running, so there is no second confirm.
    await queue.submit({ label: `${length === null ? "Forced" : lasts(length)} test on ${device ?? "the unnamed PC"}`, run: () => api.forceTest(device, length), alwaysQueue: true });
    await refresh();
  };

  const setLink = async (device: string | null, link: PcLink | null) => {
    try {
      await api.setPcLink(device, link);
    } catch (e) {
      setToast(e instanceof Error ? e.message : "Couldn't save the connection");
    }
    await refresh();
  };

  const saveHours = async (device: TestDevice, hours: TestingHours) => {
    await api.setPcHours(device.name, hours); // the dialog shows what went wrong
    setHoursOf(null);
    await refresh();
  };

  const disconnect = async (device: string) => {
    if (!window.confirm(`Disconnect ${device}? It stops testing until you connect it again. Its results are kept.`)) return;
    try {
      await api.disconnectPc(device);
      setToast(`${device} is disconnected.`);
    } catch (e) {
      setToast(e instanceof Error ? e.message : "Couldn't disconnect it");
    }
    await refresh();
  };

  const stopForced = async () => {
    try {
      await api.forceTestStop();
    } catch (e) {
      setToast(e instanceof Error ? e.message : "Couldn't stop it");
    }
    await refresh();
  };

  // A chosen PC that is not in the list (renamed, or never seen again) must stay visible.
  const names = new Set((view?.devices ?? []).flatMap((d) => (d.kind === "pc" && d.name ? [d.name] : [])));
  if (view?.chosen) names.add(view.chosen);

  return (
    <Box>
      <PageHeader
        title="Devices"
        icon={<DevicesIcon />}
        actions={view?.extension_version && <ExtensionDownloadIcon version={view.extension_version} />}
        actionsStayRight
        lead="The machines that can run tests. Press one for its results and settings."
        more="PCs connect to PathBrain through the browser extension and check in every 30 seconds. PathBrain doesn't search your network for them. In each test the NAS measures first, then one PC measures the same settings. PathBrain uses the highest-ranked PC that is free, and lets a PC finish a back-to-back pair before it switches. The score combines processor speed, cores, memory and the connection to PathBrain; once every PC has enough page loads, how steady they are counts too. A PC marked as Wi-Fi is used only when no other is free, and wired results are never compared with Wi-Fi ones."
      />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {!view && !error && <Loading />}
      {view && (
        <>
          <JustConnected testingOn={view.pc_testing_on} onTurnOn={() => void save({ enabled: true })} />
          <Card sx={{ mb: 2 }}>
            <CardContent>
              <Stack direction="row" spacing={1.5} alignItems="center">
                <TextField select size="small" label="Test for" value={minutes} sx={{ minWidth: 132 }}
                  onChange={(e) => setMinutes(Number(e.target.value))}>
                  {view.plans.map((p) => (
                    <MenuItem key={p.minutes} value={p.minutes}>{lasts(p.minutes)}</MenuItem>
                  ))}
                </TextField>
                <Button variant="contained" startIcon={<PlayArrowIcon />} sx={{ flex: { xs: 1, sm: "none" } }}
                  disabled={queue.busy || busy || plan?.start === "unavailable"} onClick={() => void start()}>
                  Start a test
                </Button>
              </Stack>
              <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
                {plan?.what}
                {plan?.loads ? ` About ${plan.loads.toLocaleString()} page loads on the PC.` : ""}
                {plan?.seconds ? ` Done in ${aboutTime(plan.seconds)}.` : ""} Your firewall settings don&apos;t change.
              </Typography>
            </CardContent>
          </Card>
          <Card sx={{ mb: 2 }}>
            {view.devices.map((d) => (
              <DeviceRow key={`${d.kind}:${d.name ?? ""}`} device={d} view={view} onForce={(pc) => (pc.trial ? void force(pc.name, null) : setAsking({ device: pc.name, minutes: null }))} onStop={() => void stopForced()}
                onLink={(pc, link) => void setLink(pc.name, link)} onHours={setHoursOf} onDisconnect={(pc) => void disconnect(pc.name ?? "")} />
            ))}
            <ConnectBrowser sites={view.sites} devices={view.devices} />
          </Card>
          <NightCard onError={setToast} />
          <FirstLook onError={setToast} />
          <StaggerTrial />
          <OffMatch />
          <LineUp />
          <AlldayCard onError={setToast} />
          <TestingTimeCard onError={setToast} />
          <LabArrivalsCard compact />
          <Card>
            <CardContent>
              <Typography variant="h6" component="h2">How PCs are used</Typography>
              <FormControlLabel sx={{ display: "flex", justifyContent: "space-between", ml: 0, mr: -1, mt: 0.5, maxWidth: 480 }} labelPlacement="start"
                control={<Switch checked={view.pc_testing_on} disabled={saving} onChange={(e) => void save({ enabled: e.target.checked })} />}
                label="Use PCs in tests"
              />
              {(names.size > 1 || view.chosen !== null) && (
                <TextField select fullWidth size="small" label="Which PC" value={view.chosen ?? ANY} disabled={saving} sx={{ display: "flex", mt: 1.5, maxWidth: 480 }}
                  SelectProps={{ displayEmpty: true }} InputLabelProps={{ shrink: true }}
                  onChange={(e) => void save({ device: e.target.value === ANY ? null : e.target.value })}>
                  <MenuItem value={ANY}>Best one that&apos;s free</MenuItem>
                  {[...names].sort().map((n) => (
                    <MenuItem key={n} value={n}>Only {n}</MenuItem>
                  ))}
                </TextField>
              )}
              <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
                {view.decides_crown
                  ? "PC results pick the crown. If Auto-apply is on, the winner is written to the firewall."
                  : "PC results are recorded but don't pick the crown."}
              </Typography>
            </CardContent>
          </Card>
        </>
      )}
      <Snackbar open={!!toast} autoHideDuration={6000} onClose={() => setToast(null)} message={toast ?? ""} />
      {queue.dialog}
      {hoursOf && <TestingHoursDialog device={hoursOf} onClose={() => setHoursOf(null)} onSave={(h) => saveHours(hoursOf, h)} />}
      {asking && view && (
        <ForceTestDialog name={asking.device ?? "the unnamed PC"} seconds={(asking.minutes === null ? view.devices.find((d) => d.kind === "pc" && d.name === asking.device)?.forced_seconds : view.plans.find((p) => p.minutes === asking.minutes)?.seconds) ?? null}
          action={asking.minutes === null ? undefined : `Start the ${asking.minutes} minute test`}
          onCancel={() => setAsking(null)} onConfirm={() => void force(asking.device, asking.minutes)} />
      )}
    </Box>
  );
}
