// One machine on the Devices page: its name and one line saying whether it can test. Pressing it
// opens the rest: the tests you can start, the last results, then the facts, plainest first.
import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import ButtonBase from "@mui/material/ButtonBase";
import Collapse from "@mui/material/Collapse";
import LinearProgress from "@mui/material/LinearProgress";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import ComputerIcon from "@mui/icons-material/Computer";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import StorageIcon from "@mui/icons-material/Storage";
import WarningAmberIcon from "@mui/icons-material/WarningAmber";

import type { DevicesView, ForcedResult, ForcedTest, PcLink, TestDevice } from "../api/types";
import { aboutTime, fmtAgo, parseApiDate } from "../utils/format";
import { useNow } from "../utils/useNow";
import { hoursText } from "./TestingHoursDialog";

interface Props {
  device: TestDevice;
  view: DevicesView;
  onForce: (device: TestDevice) => void;
  onStop: () => void;
  onLink: (device: TestDevice, link: PcLink | null) => void;
  onHours: (device: TestDevice) => void;
  onDisconnect: (device: TestDevice) => void;
  onLockTest: (device: TestDevice) => void;
}

export const nameOf = (d: TestDevice) => d.name ?? "Unnamed PC";
export const forcing = (t: ForcedTest | null | undefined) => !!t && ["queued", "starting", "measuring"].includes(t.state);

const count = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const titled = (t: ForcedTest) => (t.minutes === null ? "Forced test" : t.minutes === 1 ? "Quick check" : `${t.minutes} minute test`);

/** Is that PC in the middle of its lock test? It doesn't check in meanwhile. */
const lockTesting = ({ lock_test: test }: TestDevice) =>
  !!test && !test.done && Date.now() - parseApiDate(test.at).getTime() < 5 * 60_000;

/** An estimate of the time left, counting down between polls. */
function TimeLeft({ seconds, starts = false }: { seconds: number; /** It begins a sentence. */ starts?: boolean }) {
  const now = useNow(true);
  const [from, setFrom] = useState({ seconds, at: Date.now() });
  useEffect(() => setFrom({ seconds, at: Date.now() }), [seconds]);
  const left = from.seconds - Math.max(0, now - from.at) / 1000;
  const text = left > 0 ? `${aboutTime(left)} left` : "almost done";
  return <>{starts ? `${sentence(text)}.` : text}</>;
}

type Tone = "success" | "info" | "warning" | "off";
const TONES: Record<Tone, string> = { success: "success.main", info: "info.main", warning: "warning.main", off: "text.disabled" };

/** "today at 5:00 PM", or the day it is. */
function opens(at: string | null): string {
  if (!at) return "later";
  const d = parseApiDate(at);
  const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? `today at ${time}` : `${d.toLocaleDateString(undefined, { weekday: "long" })} at ${time}`;
}

/** The one line under the name: can it test, and if not, when. */
function statusOf(device: TestDevice, view: DevicesView): { tone: Tone; text: string } {
  if (lockTesting(device)) return { tone: "info", text: "Running its lock test" };
  if (device.state === "measuring") return { tone: "info", text: "Measuring now" };
  if (device.state === "waiting") return { tone: "info", text: "Waiting while a PC measures" };
  if (device.state === "gone") return { tone: "off", text: device.last_seen ? `Offline, last seen ${fmtAgo(device.last_seen)}` : "Offline" };
  if (device.kind === "pc" && !view.pc_testing_on) return { tone: "off", text: "Online, but testing on PCs is off" };
  if (device.kind === "pc" && view.chosen !== null && view.chosen !== device.name) return { tone: "off", text: `Online, but only ${view.chosen} is used` };
  if (device.state === "off_hours") return { tone: "off", text: `Online. Testing hours start ${opens(device.opens_at)}` };
  if (device.state === "in_use") return { tone: "warning", text: "In use. Tests after 5 idle minutes" };
  return { tone: "success", text: device.kind === "pc" && device.joins_next_test ? "Ready, tests next" : "Ready" };
}

/** What needs attention: a few words for the closed row, the whole story for the open one. */
function problemsOf(device: TestDevice): { short: string; full: string }[] {
  const out = [];
  if (device.locked_ok === false) {
    out.push({
      short: "Can't measure while locked",
      full: "Its browser doesn't draw pages while the PC is locked, so none of them are usable. Leave it unlocked for tests.",
    });
  }
  if (device.clock_skew_s !== null) {
    out.push({
      short: "Its clock is off",
      full: `Its clock is ${Math.abs(device.clock_skew_s)} s off the server's, so some page loads may be unusable. Set its time automatically.`,
    });
  }
  return out;
}

/** A label and its value on one line, with room for a note under both. */
function Fact({ label, note, children }: { label: string; note?: ReactNode; children: ReactNode }) {
  return (
    <Box sx={{ py: 1, borderTop: 1, borderColor: "divider", "&:first-of-type": { borderTop: 0, pt: 0 } }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" spacing={2}>
        <Typography component="dt" variant="body2" color="text.secondary" sx={{ flexShrink: 0 }}>{label}</Typography>
        <Typography component="dd" variant="body2" sx={{ m: 0, textAlign: "right", minWidth: 0, overflowWrap: "anywhere", fontVariantNumeric: "tabular-nums" }}>
          {children}
        </Typography>
      </Stack>
      {note && <Box component="dd" sx={{ m: 0, mt: 0.5, typography: "body2", color: "text.secondary" }}>{note}</Box>}
    </Box>
  );
}

function Heading({ children }: { children: ReactNode }) {
  return <Typography variant="body2" component="h3" sx={{ fontWeight: 700 }}>{children}</Typography>;
}

/** A running forced test, shown whether the row is open or not, so Stop is always in reach. */
function Progress({ test, onStop }: { test: ForcedTest; onStop: () => void }) {
  const page = Math.max(1, test.page);
  const going = test.state === "measuring" && test.pages > 0;
  return (
    <Stack direction="row" spacing={2} alignItems="center" sx={{ pb: 2, pl: { sm: 5 } }}>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography variant="body2" role="status" sx={{ mb: 0.75, fontVariantNumeric: "tabular-nums" }}>
          {titled(test)}: {going ? `${test.minutes === null ? "" : `round ${test.round}, `}page ${page} of ${test.pages}` : test.message}
          {test.seconds_left !== null && (test.state === "queued"
            ? ` Takes ${aboutTime(test.seconds_left)} once it starts.`
            : <>{going ? ", " : " "}<TimeLeft seconds={test.seconds_left} starts={!going} /></>)}
        </Typography>
        <LinearProgress aria-label={titled(test)} variant={going ? "determinate" : "indeterminate"} value={going ? (100 * (page - 1)) / test.pages : undefined} />
      </Box>
      <Button size="small" color="error" variant="outlined" onClick={onStop}>Stop</Button>
    </Stack>
  );
}

/** The last forced test as a table: a row per site, a column per paint. */
function Result({ result }: { result: ForcedResult }) {
  const paints = [...new Set(result.sites.flatMap((s) => s.timings.map((t) => t.label)))];
  const cell = { py: 0.75, borderTop: 1, borderColor: "divider" };
  return (
    <Box>
      <Heading>{result.title}, {fmtAgo(result.at)}</Heading>
      {result.sites.length > 0 && (
        <Box component="table" sx={{ width: "100%", borderCollapse: "collapse", mt: 0.5, typography: "body2", fontVariantNumeric: "tabular-nums" }}>
          <thead>
            <tr>
              <Box component="th" scope="col" sx={{ py: 0.5, textAlign: "left", fontWeight: 400, color: "text.secondary" }}>Milliseconds</Box>
              {paints.map((p) => (
                <Box component="th" scope="col" key={p} sx={{ py: 0.5, pl: 1.5, textAlign: "right", fontWeight: 400, color: "text.secondary" }}>{sentence(p)}</Box>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.sites.map((s) => (
              <tr key={s.site}>
                <Box component="th" scope="row" sx={{ ...cell, textAlign: "left", fontWeight: 400, overflowWrap: "anywhere" }}>{s.site}</Box>
                {paints.map((p) => {
                  const got = s.timings.find((t) => t.label === p);
                  return <Box component="td" key={p} sx={{ ...cell, pl: 1.5, textAlign: "right" }}>{got ? Math.round(got.ms).toLocaleString() : "none"}</Box>;
                })}
              </tr>
            ))}
          </tbody>
        </Box>
      )}
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{sentence(result.note)} They count for the profile it ran on, but not in head-to-heads, because someone may have been using the PC.</Typography>
    </Box>
  );
}

/** The two tests a person can start here, and why not when they can't. */
function Actions({ device, view, onForce, onLockTest }: Props) {
  const lockable = device.can_lock_test || !!device.lock_test;
  const running = lockTesting(device);
  if (device.state === "gone" && !running) {
    return (
      <Typography variant="body2">
        Wake that PC and open its browser. If it stays offline, the PathBrain button in the browser&apos;s toolbar says what is missing.
      </Typography>
    );
  }
  return (
    <Box>
      <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" sx={{ "& > .MuiButton-root": { flex: { xs: "1 1 auto", sm: "0 0 auto" } } }}>
        <Button variant="outlined" color="warning" disabled={!!device.cannot_force || running || forcing(view.forced)} onClick={() => onForce(device)}>
          Force test now
        </Button>
        {lockable && (
          <Button variant="outlined" disabled={!device.can_lock_test || running || forcing(view.forced)} onClick={() => onLockTest(device)}>Test while locked</Button>
        )}
      </Stack>
      {device.cannot_force && <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>{device.cannot_force}</Typography>}
      {lockable && !running && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          For the locked test, press it, lock the PC within 2 minutes and leave it for 6.
        </Typography>
      )}
    </Box>
  );
}

function Lock({ device }: { device: TestDevice }) {
  const test = device.lock_test;
  if (!test) return null;
  const running = lockTesting(device);
  return (
    <Box role="status">
      <Heading>Lock test, {running ? "running now" : fmtAgo(test.at)}{!running && !test.done ? ", stopped part-way" : ""}</Heading>
      <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 2.5, typography: "body2", "& li": { mb: 0.5 } }}>
        {test.lines.map((line) => <li key={line}>{line}</li>)}
      </Box>
    </Box>
  );
}

const LINKS: Record<PcLink, string> = { wired: "Wired", wifi: "Wi-Fi" };
/** The select's value for a PC nobody has set. */
const NOT_SET = "none";

/** Wired or Wi-Fi: set by hand, with a suggestion, since a browser can't tell an extension. */
function Connection({ device, onLink }: Props) {
  const looks = device.rank?.looks ?? null;
  return (
    <Fact label="Connection" note={looks !== null && looks !== device.link && (
      <Stack direction="row" justifyContent="space-between" alignItems="center" spacing={1}>
        <span>Looks like {LINKS[looks]}, going by how steady it is.</span>
        <Button size="small" sx={{ flexShrink: 0 }} onClick={() => onLink(device, looks)}>Set to {LINKS[looks]}</Button>
      </Stack>
    )}>
      <TextField select size="small" value={device.link ?? NOT_SET} sx={{ minWidth: 116, textAlign: "left" }}
        SelectProps={{ SelectDisplayProps: { "aria-label": `Connection of ${nameOf(device)}` } }}
        onChange={(e) => onLink(device, e.target.value === NOT_SET ? null : (e.target.value as PcLink))}>
        <MenuItem value={NOT_SET}>Not set</MenuItem>
        <MenuItem value="wired">{LINKS.wired}</MenuItem>
        <MenuItem value="wifi">{LINKS.wifi}</MenuItem>
      </TextField>
    </Fact>
  );
}

function rankText({ rank, extension_version }: TestDevice, view: DevicesView): string {
  if (rank) return rank.of > 1 ? `${rank.place} of ${rank.of}, score ${rank.score}` : `Score ${rank.score}`;
  return extension_version !== view.extension_version ? "Needs the new extension" : "After 5 idle minutes";
}

function Facts(props: Props) {
  const { device, view } = props;
  const pc = device.kind === "pc";
  const outdated = !!(view.extension_version && device.extension_version && device.extension_version !== view.extension_version);
  return (
    <Box component="dl" sx={{ m: 0 }}>
      <Fact label="Last test">{device.last_measured ? fmtAgo(device.last_measured) : "None yet"}</Fact>
      {device.tests > 0 && <Fact label="So far">{count(device.tests, "test")}{device.pages ? `, ${count(device.pages, "page")}` : ""}</Fact>}
      {pc && <Fact label="Rank">{rankText(device, view)}</Fact>}
      {device.round && (
        <Fact label="One round takes">
          {sentence(aboutTime(device.round.seconds))}
          {device.round.basis === "own" ? `, from its last ${device.round.rounds}` : device.round.basis === "others" ? ", going by other PCs too" : ", a guess for now"}
        </Fact>
      )}
      {pc && <Connection {...props} />}
      {pc && (
        <Fact label="Testing hours" note={device.hours && (
          <Box component="ul" sx={{ m: 0, p: 0, listStyle: "none" }}>{hoursText(device.hours).map((t) => <li key={t}>{t}</li>)}</Box>
        )}>
          <Stack component="span" direction="row" alignItems="center" justifyContent="flex-end" spacing={1}>
            {!device.hours && <span>Any time it&apos;s idle</span>}
            <Button size="small" aria-label={`Change testing hours of ${nameOf(device)}`} onClick={() => props.onHours(device)}>Change</Button>
          </Stack>
        </Fact>
      )}
      {device.locked_ok && <Fact label="While locked">Can measure</Fact>}
      {device.extension_version && (
        <Fact label="Extension">{device.extension_version}{outdated ? ` (${view.extension_version} is out)` : ""}</Fact>
      )}
    </Box>
  );
}

/** What few people need often: what it measures, what its score rests on, and disconnecting it. */
function More({ device, onDisconnect }: Props) {
  const [open, setOpen] = useState(false);
  const list = { m: 0, mt: 0.5, pl: 2.5, typography: "body2", color: "text.secondary" };
  return (
    <Box>
      <Button size="small" color="inherit" sx={{ ml: -0.75 }} aria-expanded={open} onClick={() => setOpen((o) => !o)}
        endIcon={<ExpandMoreIcon sx={{ transform: open ? "rotate(180deg)" : "none" }} />}>
        {open ? "Less" : "More about it"}
      </Button>
      {open && (
        <Stack spacing={2} sx={{ mt: 1 }}>
          {device.rank && (
            <Box>
              <Heading>What its score rests on</Heading>
              <Box component="ul" sx={list}>{device.rank.why.map((w) => <li key={w}>{sentence(w)}</li>)}</Box>
            </Box>
          )}
          <Box>
            <Heading>What it measures</Heading>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{sentence(device.measures.join(", "))}.</Typography>
          </Box>
          {device.has_key && (
            <Box><Button size="small" variant="outlined" color="error" onClick={() => onDisconnect(device)}>Disconnect this PC</Button></Box>
          )}
        </Stack>
      )}
    </Box>
  );
}

export default function DeviceRow(props: Props) {
  const { device, view, onStop } = props;
  const [open, setOpen] = useState(false);
  const id = useId();
  const pc = device.kind === "pc";
  const status = statusOf(device, view);
  const problems = problemsOf(device);
  const test = pc && view.forced && view.forced.device === device.name ? view.forced : null;
  const running = forcing(test);
  const Icon = pc ? ComputerIcon : StorageIcon;

  // A test that just ended here opens its row, so the result is on screen without looking for it.
  const was = useRef(running);
  useEffect(() => {
    if (was.current && !running) setOpen(true);
    was.current = running;
  }, [running]);

  return (
    <Box sx={{ borderTop: 1, borderColor: "divider", "&:first-of-type": { borderTop: 0 }, px: { xs: 2, sm: 3 } }}>
      <Box component="h2" sx={{ m: 0, mx: { xs: -2, sm: -3 } }}>
        <ButtonBase aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}
          sx={{ width: "100%", px: { xs: 2, sm: 3 }, py: 2, gap: 2, textAlign: "left", fontFamily: "inherit", "&:hover": { bgcolor: "action.hover" }, "&.Mui-focusVisible": { outline: "2px solid", outlineColor: "primary.main", outlineOffset: -2 } }}>
          <Icon sx={{ color: "text.secondary" }} aria-hidden />
          <Box component="span" sx={{ flex: 1, minWidth: 0 }}>
            <Typography component="span" sx={{ display: "block", fontWeight: 600, lineHeight: 1.35, overflowWrap: "anywhere" }}>{nameOf(device)}</Typography>
            <Typography component="span" variant="body2" color="text.secondary" sx={{ display: "flex", alignItems: "baseline", gap: 1, mt: 0.25 }}>
              <Box component="span" aria-hidden sx={{ width: 8, height: 8, borderRadius: "50%", flexShrink: 0, bgcolor: TONES[status.tone] }} />
              <span>
                {status.text}
                {!running && device.seconds_left !== null && <>, <TimeLeft seconds={device.seconds_left} /></>}
              </span>
            </Typography>
            {!open && problems.map((p) => (
              <Typography key={p.short} component="span" variant="body2" sx={{ display: "flex", alignItems: "center", gap: 0.5, mt: 0.25, ml: "-4px", color: "warning.main" }}>
                <WarningAmberIcon sx={{ fontSize: 16 }} aria-hidden />{p.short}
              </Typography>
            ))}
          </Box>
          <ExpandMoreIcon aria-hidden sx={{ color: "text.secondary", transform: open ? "rotate(180deg)" : "none", transition: "transform 200ms ease-out", "@media (prefers-reduced-motion: reduce)": { transition: "none" } }} />
        </ButtonBase>
      </Box>
      {running && test && <Progress test={test} onStop={onStop} />}
      <Collapse in={open} timeout={200} unmountOnExit id={id} sx={{ "@media (prefers-reduced-motion: reduce)": { transition: "none !important" } }}>
        <Stack spacing={2.5} sx={{ pb: 2.5, pl: { sm: 5 } }}>
          {problems.map((p) => <Alert key={p.short} severity="warning">{p.full}</Alert>)}
          {test && (test.state === "failed" || test.state === "stopped") && (
            <Alert severity={test.state === "failed" ? "error" : "info"}>{titled(test)}: {test.message}</Alert>
          )}
          {pc && !running && <Actions {...props} />}
          <Box sx={{ display: "grid", gridTemplateColumns: { xs: "minmax(0, 1fr)", md: pc ? "minmax(0, 1fr) minmax(0, 1fr)" : "minmax(0, 28rem)" }, columnGap: 5, rowGap: 2.5, alignItems: "start" }}>
            {pc && (device.last_forced || device.lock_test) && (
              <Stack spacing={2.5}>
                <Lock device={device} />
                {device.last_forced && <Result result={device.last_forced} />}
              </Stack>
            )}
            <Stack spacing={1}>
              <Facts {...props} />
              <More {...props} />
            </Stack>
          </Box>
        </Stack>
      </Collapse>
    </Box>
  );
}
