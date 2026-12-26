// Devices: every machine that can run tests, what each is doing now, and a way to start one.
import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import LinearProgress from "@mui/material/LinearProgress";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import ComputerIcon from "@mui/icons-material/Computer";
import DevicesIcon from "@mui/icons-material/Devices";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import StorageIcon from "@mui/icons-material/Storage";

import { api } from "../api/client";
import type { DevicesView, ForcedTest, PcLink, TestDevice, TestPlan } from "../api/types";
import ForceTestDialog from "../components/ForceTestDialog";
import ExtensionDownload, { ExtensionDownloadIcon } from "../components/ExtensionDownload";
import LabArrivalsCard from "../components/LabArrivalsCard";
import Loading from "../components/Loading";
import PageHeader, { SectionLabel } from "../components/PageHeader";
import { useQueuedAction } from "../hooks/useQueuedAction";
import { fmtDateTime, parseApiDate } from "../utils/format";

const POLL_MS = 10_000;
/** While a forced test runs, so its progress keeps up. */
const FAST_POLL_MS = 1_500;
/** The select's value for "no PC chosen"; a device name can't be empty. */
const ANY = "";

const STATES: Record<TestDevice["state"], { label: string; color: "success" | "info" | "warning" | "default"; what: string }> = {
  measuring: { label: "Measuring", color: "info", what: "Running a test now." },
  waiting: { label: "Waiting", color: "info", what: "Waiting while a PC measures." },
  idle: { label: "Online", color: "success", what: "Free to test." },
  ready: { label: "Ready", color: "success", what: "Online and free to test." },
  in_use: { label: "In use", color: "warning", what: "Online. It can test after 5 minutes with nobody using it." },
  gone: { label: "Offline", color: "default", what: "Not checking in, so it can't test." },
};

const nameOf = (d: TestDevice) => d.name ?? "Unnamed PC";
const count = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

const lasts = (m: number) => `${m} minute${m === 1 ? "" : "s"}`;
const titled = (t: ForcedTest) => (t.minutes === null ? "Forced test" : t.minutes === 1 ? "Quick check" : `${t.minutes} minute test`);

const forcing = (t: ForcedTest | null | undefined) => !!t && ["queued", "starting", "measuring"].includes(t.state);

/** Force test now on one PC: the button, then its progress with Stop, then the result. */
function ForceTest({ device, view, onForce, onStop }: DeviceCardProps) {
  const test = view.forced?.device === device.name ? view.forced : null;
  const result = device.last_forced;
  if (test && forcing(test)) {
    return (
      <Box sx={{ mt: 1.5, maxWidth: 480 }} role="status">
        <Typography variant="body2">
          {test.state === "measuring" && test.pages ? `${titled(test)}: ${test.minutes === null ? "" : `round ${test.round}, `}page ${Math.max(1, test.page)} of ${test.pages}.` : `${titled(test)}: ${test.message}`}
        </Typography>
        <Stack direction="row" spacing={2} alignItems="center">
          <LinearProgress sx={{ flex: 1 }} variant={test.pages ? "determinate" : "indeterminate"}
            value={test.pages ? (100 * Math.max(0, test.page - 1)) / test.pages : undefined} />
          <Button size="small" color="error" variant="outlined" onClick={onStop}>Stop</Button>
        </Stack>
      </Box>
    );
  }
  return (
    <Box sx={{ mt: 1.5 }}>
      <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap>
        <Button size="small" variant="outlined" color="warning" disabled={!!device.cannot_force || forcing(view.forced)}
          onClick={() => onForce(device)}>
          Force test now
        </Button>
        {device.cannot_force && <Typography variant="body2" color="text.secondary">{device.cannot_force}</Typography>}
      </Stack>
      {test && (test.state === "failed" || test.state === "stopped") && (
        <Alert severity={test.state === "failed" ? "error" : "info"} sx={{ mt: 1 }}>{titled(test)}: {test.message}</Alert>
      )}
      {result && (
        <Box sx={{ mt: 1.5 }}>
          <Typography variant="body2">{result.title}, {fmtDateTime(result.at)}: {result.note}</Typography>
          <Box component="ul" sx={{ m: 0, pl: 2.5, typography: "body2" }}>
            {result.sites.map((s) => (
              <li key={s.site}>
                {s.site}: {s.timings.map((t) => `${t.label} ${Math.round(t.ms).toLocaleString()} ms`).join(", ") || "no paint recorded"}
              </li>
            ))}
          </Box>
          <Typography variant="caption" color="text.secondary">
            This isn't used in rankings or head-to-heads.
          </Typography>
        </Box>
      )}
    </Box>
  );
}

/** Is that PC in the middle of its lock test? It doesn't check in meanwhile. */
const lockTesting = ({ lock_test: test }: TestDevice) =>
  !!test && !test.done && Date.now() - (parseApiDate(test.at)?.getTime() ?? 0) < 5 * 60_000;

/** Test while locked: starts it on that PC and shows what it found, in its own words. */
function LockTest({ device, onLockTest }: DeviceCardProps) {
  const test = device.lock_test;
  if (!device.can_lock_test && !test) return null;
  const running = lockTesting(device);
  return (
    <Box sx={{ mt: 1.5 }}>
      <Button size="small" variant="outlined" disabled={!device.can_lock_test || running} onClick={() => onLockTest(device)}>
        Test while locked
      </Button>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
        Checks whether its browser can still time pages while the PC is locked. Press it, lock the PC within 2 minutes and leave
        it for 6. The results show up here and count towards nothing.
      </Typography>
      {test && (
        <Box sx={{ mt: 1, typography: "body2" }} role="status">
          Lock test, {fmtDateTime(test.at)}{running ? ", running" : test.done ? "" : ", stopped part-way"}:
          <Box component="ul" sx={{ m: 0, pl: 2.5 }}>{test.lines.map((line) => <li key={line}>{line}</li>)}</Box>
        </Box>
      )}
    </Box>
  );
}

/** What gets this PC the current extension. */
function updateSteps(device: TestDevice): string {
  if (device.updates === "on") return "It installs the new one by itself when no test is running, queued or due within 30 minutes. If it doesn't, its toolbar button says why.";
  if (device.updates !== null) return "To let it update itself, open the extension's Settings on that PC and follow Automatic updates.";
  return "To update, unzip the new download over the old folder, then press Reload on the browser's extensions page. Don't remove the old one, or its settings are lost.";
}

const LINKS: Record<PcLink, string> = { wired: "Wired", wifi: "Wi-Fi" };
/** The select's value for a PC nobody has set. */
const NOT_SET = "none";

/** Wired or Wi-Fi: set by hand, with a suggestion, since a browser can't tell an extension. */
function Connection({ device, onLink }: DeviceCardProps) {
  const looks = device.rank?.looks ?? null;
  const differs = looks !== null && looks !== device.link;
  return (
    <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mt: 1.5 }}>
      <TextField select size="small" label="Connection" value={device.link ?? NOT_SET} sx={{ minWidth: 130 }}
        onChange={(e) => onLink(device, e.target.value === NOT_SET ? null : (e.target.value as PcLink))}>
        <MenuItem value={NOT_SET}>Not set</MenuItem>
        <MenuItem value="wired">{LINKS.wired}</MenuItem>
        <MenuItem value="wifi">{LINKS.wifi}</MenuItem>
      </TextField>
      {differs && (
        <>
          <Typography variant="body2" color="text.secondary">
            {device.link ? `At its last check it looked like ${LINKS[looks]}.` : `Looks like ${LINKS[looks]}, going by how steady its connection is.`}
          </Typography>
          <Button size="small" onClick={() => onLink(device, looks)}>Set to {LINKS[looks]}</Button>
        </>
      )}
    </Stack>
  );
}

/** Its place in the ranking PathBrain picks from, and why. */
function Rank({ device, view }: { device: TestDevice; view: DevicesView }) {
  if (!device.rank) {
    if (device.state === "gone" || !view.pc_testing_on) return null;
    const old = device.extension_version !== view.extension_version;
    return (
      <Typography variant="body2" color="text.secondary">
        {old ? "Not ranked: it needs the current extension to report its specs."
          : "Not ranked yet. It checks its own speed once nobody has used it for 5 minutes."}
      </Typography>
    );
  }
  const { place, of, score, why } = device.rank;
  return (
    <Typography variant="body2" color="text.secondary">
      {of > 1 ? `Ranked ${place} of ${of}, score ${score}` : `Score ${score}`}: {why.join(", ")}.
    </Typography>
  );
}

interface DeviceCardProps {
  device: TestDevice;
  view: DevicesView;
  onForce: (device: TestDevice) => void;
  onStop: () => void;
  onLink: (device: TestDevice, link: PcLink | null) => void;
  onLockTest: (device: TestDevice) => void;
}

function DeviceCard(props: DeviceCardProps) {
  const { device, view } = props;
  const state = STATES[device.state];
  const pc = device.kind === "pc";
  const passedOver = pc && view.chosen !== null && view.chosen !== device.name;
  const outdated = !!(view.extension_version && device.extension_version && device.extension_version !== view.extension_version);
  const history = [
    pc && device.state !== "measuring" && device.last_seen ? `Last check-in ${fmtDateTime(device.last_seen)}.` : "",
    device.last_measured ? `Last measured ${fmtDateTime(device.last_measured)}.` : "Hasn't measured yet.",
    device.tests ? `${count(device.tests, "test")}${device.pages ? `, ${count(device.pages, "page")}` : ""} so far.` : "",
  ];
  return (
    <Card>
      <CardContent>
        <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap>
          <Box sx={{ display: "flex", color: "text.secondary" }} aria-hidden>
            {pc ? <ComputerIcon /> : <StorageIcon />}
          </Box>
          <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600, wordBreak: "break-word" }}>
            {nameOf(device)}
          </Typography>
          <Chip size="small" label={state.label} color={state.color} variant="outlined" />
        </Stack>
        <Typography variant="body2" sx={{ mt: 1 }}>
          {lockTesting(device) ? "Running its lock test, so it isn't checking in." : state.what}
          {pc && !view.pc_testing_on ? " Testing on PCs is off, so it won't be used." : ""}
          {passedOver && view.pc_testing_on ? ` Only ${view.chosen} is set to measure, so it isn't used unless you press Run now on it.` : ""}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {history.filter(Boolean).join(" ")}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Measures {device.measures.join(", ")}.
        </Typography>
        {pc && <Rank device={device} view={view} />}
        {pc && <Connection {...props} />}
        {pc && device.state === "gone" && !lockTesting(device) && (
          <Box sx={{ mt: 1, typography: "body2" }}>
            On that PC, check that:
            <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
              <li>it is awake and its test browser is open</li>
              <li>the extension&apos;s Settings have PathBrain&apos;s address and token saved</li>
              <li>Lab mode is on and this PC&apos;s name is filled in</li>
            </Box>
            Removing the extension deletes those settings, so they need entering again after a reinstall.
          </Box>
        )}
        {outdated && (
          <Alert severity="info" sx={{ mt: 1 }}>
            {device.state === "gone"
              ? `It had extension ${device.extension_version} at its last check-in. If you have updated it since, the new version shows once it checks in again.`
              : `Runs extension ${device.extension_version}; this PathBrain comes with ${view.extension_version}. ${updateSteps(device)}`}
          </Alert>
        )}
        {device.locked_ok === false && (
          <Alert severity="warning" sx={{ mt: 1 }}>
            Its browser can&apos;t measure while the PC is locked: the pages aren&apos;t drawn, so none count. Leave it unlocked for tests.
          </Alert>
        )}
        {device.locked_ok && <Typography variant="body2" color="text.secondary">Can measure while locked.</Typography>}
        {device.clock_skew_s !== null && (
          <Alert severity="warning" sx={{ mt: 1 }}>
            Its clock is {Math.abs(device.clock_skew_s)} s off the server's, so some page loads may not count.
          </Alert>
        )}
        {pc && <ForceTest {...props} />}
        {pc && <LockTest {...props} />}
      </CardContent>
    </Card>
  );
}

export default function Devices() {
  const [view, setView] = useState<DevicesView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [minutes, setMinutes] = useState(30);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState<{ device: string | null; minutes: number | null } | null>(null);
  const queue = useQueuedAction(setToast);

  const refresh = useCallback(async () => {
    try {
      setView(await api.devices());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't read the devices");
    }
  }, []);

  const busy = forcing(view?.forced);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), busy ? FAST_POLL_MS : POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh, busy]);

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

  const lockTest = async (device: TestDevice) => {
    try {
      await api.lockTest(device.name);
      setToast(`Lock ${nameOf(device)} within 2 minutes, then leave it for 6.`);
    } catch (e) {
      setToast(e instanceof Error ? e.message : "Couldn't start it");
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
        lead="The machines that can run tests, and what each is doing now."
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
          <Card sx={{ mb: 2 }}>
            <CardContent>
              <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap>
                <TextField select size="small" label="Test for" value={minutes} sx={{ minWidth: 120 }}
                  onChange={(e) => setMinutes(Number(e.target.value))}>
                  {view.plans.map((p) => (
                    <MenuItem key={p.minutes} value={p.minutes}>{lasts(p.minutes)}</MenuItem>
                  ))}
                </TextField>
                <Button variant="contained" startIcon={<PlayArrowIcon />} disabled={queue.busy || busy || plan?.start === "unavailable"} onClick={() => void start()}>
                  Start a test
                </Button>
              </Stack>
              <Typography variant="body2" sx={{ mt: 1 }}>
                {plan?.what}
                {plan?.loads ? ` About ${plan.loads.toLocaleString()} page loads on the PC.` : ""}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                It measures the settings the firewall has now and doesn't change them.
              </Typography>
            </CardContent>
          </Card>
          <LabArrivalsCard />
          <Stack spacing={2} sx={{ mb: 3 }}>
            {view.devices.map((d) => (
              <DeviceCard key={`${d.kind}:${d.name ?? ""}`} device={d} view={view} onForce={(pc) => setAsking({ device: pc.name, minutes: null })} onStop={() => void stopForced()}
                onLink={(pc, link) => void setLink(pc.name, link)} onLockTest={(pc) => void lockTest(pc)} />
            ))}
          </Stack>
          <SectionLabel>Testing on PCs</SectionLabel>
          <Card>
            <CardContent>
              {!view.token_set && (
                <Alert severity="warning" sx={{ mb: 1.5 }}>
                  PathBrain has no upload token, so a PC can't connect. Set PATHBRAIN_FIELD_INGEST_TOKEN on the server.
                </Alert>
              )}
              <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
                <FormControlLabel
                  control={<Switch checked={view.pc_testing_on} disabled={saving} onChange={(e) => void save({ enabled: e.target.checked })} />}
                  label="Use PCs in tests"
                />
                {(names.size > 1 || view.chosen !== null) && (
                  <TextField select size="small" label="Which PC" value={view.chosen ?? ANY} disabled={saving} sx={{ minWidth: 180 }}
                    SelectProps={{ displayEmpty: true }} InputLabelProps={{ shrink: true }}
                    onChange={(e) => void save({ device: e.target.value === ANY ? null : e.target.value })}>
                    <MenuItem value={ANY}>Best one that&apos;s free</MenuItem>
                    {[...names].sort().map((n) => (
                      <MenuItem key={n} value={n}>Only {n}</MenuItem>
                    ))}
                  </TextField>
                )}
              </Stack>
              <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                {view.decides_crown
                  ? "PC results pick the crown. If Auto-apply is on, the winner is written to the firewall."
                  : "PC results are recorded but don't pick the crown."}
              </Typography>
              {view.extension_version && (
                <>
                  <Typography variant="body2" sx={{ mt: 1.5 }}>
                    To add a PC, install the extension on it and give it a name no other PC uses.
                  </Typography>
                  <ExtensionDownload />
                </>
              )}
            </CardContent>
          </Card>
        </>
      )}
      <Snackbar open={!!toast} autoHideDuration={6000} onClose={() => setToast(null)} message={toast ?? ""} />
      {queue.dialog}
      {asking && view && (
        <ForceTestDialog name={asking.device ?? "the unnamed PC"} seconds={asking.minutes === null ? view.forced_seconds : asking.minutes * 60}
          action={asking.minutes === null ? undefined : `Start the ${asking.minutes} minute test`}
          onCancel={() => setAsking(null)} onConfirm={() => void force(asking.device, asking.minutes)} />
      )}
    </Box>
  );
}
