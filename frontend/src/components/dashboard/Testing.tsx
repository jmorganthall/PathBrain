// What is measuring right now, which machines can, and what is planned for the day and the night.
// It starts nothing: tests are started on the Devices page.
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import LinearProgress from "@mui/material/LinearProgress";
import Link from "@mui/material/Link";
import Skeleton from "@mui/material/Skeleton";
import Typography from "@mui/material/Typography";
import ComputerIcon from "@mui/icons-material/Computer";
import StorageIcon from "@mui/icons-material/Storage";
import { Link as RouterLink } from "react-router-dom";

import type { AlldayView, DevicesView, FirstLookView, NightView, ResultsRunning, TestDevice } from "../../api/types";
import { aboutTime, fmtAgo } from "../../utils/format";
import { nameOf as deviceName, statusOf, TONES } from "../DeviceRow";
import { count } from "./shared";

interface Props {
  devices: DevicesView | null;
  running: ResultsRunning | null;
  night: NightView | null;
  allday: AlldayView | null;
  firstLook: FirstLookView | null;
}

function Device({ device, view }: { device: TestDevice; view: DevicesView }) {
  const status = statusOf(device, view);
  const Icon = device.kind === "pc" ? ComputerIcon : StorageIcon;
  const facts = device.kind === "pc"
    ? [device.pages ? `${count(device.pages, "page load")} kept` : "No page loads yet", device.last_measured ? `last measured ${fmtAgo(device.last_measured)}` : null]
    : [];
  return (
    <Box component="li" sx={{ display: "flex", gap: 1.5, py: 1.25, borderTop: 1, borderColor: "divider", "&:first-of-type": { borderTop: 0, pt: 0 } }}>
      <Icon sx={{ color: "text.secondary", mt: 0.25 }} fontSize="small" aria-hidden />
      <Box sx={{ minWidth: 0, flex: 1 }}>
        <Typography sx={{ fontWeight: 600, lineHeight: 1.35, overflowWrap: "anywhere" }}>{deviceName(device)}</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ display: "flex", alignItems: "baseline", gap: 1 }}>
          <Box component="span" aria-hidden sx={{ width: 8, height: 8, borderRadius: "50%", flexShrink: 0, bgcolor: TONES[status.tone] }} />
          <span>
            {status.text}
            {device.state === "measuring" && device.seconds_left !== null && `, ${aboutTime(device.seconds_left)} left`}
          </span>
        </Typography>
        {facts.some(Boolean) && (
          <Typography variant="body2" color="text.secondary" sx={{ fontVariantNumeric: "tabular-nums" }}>{facts.filter(Boolean).join(", ")}</Typography>
        )}
      </Box>
    </Box>
  );
}

/** The sentence the block opens with. */
function headline({ running, devices, night, allday, firstLook }: Props): string {
  const measuring = devices?.devices.find((d) => d.kind === "pc" && d.state === "measuring");
  if (running) {
    return `${measuring ? deviceName(measuring) : "A test"} is ${measuring ? "loading pages on" : "measuring"} ${running.name ?? "the current settings"}`;
  }
  if (devices?.forced && ["queued", "starting", "measuring"].includes(devices.forced.state)) return devices.forced.message || "A forced test is running";
  if (firstLook && ["waiting", "testing", "restoring"].includes(firstLook.state)) return "A first look is running";
  if (night && ["waiting", "testing", "restoring"].includes(night.state)) return "The night's tests are running";
  if (allday?.state === "testing" || allday?.state === "restoring") return "All-day testing is running";
  return "Nothing is being tested right now";
}

export default function Testing(props: Props) {
  const { devices, running, night, allday, firstLook } = props;
  // What each schedule says for itself, most pressing first. Each sentence is the server's own.
  const plans: { what: string; says: string }[] = [];
  if (firstLook && !["none", "done", "stopped"].includes(firstLook.state)) {
    plans.push({ what: "First look", says: `${firstLook.says}${firstLook.total ? ` ${firstLook.done} of ${firstLook.total} done.` : ""}` });
  }
  if (allday?.enabled) plans.push({ what: "By day", says: `${allday.says}${allday.pairs_today ? ` ${count(allday.pairs_today, "pair")} today.` : ""}` });
  if (night && night.state !== "off") plans.push({ what: "Tonight", says: night.says });

  return (
    <Card sx={{ height: "100%" }}>
      <CardContent>
        <Typography variant="h6" component="h2" role="status">{devices ? headline(props) : "Testing"}</Typography>
        {running && running.total > 0 && (
          <Box sx={{ mt: 1 }}>
            <LinearProgress variant="determinate" aria-label="This test" value={Math.min(100, (100 * running.done) / running.total)} />
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, fontVariantNumeric: "tabular-nums" }}>
              {running.done} of {running.total} rounds done{running.desktop_loads ? `, ${count(running.desktop_loads, "page load")} in so far` : ""}. Its numbers join the page when it ends.
            </Typography>
          </Box>
        )}
        {!devices ? (
          <Skeleton variant="rounded" height={96} sx={{ mt: 2 }} />
        ) : (
          <Box component="ul" sx={{ m: 0, mt: 2, p: 0, listStyle: "none" }}>
            {devices.devices.map((d) => <Device key={`${d.kind}:${d.name ?? ""}`} device={d} view={devices} />)}
          </Box>
        )}
        {devices && !devices.pc_testing_on && (
          <Typography variant="body2" sx={{ mt: 1.5, color: "warning.main" }}>Testing on PCs is switched off.</Typography>
        )}
        {plans.length > 0 && (
          <Box component="dl" sx={{ m: 0, mt: 2, pt: 2, borderTop: 1, borderColor: "divider", display: "grid", gridTemplateColumns: "max-content minmax(0, 1fr)", columnGap: 2, rowGap: 1, typography: "body2" }}>
            {plans.map((p) => (
              <Box key={p.what} sx={{ display: "contents" }}>
                <Box component="dt" sx={{ color: "text.secondary" }}>{p.what}</Box>
                <Box component="dd" sx={{ m: 0 }}>{p.says}</Box>
              </Box>
            ))}
          </Box>
        )}
        <Link component={RouterLink} to="/devices" variant="body2" sx={{ display: "inline-block", mt: 2 }}>Start a test or change the hours</Link>
      </CardContent>
    </Card>
  );
}
