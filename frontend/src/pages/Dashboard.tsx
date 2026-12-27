// The Dashboard: what your own PCs measured, most important first.
//
//   1. Which profile is best (the Verdict's answer), and what a page load takes on it, on the
//      profile the firewall runs and with SQM off, in ms per measure.
//   2. What is being tested now and what is planned, beside the head-to-heads played so far.
//   3. Every measured profile on one chart, then the same three profiles site by site.
//   4. Page loads as they arrive.
//
// Everything is read from page loads and back-to-back pairs measured by a PC's browser. The old
// NAS scores are not on this page; they are still on their own pages. It starts nothing and
// changes nothing: tests are started on Devices.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Link from "@mui/material/Link";
import Skeleton from "@mui/material/Skeleton";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router-dom";

import { api } from "../api/client";
import type { AlldayView, DevicesView, FirstLookView, LabMatchups, NightView, OnFirewall, VerdictNow } from "../api/types";
import LabArrivalsCard from "../components/LabArrivalsCard";
import PageHeader from "../components/PageHeader";
import Answer from "../components/dashboard/Answer";
import Matches from "../components/dashboard/Matches";
import ProfileMap from "../components/dashboard/ProfileMap";
import SiteBySite from "../components/dashboard/SiteBySite";
import Testing from "../components/dashboard/Testing";
import type { Cast } from "../components/dashboard/shared";
import { useLiveResults } from "../hooks/useLiveResults";

/** How often the cheap reads are asked again while the page is in view. */
const POLL_MS = 10_000;

/** Ask for something now and every `POLL_MS` while the tab is visible. A failed ask keeps the last answer. */
function usePolled<T>(ask: () => Promise<T>): T | null {
  const [value, setValue] = useState<T | null>(null);
  const asking = useRef(ask);
  asking.current = ask;
  useEffect(() => {
    let live = true;
    const go = () => {
      if (document.visibilityState !== "visible") return;
      asking.current().then((v) => live && setValue(v)).catch(() => undefined);
    };
    go();
    const id = window.setInterval(go, POLL_MS);
    return () => {
      live = false;
      window.clearInterval(id);
    };
  }, []);
  return value;
}

export default function Dashboard() {
  // undefined: being read. null: couldn't be read.
  const [verdict, setVerdict] = useState<VerdictNow | null | undefined>(undefined);
  const [met, setMet] = useState<LabMatchups | null | undefined>(undefined);

  const judge = useCallback(() => {
    api.verdict(1).then((v) => setVerdict(v.verdict)).catch(() => setVerdict((now) => now ?? null));
    api.labMatchups().then(setMet).catch(() => setMet((now) => now ?? null));
  }, []);
  useEffect(() => {
    judge();
  }, [judge]);

  // A finished test brings new loads, and with them maybe a new answer.
  const landed = useRef<() => void>(() => undefined);
  const { table, running, failed, reload } = useLiveResults("desktop", () => landed.current());
  landed.current = () => {
    void reload();
    judge();
  };

  const devices = usePolled<DevicesView>(api.devices);
  const night = usePolled<NightView>(api.night);
  const allday = usePolled<AlldayView>(api.allday);
  const firstLook = usePolled<FirstLookView>(api.firstLook);
  const onFirewall = usePolled<OnFirewall>(api.onFirewall);
  const follow = usePolled(api.crownFollow);

  const cast: Cast = useMemo(() => {
    const firewall = onFirewall?.fingerprint ?? null;
    return {
      best: verdict?.fingerprint ?? null,
      firewall,
      off: table?.rows.find((r) => r.is_sqm_off)?.fingerprint ?? (onFirewall?.is_sqm_off ? firewall : null),
    };
  }, [verdict, onFirewall, table]);

  const nameOf = useCallback((fp: string) => {
    if (fp === cast.off) return "SQM off";
    return met?.names[fp] ?? table?.rows.find((r) => r.fingerprint === fp)?.name ?? (onFirewall?.fingerprint === fp ? onFirewall.name : null) ?? fp.slice(0, 8);
  }, [cast.off, met, table, onFirewall]);

  const nothingYet = table !== null && table.rows.length === 0;

  return (
    <Box>
      <PageHeader title="Dashboard" lead="Which settings load pages fastest, measured by your own PCs." compact />
      {failed && <Alert severity="warning" sx={{ mb: 2 }}>PathBrain didn&apos;t answer just now. These are the last numbers it gave.</Alert>}

      <Answer verdict={verdict} met={met} table={table} onFirewall={onFirewall} cast={cast} autoApply={follow ? follow.config.enabled : null} nameOf={nameOf} />

      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "minmax(0, 1fr)", md: "minmax(0, 5fr) minmax(0, 6fr)" }, gap: 2, mb: 2, alignItems: "stretch" }}>
        <Testing devices={devices} running={running} night={night} allday={allday} firstLook={firstLook} />
        {met ? <Matches met={met} cast={cast} nameOf={nameOf} /> : (
          <Card>
            <CardContent>
              <Typography variant="h6" component="h2">Head-to-heads</Typography>
              {met === undefined ? <Skeleton variant="rounded" height={160} sx={{ mt: 1.5 }} /> : (
                <Typography variant="body2" color="text.secondary">Couldn&apos;t read the matches. Reload the page to try again.</Typography>
              )}
            </CardContent>
          </Card>
        )}
      </Box>

      {table === null && !failed && <Skeleton variant="rounded" height={360} sx={{ mb: 2 }} />}
      {nothingYet && (
        <Card sx={{ mb: 2 }}>
          <CardContent>
            <Typography variant="h6" component="h2">No PC has measured a page in the last {table.days} days</Typography>
            <Typography sx={{ mt: 0.5, maxWidth: "65ch" }}>
              This page fills in from the browser extension on your PCs. Connect a browser on the Devices page and start a test there;
              its page loads appear here as they arrive.
            </Typography>
            <Button component={RouterLink} to="/devices" variant="contained" sx={{ mt: 2 }}>Open Devices</Button>
          </CardContent>
        </Card>
      )}
      {table && !nothingYet && (
        <>
          <ProfileMap table={table} cast={cast} early={verdict?.looks_best[0]?.fingerprint ?? null} />
          <SiteBySite table={table} cast={cast} nameOf={nameOf} />
        </>
      )}

      <LabArrivalsCard compact />

      <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
        Only loads measured by a PC&apos;s browser are on this page. The old NAS scores are kept on{" "}
        <Link component={RouterLink} to="/overall">Best profile</Link> and <Link component={RouterLink} to="/history">Run history</Link>, and decide nothing here.
      </Typography>
    </Box>
  );
}
