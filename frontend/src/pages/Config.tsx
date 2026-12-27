import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Collapse from "@mui/material/Collapse";
import Divider from "@mui/material/Divider";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Tooltip from "@mui/material/Tooltip";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Typography from "@mui/material/Typography";
import SaveIcon from "@mui/icons-material/Save";
import RestartAltIcon from "@mui/icons-material/RestartAlt";
import TravelExploreIcon from "@mui/icons-material/TravelExplore";

import { Link as RouterLink } from "react-router-dom";
import Link from "@mui/material/Link";

import { api } from "../api/client";
import type {
  BenchmarkConfig,
  ConfigSnapshot,
  FqCodelPipe,
  MethodologyCollection,
  ProviderHealth,
  TestApplyResult,
} from "../api/types";
import Loading from "../components/Loading";
import FrozenNotice from "../components/FrozenNotice";
import FrozenToolsCard from "../components/FrozenToolsCard";
import PageHeader from "../components/PageHeader";
import JsonViewer from "../components/JsonViewer";
import StringListEditor from "../components/config/StringListEditor";
import HostPortListEditor from "../components/config/HostPortListEditor";
import DnsProviderListEditor from "../components/config/DnsProviderListEditor";
import { fmtDateTime } from "../utils/format";
import { overallShares, useMethodology } from "../utils/methodology";
import {
  vHostOrIp,
  vHostname,
  vHttpUrl,
  vIpOrLocal,
  vPort,
  vPositive,
} from "../utils/validate";

const WAIT_UNTIL = ["load", "domcontentloaded", "networkidle", "commit"];
const EXP_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
// The experiment sweeps one writable field. `flows` is deliberately absent: it is captured
// but never written (see `shaper_fields`), so the engine refuses it at start — offering it
// here would be a dropdown entry whose only outcome is a failed experiment.
const EXP_PARAMS = ["quantum", "limit", "target", "interval", "bandwidth"];

// The site list belongs to the methodology once one has been published with it: the sites
// decide which runs are comparable, so editing them here would silently pool two site sets.
function SiteListOwnedNotice({ version }: { version: string }) {
  return (
    <Alert severity="info" sx={{ mb: 2 }}>
      Sites are set by the current methodology (<b>{version}</b>). Change them on the{" "}
      <Link component={RouterLink} to="/methodology">
        Methodology page
      </Link>
      , which publishes a new version so old and new measurements are never pooled.
    </Alert>
  );
}

function NumberField(props: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  width?: number;
  fullWidth?: boolean;
  step?: number;
  min?: number;
  max?: number;
  error?: string | null;
  /** Persistent hint shown under the field (format / meaning). Hidden by an error. */
  helperText?: string;
  disabled?: boolean;
}) {
  const { label, value, onChange, width = 150, fullWidth, step = 1, min, max, error, helperText, disabled } = props;
  return (
    <TextField
      size="small"
      label={label}
      type="number"
      fullWidth={fullWidth}
      value={Number.isFinite(value) ? value : ""}
      onChange={(e) => onChange(parseFloat(e.target.value))}
      error={Boolean(error)}
      helperText={error ?? helperText ?? undefined}
      sx={fullWidth ? undefined : { width }}
      inputProps={{ step, min, max, inputMode: Number.isInteger(step) && (min ?? 0) >= 0 ? "numeric" : "decimal" }}
      disabled={disabled}
    />
  );
}

/** Count invalid fields so we can block Save when the config is malformed. */
function countErrors(d: BenchmarkConfig): number {
  let n = 0;
  const bad = (e: string | null) => {
    if (e) n += 1;
  };
  d.icmp.targets.forEach((tgt) => bad(vHostOrIp(tgt)));
  bad(vPositive(d.icmp.count));
  bad(vPositive(d.icmp.interval_s));
  bad(vPositive(d.icmp.timeout_s));
  d.dns.providers.forEach((p) => bad(vIpOrLocal(p.server)));
  d.dns.hostnames.forEach((h) => bad(vHostname(h)));
  bad(vPositive(d.dns.timeout_s));
  d.tcp.targets.forEach((tgt) => {
    bad(vHostOrIp(tgt.host));
    bad(vPort(tgt.port));
  });
  bad(vPositive(d.tcp.timeout_s));
  d.tls.targets.forEach((tgt) => {
    bad(vHostOrIp(tgt.host));
    bad(vPort(tgt.port));
  });
  bad(vPositive(d.tls.timeout_s));
  d.http.urls.forEach((u) => bad(vHttpUrl(u)));
  bad(vPositive(d.http.timeout_s));
  d.browser.urls.forEach((u) => bad(vHttpUrl(u)));
  bad(vPositive(d.browser.timeout_s));
  if (!(Number.isInteger(d.iterations) && d.iterations >= 1 && d.iterations <= 500)) n += 1;
  if (d.correlation && !(Number.isInteger(d.correlation.min_iterations) && d.correlation.min_iterations >= 1)) {
    n += 1;
  }
  if (d.monitoring && !(Number.isInteger(d.monitoring.interval_minutes) && d.monitoring.interval_minutes >= 1)) {
    n += 1;
  }
  return n;
}

/** Trim strings and drop empty rows before persisting. */
function buildPayload(d: BenchmarkConfig): BenchmarkConfig {
  const s = (v: string) => v.trim();
  return {
    ...d,
    icmp: { ...d.icmp, targets: d.icmp.targets.map(s).filter(Boolean) },
    dns: {
      ...d.dns,
      providers: d.dns.providers
        .map((p) => ({ name: p.name.trim(), server: p.server.trim() }))
        .filter((p) => p.server),
      hostnames: d.dns.hostnames.map(s).filter(Boolean),
    },
    tcp: { ...d.tcp, targets: d.tcp.targets.map((t) => ({ ...t, host: t.host.trim() })) },
    tls: { ...d.tls, targets: d.tls.targets.map((t) => ({ ...t, host: t.host.trim() })) },
    http: { ...d.http, urls: d.http.urls.map(s).filter(Boolean) },
    browser: {
      ...d.browser,
      urls: d.browser.urls.map(s).filter(Boolean),
      force_quic_origins: d.browser.force_quic_origins.map(s).filter(Boolean),
    },
  };
}

export default function Config() {
  const [draft, setDraft] = useState<BenchmarkConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [provider, setProvider] = useState<ProviderHealth | null>(null);
  const [pipes, setPipes] = useState<FqCodelPipe[] | null>(null);
  const [snapshots, setSnapshots] = useState<ConfigSnapshot[]>([]);
  const [discovering, setDiscovering] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<TestApplyResult | null>(null);
  // When the current methodology owns the site list, the URL editors here are read-only:
  // changing the sites is a methodology change (it decides which runs are comparable), so
  // it happens on the Methodology page and is published as a new version.
  const [siteOwner, setSiteOwner] = useState<{ version: string; collection: MethodologyCollection } | null>(null);
  const [showLegacyScoring, setShowLegacyScoring] = useState(false);
  // The Scoring card shows what the current methodology scores; the config weights and
  // thresholds below it only reach the old engine (registry methodologies ignore them).
  const methodology = useMethodology();
  const scoredMetrics = (methodology?.definition.metrics ?? []).filter((m) => m.weight > 0);
  const overallShare = Object.fromEntries(overallShares(methodology).map((o) => [o.key, o.share]));
  const axisLabel = (key: string | null) =>
    methodology?.definition.axes.find((a) => a.key === key)?.label ?? key ?? "—";
  const fmtBound = (v: number | null, unit: string) =>
    v == null ? "—" : `${Number.isInteger(v) ? v : v.toFixed(2)}${unit ? ` ${unit}` : ""}`;

  const loadProvider = useCallback(async () => {
    try {
      const [p, snaps] = await Promise.all([api.providerHealth(), api.snapshots()]);
      setProvider(p);
      setSnapshots(snaps);
    } catch {
      /* provider info is best-effort */
    }
  }, []);

  useEffect(() => {
    (async () => {
      try {
        setDraft(await api.config());
        await loadProvider();
        try {
          const cur = await api.methodologyCurrent();
          setSiteOwner(cur.collection ? { version: cur.version, collection: cur.collection } : null);
        } catch {
          /* best-effort: without it the editors simply stay editable */
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to load config");
      } finally {
        setLoading(false);
      }
    })();
  }, [loadProvider]);

  const handleSave = useCallback(async () => {
    if (!draft) return;
    if (countErrors(draft) > 0) {
      setError("Please fix the highlighted fields before saving.");
      return;
    }
    setError(null);
    setSaving(true);
    try {
      const updated = await api.updateConfig(buildPayload(draft) as unknown as Record<string, unknown>);
      setDraft(updated);
      setToast("Config saved");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save config");
    } finally {
      setSaving(false);
    }
  }, [draft]);

  const handleReset = useCallback(async () => {
    setSaving(true);
    try {
      setDraft(await api.resetConfig());
      setToast("Config reset to defaults");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to reset config");
    } finally {
      setSaving(false);
    }
  }, []);

  const handleAdoptRubric = useCallback(async () => {
    setSaving(true);
    try {
      setDraft(await api.adoptRubric());
      setToast("Adopted perception-calibrated rubric — Re-score history to apply to past runs");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to adopt rubric");
    } finally {
      setSaving(false);
    }
  }, []);

  const handleRescore = useCallback(async () => {
    setSaving(true);
    try {
      await api.rescoreHistory();
      setToast("Re-score started — track its progress in the jobs menu (top right) ↗");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the re-score");
    } finally {
      setSaving(false);
    }
  }, []);

  const handleRederive = useCallback(async () => {
    setSaving(true);
    try {
      await api.rederiveHistory();
      setToast("Re-derive started — track its progress in the jobs menu (top right) ↗");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the re-derive");
    } finally {
      setSaving(false);
    }
  }, []);

  const handleDiscover = useCallback(async () => {
    setDiscovering(true);
    setError(null);
    try {
      const res = await api.discover();
      setPipes(res.pipes);
      setToast(`Discovered ${res.pipes.length} pipe(s) via ${res.provider}`);
      await loadProvider();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Discovery failed");
    } finally {
      setDiscovering(false);
    }
  }, [loadProvider]);

  const handleTestApply = useCallback(async () => {
    setTesting(true);
    setError(null);
    setTestResult(null);
    try {
      const res = await api.testApply();
      setTestResult(res);
      setToast(
        res.ok
          ? `Write test passed — quantum ${res.original}→${res.test_value}→${res.original}`
          : "Write test did not fully pass — see details"
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Write test failed");
    } finally {
      setTesting(false);
    }
  }, []);

  if (loading || !draft) return <Loading label="Loading config…" />;

  const d = draft;
  const errorCount = countErrors(d);
  const iterErr =
    Number.isInteger(d.iterations) && d.iterations >= 1 && d.iterations <= 500
      ? null
      : "1–500";

  return (
    <Box>
      {/* Sticky, because the page is thirteen cards of form and Save used to be reachable
          only by scrolling back to the top. */}
      <Box sx={{ position: "sticky", top: { xs: 56, sm: 64 }, zIndex: 2, bgcolor: "background.default", mx: { xs: -2, md: -3 }, px: { xs: 2, md: 3 }, pt: 1 }}>
        <PageHeader
          title="Configuration"
          lead="Targets, schedules, weights and thresholds. Changes take effect when you press Save."
          compact
          actions={
            <>
              {errorCount > 0 && (
                <Chip size="small" color="error" label={`${errorCount} field(s) to fix`} />
              )}
              <Tooltip title="Discard unsaved changes and reload the stored configuration.">
                <Button color="warning" startIcon={<RestartAltIcon />} onClick={handleReset} disabled={saving}>
                  Reset
                </Button>
              </Tooltip>
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                onClick={handleSave}
                disabled={saving || errorCount > 0}
              >
                Save
              </Button>
            </>
          }
        />
      </Box>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}

      <FrozenToolsCard
        onChanged={(frozen_tools) => setDraft((p) => (p ? { ...p, frozen_tools } : p))}
      />

      {/* General */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            General
          </Typography>
          <NumberField
            label="Default iterations"
            value={d.iterations}
            onChange={(v) => setDraft((p) => (p ? { ...p, iterations: v } : p))}
            width={170}
            min={1}
            max={500}
            error={iterErr}
          />
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
            How many times each run repeats the suite and averages (also selectable per run on the Dashboard).
            Requests over 5 iterations are collected as a series of shorter runs so an interruption keeps its data.
          </Typography>
        </CardContent>
      </Card>

      {/* Confidence / maturity */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Confidence
          </Typography>
          <NumberField
            label="Iterations to maturity"
            value={d.correlation?.min_iterations ?? 15}
            onChange={(v) =>
              setDraft((p) =>
                p ? { ...p, correlation: { ...(p.correlation ?? {}), min_iterations: v } } : p
              )
            }
            width={200}
            min={1}
            error={
              d.correlation && !(Number.isInteger(d.correlation.min_iterations) && d.correlation.min_iterations >= 1)
                ? "Must be a whole number ≥ 1"
                : null
            }
          />
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
            Iterations a profile needs before it can be crowned. Higher = stricter, lower = faster
            but noisier.
          </Typography>
        </CardContent>
      </Card>

      {/* Monitoring */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Continuous Monitoring
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            The NAS's own page tests, for Trends. They don't pick your winner, so while your PCs do, these only run when no PC is free to test.
          </Typography>
          <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
            <FormControlLabel
              control={
                <Switch
                  checked={d.monitoring.enabled}
                  onChange={(e) =>
                    setDraft((p) =>
                      p ? { ...p, monitoring: { ...p.monitoring, enabled: e.target.checked } } : p
                    )
                  }
                />
              }
              label="Enable scheduled runs"
            />
            <NumberField
              label="Interval (minutes)"
              width={180}
              value={d.monitoring.interval_minutes}
              min={1}
              onChange={(v) =>
                setDraft((p) =>
                  p ? { ...p, monitoring: { ...p.monitoring, interval_minutes: v } } : p
                )
              }
              error={
                Number.isInteger(d.monitoring.interval_minutes) && d.monitoring.interval_minutes >= 1
                  ? null
                  : "Must be a whole number ≥ 1"
              }
            />
          </Stack>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
            When enabled, PathBrain runs the suite automatically on this interval — building the
            history that powers the rolling Overall on the Dashboard. Takes
            effect after saving (no restart needed).
          </Typography>
        </CardContent>
      </Card>

      {/* Experiment Engine */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Experiment Engine
          </Typography>
          <FrozenNotice kinds={["experiment"]} />
          <Alert severity="warning" sx={{ mb: 2 }}>
            When <b>armed</b> and not in dry-run, PathBrain will change your firewall's traffic shaper
            during the window. The pre-window config is always restored when the window closes; with
            nominate on, a winner is put forward for the overnight ring instead. Start in dry-run to validate.
          </Alert>
          <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center">
            <Tooltip title="Master on/off switch for the experiment engine. Off = it never runs and never touches the firewall. On = it runs during the window below. Leave dry-run on until you trust it.">
              <FormControlLabel
                control={
                  <Switch
                    checked={d.experiment.enabled}
                    onChange={(e) =>
                      setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, enabled: e.target.checked } } : p))
                    }
                  />
                }
                label="Armed"
              />
            </Tooltip>
            <Tooltip title="When on, the engine logs the changes it *would* make but does NOT write to the firewall — a safe rehearsal. Turn it off only when you're ready for real shaper changes during the window.">
              <FormControlLabel
                control={
                  <Switch
                    checked={d.experiment.dry_run}
                    onChange={(e) =>
                      setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, dry_run: e.target.checked } } : p))
                    }
                  />
                }
                label="Dry-run (no changes applied)"
              />
            </Tooltip>
            <Tooltip title="At the window's close the original pre-window setting is always restored. ON also nominates a winning candidate for the overnight ring, which crowns it only if it beats the crown head to head.">
              <FormControlLabel
                control={
                  <Switch
                    checked={d.experiment.auto_promote}
                    onChange={(e) =>
                      setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, auto_promote: e.target.checked } } : p))
                    }
                  />
                }
                label="Nominate winner for the ring"
              />
            </Tooltip>
          </Stack>
          <Stack direction="row" spacing={2} sx={{ mt: 2 }} flexWrap="wrap" useFlexGap>
            <TextField
              select
              size="small"
              label="Parameter"
              value={d.experiment.param}
              onChange={(e) =>
                setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, param: e.target.value } } : p))
              }
              helperText="The single fq_codel shaper field to sweep this run."
              sx={{ width: 200 }}
            >
              {EXP_PARAMS.map((pm) => (
                <MenuItem key={pm} value={pm}>
                  {pm}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              size="small"
              label="Candidate values (comma-separated)"
              value={d.experiment.candidates.join(", ")}
              onChange={(e) => {
                const vals = e.target.value
                  .split(",")
                  .map((s) => s.trim())
                  .filter(Boolean)
                  .map((s) => (s !== "" && Number.isFinite(Number(s)) ? Number(s) : s));
                setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, candidates: vals } } : p));
              }}
              helperText="Values to try for the parameter above, e.g. “1514, 2000, 3000”. Each is held for the dwell time, then benchmarked."
              sx={{ minWidth: 280, flex: 1 }}
            />
            <TextField
              size="small"
              label="Pipe UUID (optional)"
              value={d.experiment.pipe_uuid}
              onChange={(e) =>
                setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, pipe_uuid: e.target.value } } : p))
              }
              helperText="Which shaper pipe to target. Leave blank to use the first one discovered."
              sx={{ width: 240 }}
            />
          </Stack>
          <Stack direction="row" spacing={2} sx={{ mt: 2 }} flexWrap="wrap" useFlexGap>
            <NumberField
              label="Dwell (min)"
              value={d.experiment.dwell_minutes}
              min={0}
              width={170}
              helperText="Minutes to hold each value before measuring, so the change settles."
              onChange={(v) =>
                setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, dwell_minutes: v } } : p))
              }
            />
            <NumberField
              label="Min trials / value"
              value={d.experiment.min_trials_per_value}
              min={1}
              width={170}
              helperText="Benchmark runs per candidate before comparing — more = less noise."
              onChange={(v) =>
                setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, min_trials_per_value: v } } : p))
              }
            />
            <NumberField
              label="Improve % to promote"
              value={d.experiment.improve_pct}
              min={0}
              step={0.5}
              width={190}
              helperText="A candidate must beat the baseline Overall by at least this % to be nominated for the ring."
              onChange={(v) =>
                setDraft((p) => (p ? { ...p, experiment: { ...p.experiment, improve_pct: v } } : p))
              }
            />
          </Stack>
          <Typography variant="subtitle2" sx={{ mt: 2 }}>
            Experimentation window (local time)
          </Typography>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
            The engine only sweeps during these days and hours — pick a low-traffic window (e.g. the
            middle of the night) so experiments don't disrupt real use.
          </Typography>
          <Tooltip title="Days of the week the window is active. Highlighted = on. Select one or more.">
            <ToggleButtonGroup
              size="small"
              sx={{ mt: 0.5, flexWrap: "wrap" }}
              value={d.experiment.window.days}
              onChange={(_e, days: number[]) =>
                setDraft((p) =>
                  p ? { ...p, experiment: { ...p.experiment, window: { ...p.experiment.window, days } } } : p
                )
              }
            >
              {EXP_DAYS.map((lbl, idx) => (
                <ToggleButton key={idx} value={idx}>
                  {lbl}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>
          </Tooltip>
          <Stack direction="row" spacing={2} sx={{ mt: 1 }}>
            <NumberField
              label="Start hour"
              value={d.experiment.window.start_hour}
              min={0}
              max={24}
              width={170}
              helperText="0–23, inclusive. 24-hour clock (e.g. 2 = 2 AM)."
              onChange={(v) =>
                setDraft((p) =>
                  p ? { ...p, experiment: { ...p.experiment, window: { ...p.experiment.window, start_hour: v } } } : p
                )
              }
            />
            <NumberField
              label="End hour"
              value={d.experiment.window.end_hour}
              min={0}
              max={24}
              width={170}
              helperText="0–24, exclusive. e.g. 5 = stop at 5 AM."
              onChange={(v) =>
                setDraft((p) =>
                  p ? { ...p, experiment: { ...p.experiment, window: { ...p.experiment.window, end_hour: v } } } : p
                )
              }
            />
          </Stack>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
            Hours use the container's local time — set the <code>TZ</code> env var to your timezone.
            Start &gt; end means an <b>overnight</b> window (e.g. 22 → 5 runs 10 PM to 5 AM). Manage
            running experiments on the Experiments page.
          </Typography>
        </CardContent>
      </Card>

      <Alert severity="info" sx={{ mb: 2 }}>
        Runs skip the ICMP, DNS, TCP, TLS and HTTP probes below by default, because the
        current methodology scores only what the browser measures (
        <code>measurement.methodology_only</code> in the raw config). These targets apply when
        that is turned off and the full suite runs.
      </Alert>

      {/* ICMP */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            ICMP
          </Typography>
          <StringListEditor
            label="Targets"
            helperText="Hosts or IPs to ping for latency, jitter and packet loss."
            items={d.icmp.targets}
            onChange={(targets) => setDraft((p) => (p ? { ...p, icmp: { ...p.icmp, targets } } : p))}
            validate={vHostOrIp}
            placeholder="1.1.1.1"
            addLabel="Add target"
          />
          <Stack direction="row" spacing={2} sx={{ mt: 2 }} flexWrap="wrap" useFlexGap>
            <NumberField
              label="Count"
              value={d.icmp.count}
              onChange={(v) => setDraft((p) => (p ? { ...p, icmp: { ...p.icmp, count: v } } : p))}
              error={vPositive(d.icmp.count)}
            />
            <NumberField
              label="Interval (s)"
              value={d.icmp.interval_s}
              step={0.05}
              onChange={(v) => setDraft((p) => (p ? { ...p, icmp: { ...p.icmp, interval_s: v } } : p))}
              error={vPositive(d.icmp.interval_s)}
            />
            <NumberField
              label="Timeout (s)"
              value={d.icmp.timeout_s}
              step={0.5}
              onChange={(v) => setDraft((p) => (p ? { ...p, icmp: { ...p.icmp, timeout_s: v } } : p))}
              error={vPositive(d.icmp.timeout_s)}
            />
          </Stack>
        </CardContent>
      </Card>

      {/* DNS */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            DNS
          </Typography>
          <DnsProviderListEditor
            items={d.dns.providers}
            onChange={(providers) => setDraft((p) => (p ? { ...p, dns: { ...p.dns, providers } } : p))}
          />
          <Box sx={{ mt: 2 }}>
            <StringListEditor
              label="Hostnames"
              helperText="Names resolved against every resolver above."
              items={d.dns.hostnames}
              onChange={(hostnames) => setDraft((p) => (p ? { ...p, dns: { ...p.dns, hostnames } } : p))}
              validate={vHostname}
              placeholder="example.com"
              addLabel="Add hostname"
            />
          </Box>
          <Stack direction="row" spacing={2} sx={{ mt: 2 }}>
            <NumberField
              label="Timeout (s)"
              value={d.dns.timeout_s}
              step={0.5}
              onChange={(v) => setDraft((p) => (p ? { ...p, dns: { ...p.dns, timeout_s: v } } : p))}
              error={vPositive(d.dns.timeout_s)}
            />
          </Stack>
        </CardContent>
      </Card>

      {/* TCP */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            TCP
          </Typography>
          <HostPortListEditor
            label="Targets"
            helperText="Connection-establishment time is measured to each host:port."
            items={d.tcp.targets}
            onChange={(targets) => setDraft((p) => (p ? { ...p, tcp: { ...p.tcp, targets } } : p))}
          />
          <Stack direction="row" spacing={2} sx={{ mt: 2 }}>
            <NumberField
              label="Timeout (s)"
              value={d.tcp.timeout_s}
              step={0.5}
              onChange={(v) => setDraft((p) => (p ? { ...p, tcp: { ...p.tcp, timeout_s: v } } : p))}
              error={vPositive(d.tcp.timeout_s)}
            />
          </Stack>
        </CardContent>
      </Card>

      {/* TLS */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            TLS
          </Typography>
          <HostPortListEditor
            label="Targets"
            helperText="TLS handshake duration is measured to each host:port."
            items={d.tls.targets}
            onChange={(targets) => setDraft((p) => (p ? { ...p, tls: { ...p.tls, targets } } : p))}
          />
          <Stack direction="row" spacing={2} sx={{ mt: 2 }}>
            <NumberField
              label="Timeout (s)"
              value={d.tls.timeout_s}
              step={0.5}
              onChange={(v) => setDraft((p) => (p ? { ...p, tls: { ...p.tls, timeout_s: v } } : p))}
              error={vPositive(d.tls.timeout_s)}
            />
          </Stack>
        </CardContent>
      </Card>

      {/* HTTP */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            HTTP
          </Typography>
          {siteOwner && <SiteListOwnedNotice version={siteOwner.version} />}
          <StringListEditor
            label="URLs"
            helperText="TTFB, download duration and transfer speed are measured per URL."
            items={d.http.urls}
            onChange={(urls) => setDraft((p) => (p ? { ...p, http: { ...p.http, urls } } : p))}
            validate={vHttpUrl}
            placeholder="https://example.com/"
            addLabel="Add URL"
            disabled={Boolean(siteOwner)}
          />
          <Stack direction="row" spacing={2} sx={{ mt: 2 }}>
            <NumberField
              label="Timeout (s)"
              value={d.http.timeout_s}
              step={0.5}
              onChange={(v) => setDraft((p) => (p ? { ...p, http: { ...p.http, timeout_s: v } } : p))}
              error={vPositive(d.http.timeout_s)}
            />
          </Stack>
        </CardContent>
      </Card>

      {/* Browser */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Browser (headless Chromium)
          </Typography>
          {siteOwner && <SiteListOwnedNotice version={siteOwner.version} />}
          <StringListEditor
            label="URLs"
            helperText="Real page-load timing and total render are measured per URL."
            items={d.browser.urls}
            onChange={(urls) => setDraft((p) => (p ? { ...p, browser: { ...p.browser, urls } } : p))}
            validate={vHttpUrl}
            placeholder="https://example.com/"
            addLabel="Add URL"
            disabled={Boolean(siteOwner)}
          />
          <Stack direction="row" spacing={2} sx={{ mt: 2 }} flexWrap="wrap" useFlexGap alignItems="center">
            <NumberField
              label="Timeout (s)"
              value={d.browser.timeout_s}
              step={1}
              onChange={(v) => setDraft((p) => (p ? { ...p, browser: { ...p.browser, timeout_s: v } } : p))}
              error={vPositive(d.browser.timeout_s)}
            />
            <TextField
              select
              size="small"
              label="Wait until"
              value={d.browser.wait_until}
              onChange={(e) =>
                setDraft((p) => (p ? { ...p, browser: { ...p.browser, wait_until: e.target.value } } : p))
              }
              sx={{ width: 190 }}
            >
              {WAIT_UNTIL.map((w) => (
                <MenuItem key={w} value={w}>
                  {w}
                </MenuItem>
              ))}
            </TextField>
            <FormControlLabel
              control={
                <Switch
                  checked={d.browser.headless}
                  onChange={(e) =>
                    setDraft((p) => (p ? { ...p, browser: { ...p.browser, headless: e.target.checked } } : p))
                  }
                />
              }
              label="Headless"
            />
            <FormControlLabel
              control={
                <Switch
                  checked={d.browser.screenshot}
                  onChange={(e) =>
                    setDraft((p) => (p ? { ...p, browser: { ...p.browser, screenshot: e.target.checked } } : p))
                  }
                />
              }
              label="Screenshot"
            />
            <FormControlLabel
              control={
                <Switch
                  checked={d.browser.har}
                  onChange={(e) =>
                    setDraft((p) => (p ? { ...p, browser: { ...p.browser, har: e.target.checked } } : p))
                  }
                />
              }
              label="HAR"
            />
            <FormControlLabel
              control={
                <Switch
                  checked={d.browser.http3}
                  onChange={(e) =>
                    setDraft((p) => (p ? { ...p, browser: { ...p.browser, http3: e.target.checked } } : p))
                  }
                  disabled={Boolean(siteOwner)}
                />
              }
              label="Force HTTP/3 (QUIC)"
            />
          </Stack>
          <Typography variant="subtitle2" sx={{ mt: 3, mb: 0.5 }}>
            Loaded as
          </Typography>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
            The client every page is loaded as. Sites serve a headless shell, a tiny viewport or an
            automated client a different page than they serve a person, so this is part of what the
            scores measure
            {siteOwner ? " — owned by the methodology, like the URL list; change it there." : "."}
          </Typography>
          <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center">
            <TextField
              select
              size="small"
              label="Headless mode"
              value={d.browser.headless_mode ?? "new"}
              onChange={(e) =>
                setDraft((p) => (p ? { ...p, browser: { ...p.browser, headless_mode: e.target.value } } : p))
              }
              sx={{ width: 250 }}
              disabled={Boolean(siteOwner)}
            >
              <MenuItem value="new">New headless (the real browser)</MenuItem>
              <MenuItem value="legacy">Legacy headless shell</MenuItem>
            </TextField>
            <TextField
              size="small"
              label="User agent"
              value={d.browser.user_agent ?? "auto"}
              onChange={(e) =>
                setDraft((p) => (p ? { ...p, browser: { ...p.browser, user_agent: e.target.value } } : p))
              }
              helperText="auto = current desktop Chrome matching the bundled Chromium; empty = Playwright's default"
              sx={{ minWidth: 320, flexGrow: 1 }}
              disabled={Boolean(siteOwner)}
            />
          </Stack>
          <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center" sx={{ mt: 2 }}>
            <NumberField
              label="Viewport width"
              value={d.browser.viewport?.width ?? 0}
              min={0}
              disabled={Boolean(siteOwner)}
              onChange={(v) =>
                setDraft((p) =>
                  p ? { ...p, browser: { ...p.browser, viewport: { width: v || 0, height: p.browser.viewport?.height ?? 0 } } } : p,
                )
              }
            />
            <NumberField
              label="Viewport height"
              value={d.browser.viewport?.height ?? 0}
              min={0}
              disabled={Boolean(siteOwner)}
              onChange={(v) =>
                setDraft((p) =>
                  p ? { ...p, browser: { ...p.browser, viewport: { width: p.browser.viewport?.width ?? 0, height: v || 0 } } } : p,
                )
              }
            />
            <TextField
              size="small"
              label="Locale"
              value={d.browser.locale ?? ""}
              onChange={(e) => setDraft((p) => (p ? { ...p, browser: { ...p.browser, locale: e.target.value } } : p))}
              sx={{ width: 120 }}
              disabled={Boolean(siteOwner)}
            />
            <TextField
              size="small"
              label="Timezone (IANA)"
              value={d.browser.timezone_id ?? ""}
              onChange={(e) =>
                setDraft((p) => (p ? { ...p, browser: { ...p.browser, timezone_id: e.target.value } } : p))
              }
              placeholder="container's"
              sx={{ width: 200 }}
              disabled={Boolean(siteOwner)}
            />
            <FormControlLabel
              control={
                <Switch
                  checked={d.browser.hide_automation ?? true}
                  onChange={(e) =>
                    setDraft((p) => (p ? { ...p, browser: { ...p.browser, hide_automation: e.target.checked } } : p))
                  }
                  disabled={Boolean(siteOwner)}
                />
              }
              label="Clear navigator.webdriver"
            />
          </Stack>
          {d.browser.http3 && (
            <Box sx={{ mt: 2 }}>
              <StringListEditor
                label="Force-QUIC origins"
                helperText="host:port origins forced onto HTTP/3 (Alt-Svc discovery is skipped). Leave empty to derive from the URLs above."
                items={d.browser.force_quic_origins}
                onChange={(force_quic_origins) =>
                  setDraft((p) => (p ? { ...p, browser: { ...p.browser, force_quic_origins } } : p))
                }
                placeholder="example.com:443"
                addLabel="Add origin"
              />
            </Box>
          )}
        </CardContent>
      </Card>

      {/* Scoring */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Stack
            direction={{ xs: "column", sm: "row" }}
            justifyContent="space-between"
            alignItems={{ xs: "flex-start", sm: "center" }}
            spacing={1}
            sx={{ mb: 1 }}
          >
            <Typography variant="h6">Scoring</Typography>
            <Chip size="small" variant="outlined" label={methodology?.version ?? "loading…"} />
          </Stack>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
            What the current methodology scores. These are fixed when a methodology is
            published; to change a weight or threshold, publish a new one from the{" "}
            <Link component={RouterLink} to="/methodology">
              Methodology
            </Link>{" "}
            page.
          </Typography>
          <TableContainer sx={{ mb: 2 }}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>Metric</TableCell>
                  <TableCell>Axis</TableCell>
                  <TableCell align="right">Weight in axis</TableCell>
                  <TableCell align="right">Share of Overall</TableCell>
                  <TableCell align="right">Best</TableCell>
                  <TableCell align="right">Worst</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {scoredMetrics.map((m) => (
                  <TableRow key={m.key}>
                    <TableCell title={m.description}>
                      {m.label}
                      {m.required && (
                        <Typography component="span" variant="caption" color="text.secondary" sx={{ ml: 1 }}>
                          required
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>{axisLabel(m.axis)}</TableCell>
                    <TableCell align="right">{m.weight}</TableCell>
                    <TableCell align="right">
                      {overallShare[m.key] != null ? `${Math.round(overallShare[m.key] * 100)}%` : "—"}
                    </TableCell>
                    <TableCell align="right">{fmtBound(m.best, m.unit)}</TableCell>
                    <TableCell align="right">{fmtBound(m.worst, m.unit)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>

          <Button size="small" onClick={() => setShowLegacyScoring((v) => !v)}>
            {showLegacyScoring ? "Hide old scoring engine settings" : "Show old scoring engine settings"}
          </Button>
          <Collapse in={showLegacyScoring}>
          <Alert severity="info" sx={{ my: 1 }}>
            These tune the original scoring engine, which only scores runs from before
            methodologies. They don't change the Overall or any axis under{" "}
            {methodology?.version ?? "the current methodology"}.
          </Alert>
          <Stack
            direction={{ xs: "column", sm: "row" }}
            justifyContent="flex-end"
            alignItems={{ xs: "flex-start", sm: "center" }}
            spacing={1}
            sx={{ mb: 1 }}
          >
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
              <Chip size="small" variant="outlined" label={`rubric: ${String(d.rubric_version ?? "—")}`} />
              <Button size="small" onClick={handleAdoptRubric} disabled={saving}>
                Adopt perceptual defaults
              </Button>
              <Button size="small" onClick={handleRescore} disabled={saving}>
                Re-score history
              </Button>
              <Button size="small" onClick={handleRederive} disabled={saving}>
                Re-derive history
              </Button>
            </Stack>
          </Stack>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
            After editing, <b>Save</b>, then <b>Re-score history</b> so past runs stay comparable.{" "}
            <b>Re-derive history</b> also recomputes every metric from raw.
          </Typography>
          <Typography variant="subtitle2" sx={{ mt: 1 }}>
            Weights
          </Typography>
          <Box
            sx={{
              display: "grid",
              gap: 2,
              mt: 1,
              gridTemplateColumns: { xs: "1fr 1fr", sm: "repeat(3, 1fr)", md: "repeat(4, 1fr)" },
            }}
          >
            {Object.keys(d.weights)
              .sort()
              .map((k) => (
                <NumberField
                  key={k}
                  label={k}
                  fullWidth
                  step={0.1}
                  value={d.weights[k]}
                  onChange={(v) =>
                    setDraft((p) => (p ? { ...p, weights: { ...p.weights, [k]: v } } : p))
                  }
                />
              ))}
          </Box>

          <Typography variant="subtitle2" sx={{ mt: 3 }}>
            Normalization thresholds
          </Typography>
          <Typography variant="caption" color="text.secondary">
            Lower-is-better: a metric at "best" scores 100, at "worst" scores 0.
          </Typography>
          <TableContainer sx={{ mt: 1 }}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>Metric</TableCell>
                  <TableCell align="right">Best</TableCell>
                  <TableCell align="right">Worst</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {Object.keys(d.thresholds)
                  .sort()
                  .map((m) => (
                    <TableRow key={m}>
                      <TableCell>{m}</TableCell>
                      <TableCell align="right">
                        <NumberField
                          label=""
                          width={120}
                          step={0.1}
                          value={d.thresholds[m].best}
                          onChange={(v) =>
                            setDraft((p) =>
                              p
                                ? {
                                    ...p,
                                    thresholds: {
                                      ...p.thresholds,
                                      [m]: { ...p.thresholds[m], best: v },
                                    },
                                  }
                                : p
                            )
                          }
                        />
                      </TableCell>
                      <TableCell align="right">
                        <NumberField
                          label=""
                          width={120}
                          step={0.1}
                          value={d.thresholds[m].worst}
                          onChange={(v) =>
                            setDraft((p) =>
                              p
                                ? {
                                    ...p,
                                    thresholds: {
                                      ...p.thresholds,
                                      [m]: { ...p.thresholds[m], worst: v },
                                    },
                                  }
                                : p
                            )
                          }
                        />
                      </TableCell>
                    </TableRow>
                  ))}
              </TableBody>
            </Table>
          </TableContainer>
          </Collapse>
        </CardContent>
      </Card>

      {/* Effective config (read-only) */}
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Effective config
          </Typography>
          <JsonViewer data={d as unknown as Record<string, unknown>} label="view raw JSON" />
        </CardContent>
      </Card>

      {/* Firewall discovery */}
      <Card>
        <CardContent>
          <Stack
            direction={{ xs: "column", sm: "row" }}
            justifyContent="space-between"
            alignItems={{ xs: "flex-start", sm: "center" }}
            spacing={2}
            sx={{ mb: 2 }}
          >
            <Box>
              <Typography variant="h6">Firewall Discovery</Typography>
              {provider && (
                <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 0.5 }}>
                  <Chip size="small" label={provider.provider} variant="outlined" />
                  <Chip
                    size="small"
                    color={provider.ok ? "success" : "error"}
                    label={provider.ok ? "healthy" : "unavailable"}
                  />
                </Stack>
              )}
              {provider && !provider.ok && provider.error != null && (
                <Typography
                  variant="caption"
                  color="error"
                  sx={{ display: "block", mt: 0.5, maxWidth: 560, wordBreak: "break-word" }}
                >
                  {String(provider.error)}
                </Typography>
              )}
            </Box>
            <Stack direction="row" spacing={1} alignItems="center">
              <Tooltip title="Verify PathBrain can WRITE to the firewall: it nudges the first pipe's quantum by +1, confirms the change, then sets it straight back. Safe and reversible — proves the apply path before you arm an experiment.">
                <span>
                  <Button
                    variant="outlined"
                    startIcon={<RestartAltIcon />}
                    onClick={handleTestApply}
                    disabled={testing || discovering}
                  >
                    {testing ? "Testing write…" : "Test config write"}
                  </Button>
                </span>
              </Tooltip>
              <Button
                variant="outlined"
                startIcon={<TravelExploreIcon />}
                onClick={handleDiscover}
                disabled={discovering || testing}
              >
                {discovering ? "Discovering…" : "Discover"}
              </Button>
            </Stack>
          </Stack>

          {testResult && (
            <Alert
              severity={testResult.ok ? "success" : "warning"}
              sx={{ mb: 2 }}
              onClose={() => setTestResult(null)}
            >
              <Typography variant="body2" sx={{ fontWeight: 600 }}>
                {testResult.ok
                  ? `Write path works — ${testResult.provider} round-tripped ${testResult.param} ` +
                    `${testResult.original} → ${testResult.test_value} → ${testResult.original}` +
                    (testResult.pipe_label ? ` on ${testResult.pipe_label}` : "")
                  : "Write test did not fully pass"}
              </Typography>
              {testResult.error && (
                <Typography variant="caption" color="error" sx={{ display: "block", mt: 0.5 }}>
                  {testResult.error}
                </Typography>
              )}
              <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 3 }}>
                {testResult.steps.map((s, i) => (
                  <Box component="li" key={i} sx={{ fontSize: 13 }}>
                    {s.ok ? "✓" : "✗"} {s.step}: {s.detail}
                  </Box>
                ))}
              </Box>
              {!testResult.restored && (
                <Typography variant="caption" color="error" sx={{ display: "block", mt: 0.5, fontWeight: 600 }}>
                  ⚠ The original value may not have been restored — verify the firewall manually.
                </Typography>
              )}
            </Alert>
          )}


          {pipes && (
            <Box sx={{ mb: 3 }}>
              <Typography variant="subtitle2" gutterBottom>
                FQ-CoDel Pipes ({pipes.length})
              </Typography>
              {pipes.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  No pipes returned.
                </Typography>
              ) : (
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Download</TableCell>
                        <TableCell>Upload</TableCell>
                        <TableCell>Target</TableCell>
                        <TableCell>Interval</TableCell>
                        <TableCell>Scheduler</TableCell>
                        <TableCell align="right">Flows</TableCell>
                        <TableCell align="right">Queues</TableCell>
                        <TableCell>ECN</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {pipes.map((p, i) => (
                        <TableRow key={i}>
                          <TableCell>{p.download_bandwidth ?? "—"}</TableCell>
                          <TableCell>{p.upload_bandwidth ?? "—"}</TableCell>
                          <TableCell>{p.target ?? "—"}</TableCell>
                          <TableCell>{p.interval ?? "—"}</TableCell>
                          <TableCell>{p.scheduler ?? "—"}</TableCell>
                          <TableCell align="right">{p.flows ?? "—"}</TableCell>
                          <TableCell align="right">{p.queues ?? "—"}</TableCell>
                          <TableCell>{p.ecn == null ? "—" : p.ecn ? "on" : "off"}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              )}
            </Box>
          )}

          <Divider sx={{ my: 2 }} />

          <Typography variant="subtitle2" gutterBottom>
            Recent Snapshots ({snapshots.length})
          </Typography>
          {snapshots.length === 0 ? (
            <Typography variant="body2" color="text.secondary">
              No snapshots yet. Run a discovery to capture one.
            </Typography>
          ) : (
            <Stack spacing={1}>
              {snapshots.slice(0, 10).map((s) => (
                <Box
                  key={s.id}
                  sx={{ p: 2, borderRadius: 1.5, border: "1px solid rgba(255,255,255,0.06)" }}
                >
                  <Stack direction="row" justifyContent="space-between" alignItems="center">
                    <Stack direction="row" spacing={1} alignItems="center">
                      <Chip size="small" label={`#${s.id}`} variant="outlined" />
                      <Typography variant="body2">{s.provider}</Typography>
                      {s.label && (
                        <Typography variant="caption" color="text.secondary">
                          {s.label}
                        </Typography>
                      )}
                    </Stack>
                    <Typography variant="caption" color="text.secondary">
                      {fmtDateTime(s.created_at)}
                    </Typography>
                  </Stack>
                  <Box sx={{ mt: 1 }}>
                    <JsonViewer data={s.data} label="snapshot data" />
                  </Box>
                </Box>
              ))}
            </Stack>
          )}
        </CardContent>
      </Card>

      <Snackbar
        open={toast != null}
        autoHideDuration={3000}
        onClose={() => setToast(null)}
        message={toast ?? ""}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      />
    </Box>
  );
}
