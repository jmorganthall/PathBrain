// All-day testing: its switch, a pause, and behind a press what it found and which profiles it uses.
import { useCallback, useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Checkbox from "@mui/material/Checkbox";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { AlldayDetail, AlldayView } from "../api/types";
import Loading from "./Loading";

const POLL_MS = 5_000;
/** The server takes at most this many chosen profiles. */
const MOST = 6;

const list = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

/** What turning it on does to the network, before it does it. */
function TurnOn({ view, onClose, onConfirm }: { view: AlldayView; onClose: () => void; onConfirm: () => void }) {
  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Turn on all-day testing?</DialogTitle>
      <DialogContent>
        <Typography variant="body2">This changes your live firewall settings while people are using the network.</Typography>
        <Box component="ul" sx={{ pl: 2.5, my: 1.5, typography: "body2", "& li": { mb: 0.5 } }}>
          <li>While a PC is free, it tests the profiles that look best on your PC against each other, back to back.</li>
          <li>Everyone on your network is on one of those profiles during a test, about five minutes at a stretch. Your own settings go back each time.</li>
          <li>It stops when someone uses the PC, unless you allowed that in its testing hours.</li>
          <li>It runs at any hour a PC is free: in its testing hours if you set some, otherwise whenever it&apos;s idle.</li>
          <li>Profiles the PC hasn&apos;t tried yet wait for a first look.</li>
          <li>{view.profiles.length ? `It uses ${list(view.profiles.map((p) => p.name))} first.` : "PathBrain picks the profiles."} SQM off is never used.</li>
          <li>Pause and the switch both stop it right away and put your settings back.</li>
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={onConfirm}>Turn on</Button>
      </DialogActions>
    </Dialog>
  );
}

function Details({ view, onClose, onSave }: { view: AlldayView; onClose: () => void; onSave: (profiles: string[]) => void }) {
  const [detail, setDetail] = useState<AlldayDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [auto, setAuto] = useState(view.automatic);
  const [picked, setPicked] = useState<string[]>(view.profiles.map((p) => p.fingerprint));
  useEffect(() => {
    api.alldayDetail().then(setDetail).catch((e) => setError(e instanceof Error ? e.message : "Couldn't read the results"));
  }, []);
  const toggle = (fp: string) => setPicked((now) => (now.includes(fp) ? now.filter((x) => x !== fp) : [...now, fp]));
  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>All-day testing</DialogTitle>
      <DialogContent>
        {error && <Alert severity="error">{error}</Alert>}
        {!detail && !error && <Loading />}
        {detail && (
          <>
            {detail.duels.length > 0 && <Typography component="h3" variant="body2" sx={{ fontWeight: 700 }}>Playing each other now</Typography>}
            {detail.duels.map((d) => (
              <Box key={`${d.a.fingerprint}${d.b.fingerprint}${d.in_use}`} sx={{ py: 1, borderBottom: 1, borderColor: "divider" }}>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  {d.a.name} against {d.b.name}: {d.winner === null ? "not settled" : `${d[d.winner].name} is clearly better`}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {d.pairs} pair{d.pairs === 1 ? "" : "s"}{d.in_use ? " while the PC may have been in use, so not used to pick the winner" : ""}. {d.a.name}: {d.says || "no difference measured"}.
                </Typography>
              </Box>
            ))}
            <Typography component="h3" variant="body2" sx={{ fontWeight: 700, mt: detail.duels.length > 0 ? 3 : 0 }}>
              {detail.live ? `${detail.live.name} (live) against each profile` : "The firewall didn't answer, so there is nothing to compare with"}
            </Typography>
            {detail.live && detail.results.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>No back-to-back pairs on a PC yet.</Typography>}
            {detail.results.map((r) => (
              <Box key={`${r.rival.fingerprint}${r.in_use}`} sx={{ py: 1, borderBottom: 1, borderColor: "divider" }}>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  {r.rival.name}: {r.winner === "rival" ? "clearly better" : r.winner === "live" ? "clearly worse" : "not settled"}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {r.pairs} pair{r.pairs === 1 ? "" : "s"}{r.in_use ? " while the PC may have been in use, so not used to pick the winner" : ""}. {r.says.charAt(0).toUpperCase() + r.says.slice(1)}{r.says && "."}
                </Typography>
              </Box>
            ))}
            <Typography component="h3" variant="body2" sx={{ fontWeight: 700, mt: 3 }}>Profiles to test</Typography>
            <FormControlLabel control={<Switch checked={auto} onChange={(e) => setAuto(e.target.checked)} />} label="Let PathBrain pick" />
            {auto && (
              <Typography variant="body2" color="text.secondary">
                The four that look best on your PC play each other, the two with the fewest pairs first. One that falls behind drops out and the next takes its place. If you pick profiles instead, your live profile plays each of them.
              </Typography>
            )}
            <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
              A profile that changes a setting not yet shown to be safe for your connection is only tested at night.
            </Typography>
            {!auto && (
              <Box>
                {detail.choices.map((c) => (
                  <FormControlLabel key={c.fingerprint} sx={{ display: "flex" }} label={c.name}
                    control={<Checkbox checked={picked.includes(c.fingerprint)} disabled={!picked.includes(c.fingerprint) && picked.length >= MOST} onChange={() => toggle(c.fingerprint)} />} />
                ))}
                {detail.choices.length === 0 && <Typography variant="body2" color="text.secondary">Your PC hasn&apos;t measured another profile that can be used by day.</Typography>}
              </Box>
            )}
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
        <Button variant="contained" disabled={!detail || (!auto && picked.length === 0)} onClick={() => onSave(auto ? [] : picked)}>Save profiles</Button>
      </DialogActions>
    </Dialog>
  );
}

export default function AlldayCard({ onError }: { onError: (message: string) => void }) {
  const [view, setView] = useState<AlldayView | null>(null);
  const [open, setOpen] = useState<"on" | "details" | null>(null);
  const [saving, setSaving] = useState(false);

  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setView(await api.allday());
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);

  const send = async (what: () => Promise<AlldayView>) => {
    setSaving(true);
    setOpen(null);
    try {
      setView(await what());
    } catch (e) {
      onError(e instanceof Error ? e.message : "Couldn't save");
    } finally {
      setSaving(false);
    }
  };

  if (!view) return null;
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Stack direction="row" justifyContent="space-between" alignItems="center">
          <Typography variant="h6" component="h2" id="allday-title">All-day testing</Typography>
          <Switch checked={view.enabled} disabled={saving} inputProps={{ "aria-labelledby": "allday-title" }}
            onChange={(e) => (e.target.checked ? setOpen("on") : void send(() => api.setAllday({ enabled: false })))} />
        </Stack>
        <Typography variant="body2" role="status">{view.says}</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
          {view.enabled
            ? `${view.pairs_today} pair${view.pairs_today === 1 ? "" : "s"} in the last 24 hours.`
            : "Compares the profiles that look best on your PC with each other, at any hour a PC is free. Untried ones wait for a first look."}
        </Typography>
        {view.enabled && view.profiles.length > 0 && (
          <Typography variant="body2" sx={{ mt: 1 }}>
            {view.automatic ? "Best so far, now playing each other" : "Your live profile against"}: {view.profiles.map((p) => p.name).join(", ")}.{view.automatic && " Not a result yet."}
          </Typography>
        )}
        <Stack direction="row" spacing={1} sx={{ mt: 1.5 }}>
          {view.enabled && view.state !== "paused" && <Button variant="outlined" disabled={saving} onClick={() => void send(api.pauseAllday)}>Pause for today</Button>}
          {view.state === "paused" && <Button variant="outlined" disabled={saving} onClick={() => void send(api.resumeAllday)}>Resume</Button>}
          <Button disabled={saving} onClick={() => setOpen("details")}>Results and profiles</Button>
        </Stack>
      </CardContent>
      {open === "on" && <TurnOn view={view} onClose={() => setOpen(null)} onConfirm={() => void send(() => api.setAllday({ enabled: true }))} />}
      {open === "details" && <Details view={view} onClose={() => setOpen(null)} onSave={(profiles) => void send(() => api.setAllday({ profiles }))} />}
    </Card>
  );
}
