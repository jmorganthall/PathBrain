import { useCallback, useEffect, useMemo, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import LinearProgress from "@mui/material/LinearProgress";
import MenuItem from "@mui/material/MenuItem";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { BlindComparison, BlindRating, BlindSession, SettingsProfile } from "../api/types";
import PageHeader from "../components/PageHeader";
import { useQueuedAction } from "../hooks/useQueuedAction";
import { useMetricMeta } from "../utils/metrics";

const PAIR_CHOICES = [2, 4, 6, 8, 10];
const FAMILY = { visual: "On screen", delivery: "Delivery", speed: "Speed", stability: "Stability" };
const RATINGS: { value: BlindRating; label: string }[] = [
  { value: "better", label: "Better" },
  { value: "same", label: "The same" },
  { value: "worse", label: "Worse" },
];

const pct = (v: number | null) => (v == null ? "" : `${Math.round(v * 100)}%`);
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The two profiles furthest apart on the crown's timings, each as a share of its range. */
function furthestApart(profiles: SettingsProfile[], timings: string[]): [string, string] | null {
  const usable = profiles.filter((p) => timings.length > 0 && timings.every((m) => p.metrics[m] != null));
  const span = timings.map((m) => {
    const values = usable.map((p) => p.metrics[m]);
    return Math.max(...values) - Math.min(...values) || 1;
  });
  let best: [string, string] | null = null;
  let most = 0;
  usable.forEach((a, i) =>
    usable.slice(i + 1).forEach((b) => {
      const gap = Math.hypot(...timings.map((m, k) => (a.metrics[m] - b.metrics[m]) / span[k]));
      if (gap > most) {
        most = gap;
        best = [a.fingerprint, b.fingerprint];
      }
    }),
  );
  return best;
}

export default function BlindTest() {
  const [session, setSession] = useState<BlindSession | null>(null);
  const [comparison, setComparison] = useState<BlindComparison | null>(null);
  const [profiles, setProfiles] = useState<SettingsProfile[]>([]);
  const [crown, setCrown] = useState<string[]>([]);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [pairs, setPairs] = useState(6);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [snack, setSnack] = useState<string | null>(null);
  const meta = useMetricMeta();
  const queue = useQueuedAction(setSnack);

  const load = useCallback(async () => {
    try {
      setSession(await api.blindSession());
    } catch (e) {
      setError(message(e));
    }
  }, []);
  const running = session?.status === "pending" || session?.status === "running";

  useEffect(() => {
    void load();
    api
      .settingsProfiles()
      .then((r) => {
        setProfiles(r.profiles.filter((p) => !p.is_sqm_off && p.settings));
        setCrown(r.overall_metrics ?? []);
      })
      .catch((e) => setError(message(e)));
  }, [load]);

  // Poll faster while a session runs: the switch happens without a press.
  useEffect(() => {
    const t = window.setInterval(load, running ? 1500 : 10000);
    return () => window.clearInterval(t);
  }, [load, running]);

  // Recordings keep arriving for a few minutes after a rating, so re-read when one ends too.
  useEffect(() => {
    api.blindComparison().then(setComparison).catch((e) => setError(message(e)));
  }, [session?.rated, running]);

  const timings = useMemo(() => crown.filter((m) => meta(m).unit === "ms"), [crown, meta]);
  const names = useMemo(() => new Map(profiles.map((p) => [p.fingerprint, p.name ?? p.label])), [profiles]);
  const nameOf = (fp: string) => names.get(fp) ?? fp;

  const press = async (send: () => Promise<BlindSession>) => {
    setSending(true);
    setError(null);
    try {
      setSession(await send());
      setNote("");
    } catch (e) {
      setError(message(e));
      await load();
    } finally {
      setSending(false);
    }
  };

  const start = async () => {
    await queue.submit({
      label: "Blind test",
      run: () => api.blindStart({ fingerprint_a: a, fingerprint_b: b, pairs }),
    });
    await load();
  };

  const suggest = () => {
    const pick = furthestApart(profiles.filter((p) => p.confident), timings) ?? furthestApart(profiles, timings);
    if (!pick) {
      setSnack("No two profiles have the timings to compare yet.");
      return;
    }
    setA(pick[0]);
    setB(pick[1]);
  };

  const describe = (p: SettingsProfile) =>
    timings
      .filter((m) => p.metrics[m] != null)
      .map((m) => `${meta(m).label} ${Math.round(p.metrics[m])} ms`)
      .join(", ");

  const siteLinks = (
    <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1} sx={{ my: 2 }}>
      {session?.sites.map((site) => (
        <Button key={site} variant="outlined" href={`https://${site}/`} target="_blank" rel="noopener noreferrer">
          {site}
        </Button>
      ))}
    </Stack>
  );

  return (
    <Box>
      <PageHeader
        title="Blind test"
        lead="Browse the same pages on two profiles without knowing which is which, and say which felt better."
        more="Your ratings are the yardstick for smoothness: the table below shows how often each measure picked the side you preferred. The crown doesn't use any of this yet."
      />
      {error && (
        <Alert severity="error" onClose={() => setError(null)} sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      <Snackbar open={!!snack} autoHideDuration={6000} onClose={() => setSnack(null)} message={snack} />
      {queue.dialog}

      {session && running && (
        <Card sx={{ mb: 3 }}>
          <CardContent>
            {session.phase !== "ready" && (
              <Typography variant="body2" color="text.secondary" gutterBottom>
                Pair {session.pair_no} of {session.pairs}
              </Typography>
            )}
            {session.phase === "ready" && (
              <>
                <Typography variant="h6">Warm up first</Typography>
                <Typography>
                  Open each page once and close it, so neither side gets a head start from your browser&apos;s cache.
                  Then press Start. Your firewall settings change from that point and are put back at the end.
                </Typography>
                {siteLinks}
                <Button variant="contained" size="large" disabled={sending}
                  onClick={() => press(() => api.blindNext(session.step))}>
                  Start
                </Button>
              </>
            )}
            {session.phase === "browsing" && (
              <>
                <Typography variant="h6">{session.slot === 1 ? "First side" : "Second side"}</Typography>
                <Typography>
                  Open each page, watch it load without scrolling, then close it. Use the same order both times.
                </Typography>
                {siteLinks}
                <Button variant="contained" size="large" disabled={sending}
                  onClick={() => press(() => api.blindNext(session.step))}>
                  {session.slot === 1 ? "Switch sides" : "Done, rate it"}
                </Button>
              </>
            )}
            {session.phase === "rating" && (
              <>
                <Typography variant="h6">How did the second side feel next to the first?</Typography>
                <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5} sx={{ my: 2 }}>
                  {RATINGS.map((r) => (
                    <Button key={r.value} variant="outlined" size="large" disabled={sending} sx={{ flex: 1, py: 2 }}
                      onClick={() => press(() => api.blindRate(session.step, r.value, note))}>
                      {r.label}
                    </Button>
                  ))}
                </Stack>
                <TextField fullWidth size="small" label="Note (optional)" value={note}
                  inputProps={{ maxLength: 500 }} onChange={(e) => setNote(e.target.value)} />
              </>
            )}
            {(session.phase === "switching" || session.phase === "restoring") && (
              <>
                <Typography variant="h6">
                  {session.phase === "switching" ? "Switching sides" : "Putting your settings back"}
                </Typography>
                <LinearProgress sx={{ my: 2 }} />
                {session.phase === "switching" && <Typography>Leave the pages closed until this finishes.</Typography>}
              </>
            )}
            {session.phase !== "restoring" && (
              <Box sx={{ mt: 2 }}>
                <Button color="inherit" onClick={() => void api.blindStop().then(load).catch((e) => setError(message(e)))}>
                  Stop and restore my settings
                </Button>
                <Typography variant="caption" color="text.secondary" display="block">
                  Stops by itself after {session.idle_minutes} minutes without a press.
                </Typography>
              </Box>
            )}
          </CardContent>
        </Card>
      )}

      {session && !running && (
        <Card sx={{ mb: 3 }}>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              Start a blind test
            </Typography>
            <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
              {[
                { label: "One profile", value: a, set: setA },
                { label: "Another profile", value: b, set: setB },
              ].map((f) => (
                <TextField key={f.label} select fullWidth size="small" label={f.label} value={f.value}
                  onChange={(e) => f.set(e.target.value)}
                  SelectProps={{ renderValue: (v) => nameOf(v as string) }}>
                  {profiles.map((p) => (
                    <MenuItem key={p.fingerprint} value={p.fingerprint}>
                      <Box>
                        {p.name ?? p.label}
                        <Typography variant="caption" color="text.secondary" display="block">
                          {describe(p)}
                        </Typography>
                      </Box>
                    </MenuItem>
                  ))}
                </TextField>
              ))}
              <TextField select size="small" label="Pairs" value={pairs} sx={{ minWidth: 100 }}
                onChange={(e) => setPairs(Number(e.target.value))}>
                {PAIR_CHOICES.map((n) => (
                  <MenuItem key={n} value={n}>
                    {n}
                  </MenuItem>
                ))}
              </TextField>
            </Stack>
            <Stack direction="row" spacing={1} sx={{ mt: 2 }}>
              <Button variant="contained" disabled={!a || !b || a === b || queue.busy} onClick={() => void start()}>
                Start
              </Button>
              <Button onClick={suggest} disabled={!profiles.length}>
                Pick the two furthest apart
              </Button>
            </Stack>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
              Use the browser that has the PathBrain extension, with uploading set up. Without its recordings a rating
              is kept but can&apos;t be compared with the measures.
            </Typography>
          </CardContent>
        </Card>
      )}

      {session && !running && session.id != null && (session.error || session.pairs_rated.length > 0) && (
        <Card sx={{ mb: 3 }}>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              Last test, unblinded
            </Typography>
            {session.error && (
              <Alert severity={session.status === "failed" ? "error" : "info"} sx={{ mb: 2 }}>
                {session.error}
              </Alert>
            )}
            {session.pairs_rated.map((p) => (
              <Typography key={p.pair_no} variant="body2" sx={{ mb: 0.5 }}>
                Pair {p.pair_no}:{" "}
                {p.rating === "same"
                  ? `${nameOf(p.first_fingerprint)} and ${nameOf(p.second_fingerprint)} felt the same`
                  : p.rating === "better"
                    ? `${nameOf(p.second_fingerprint)} felt better than ${nameOf(p.first_fingerprint)}`
                    : `${nameOf(p.first_fingerprint)} felt better than ${nameOf(p.second_fingerprint)}`}
                {p.note ? ` (${p.note})` : ""}
              </Typography>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Hidden while rating: seeing which measures agreed so far could sway the next answer. */}
      {comparison && !running && (
        <Card>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              Which measure agrees with you
            </Typography>
            <Typography sx={{ mb: 1 }}>{comparison.summary}</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              {comparison.ratings} ratings, {comparison.felt_the_same} of them &ldquo;the same&rdquo;.
              {comparison.without_recordings > 0 &&
                ` ${comparison.without_recordings} had no matching page recordings; the extension uploads every 5 minutes, so recent ones may still arrive.`}
            </Typography>
            {comparison.usable > 0 && (
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Measure</TableCell>
                      <TableCell>Reads</TableCell>
                      <TableCell align="right">Agreed with you</TableCell>
                      <TableCell align="right">Likely range</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {comparison.measures.map((m) => (
                      <TableRow key={m.measure} selected={m.measure === comparison.leader}>
                        <TableCell>{m.label}</TableCell>
                        <TableCell>{FAMILY[m.family]}</TableCell>
                        <TableCell align="right">
                          {m.pairs ? `${m.agreed} of ${m.pairs} (${pct(m.agreement)})` : "No difference seen"}
                        </TableCell>
                        <TableCell align="right">{m.pairs ? `${pct(m.low)} to ${pct(m.high)}` : ""}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
          </CardContent>
        </Card>
      )}
    </Box>
  );
}
