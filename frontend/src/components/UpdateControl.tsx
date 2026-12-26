import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import CircularProgress from "@mui/material/CircularProgress";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Link from "@mui/material/Link";
import Snackbar from "@mui/material/Snackbar";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import SystemUpdateAltIcon from "@mui/icons-material/SystemUpdateAlt";

import type { ReactNode } from "react";

import { api, ApiError } from "../api/client";
import type { BuildChanges, UpdateMode, VersionInfo } from "../api/types";

// How long to wait for the new build to answer before calling the update a no-show. A pull +
// recreate is normally seconds; four minutes is generous for a slow registry and still short
// enough that a silent no-op gets reported instead of spinning.
const UPDATE_POLL_MS = 4 * 60 * 1000;

// Which build this browser last saw, and the one before it, so "what changed" has an answer
// after the update as well as before it.
const SEEN_KEY = "pathbrain.build.seen";
const PREVIOUS_KEY = "pathbrain.build.previous";

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // private window: no history, nothing else changes
  }
}

/** Notes the running build; returns the build it replaced when this is the first look at it. */
function noteBuild(sha: string): string | null {
  const seen = read(SEEN_KEY);
  if (seen === sha) return null;
  try {
    localStorage.setItem(SEEN_KEY, sha);
    if (seen) localStorage.setItem(PREVIOUS_KEY, seen);
  } catch {
    return null;
  }
  return seen;
}

/** The build this browser saw before the running one, or null when it has only seen one. */
export function buildBeforeThis(sha: string): string | null {
  const previous = read(PREVIOUS_KEY);
  return previous && previous !== sha ? previous : null;
}

/** The merged changes in the build waiting to be pulled, or those since an earlier one. */
export function ChangesDialog({
  open,
  since,
  title,
  note,
  onClose,
  actions,
}: {
  open: boolean;
  since?: string;
  title?: string;
  note?: ReactNode;
  onClose: () => void;
  actions?: ReactNode;
}) {
  const [data, setData] = useState<BuildChanges | null>(null);
  useEffect(() => {
    if (!open) return;
    let alive = true;
    setData(null);
    api
      .buildChanges(since)
      .then((d) => alive && setData(d))
      .catch(
        (e) =>
          alive &&
          setData({
            from_sha: null,
            to_sha: null,
            changes: [],
            error: e instanceof Error ? e.message : "Could not read the list.",
          }),
      );
    return () => {
      alive = false;
    };
  }, [open, since]);

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{title ?? "What changed in this build"}</DialogTitle>
      <DialogContent>
        {note}
        {!data ? (
          <CircularProgress size={20} />
        ) : (
          <>
            {data.from_sha && data.to_sha && (
              <Typography variant="caption" color="text.secondary">
                Build {data.from_sha} to {data.to_sha}
              </Typography>
            )}
            {data.error && <Alert severity="info">{data.error}</Alert>}
            {!data.error && data.changes.length === 0 && (
              <Typography variant="body2">No changes to list.</Typography>
            )}
            <Box component="ul" sx={{ pl: 2.5, my: 1 }}>
              {data.changes.map((c) => (
                <Typography key={c.sha} component="li" variant="body2" sx={{ mb: 0.75 }}>
                  {c.title}{" "}
                  <Link href={c.url} target="_blank" rel="noopener noreferrer" color="text.secondary">
                    {c.pr ? `#${c.pr}` : c.sha}
                  </Link>
                </Typography>
              ))}
            </Box>
          </>
        )}
      </DialogContent>
      <DialogActions>{actions ?? <Button onClick={onClose}>Close</Button>}</DialogActions>
    </Dialog>
  );
}

type Snack = { msg: string; sev: "info" | "warning" | "error" | "success"; since?: string };

// The top bar's update control: nothing while the build is current; "Update available" and
// "Update now" once a newer image can be pulled; "Reload" when the server moved on under a page
// that was left open. It reads the backend's cached /api/version, so it never hammers GitHub.
export default function UpdateChip() {
  const [info, setInfo] = useState<VersionInfo | null>(null);
  // idle → triggering (POST in flight) → updating (container recreating; poll for it to return).
  const [phase, setPhase] = useState<"idle" | "triggering" | "updating">("idle");
  const [snack, setSnack] = useState<Snack | null>(null);
  const [dialog, setDialog] = useState<"update" | "changes" | null>(null);
  const [stale, setStale] = useState(false);
  const { pathname } = useLocation();
  // The build this page was loaded from. The page's own scripts belong to it.
  const loaded = useRef<string | null>(null);
  // Set while the person is expecting an update, so its arrival reloads the page by itself.
  const expecting = useRef(false);

  const check = useCallback(
    () =>
      api
        .version()
        .then((v) => {
          setInfo(v);
          if (!v.git_sha) return;
          if (loaded.current === null) {
            loaded.current = v.git_sha;
            const replaced = noteBuild(v.git_sha);
            if (replaced)
              setSnack({ msg: `PathBrain is now on build ${v.git_sha_short}.`, sev: "success", since: replaced });
          } else if (loaded.current !== v.git_sha) {
            if (expecting.current) window.location.reload();
            else setStale(true);
          }
        })
        .catch(() => {}), // restarting, or offline: the next look will tell
    [],
  );

  const waiting = !!info?.update_waiting_since;
  const every = phase === "updating" ? 4_000 : waiting || info?.build_pending ? 20_000 : 5 * 60_000;
  useEffect(() => {
    void check();
  }, [check]);
  useEffect(() => {
    const t = setInterval(check, every);
    // A tab left open in the background is looked at again the moment it is opened.
    const onVisible = () => document.visibilityState === "visible" && void check();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(t);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [check, every]);

  // Give up eventually. Watchtower answering "accepted" never meant the build changed — if this
  // container is outside its scope, it happily accepts and updates nothing — so say so plainly
  // and point at the ledger that recorded the attempt.
  useEffect(() => {
    if (phase !== "updating") return;
    const t = setTimeout(() => {
      expecting.current = false;
      setPhase("idle");
      setSnack({
        msg:
          "Watchtower accepted the request but the build hasn't changed. See Plugins → " +
          "Watchtower → Update history for what happened.",
        sev: "warning",
      });
    }, UPDATE_POLL_MS);
    return () => clearTimeout(t);
  }, [phase]);

  // Moving to another page discards this one anyway, so that is the moment to pick up the new
  // build. Never on its own: the page may hold a half-filled form or a test in progress.
  const from = useRef(pathname);
  useEffect(() => {
    if (from.current === pathname) return;
    from.current = pathname;
    if (stale) window.location.reload();
  }, [pathname, stale]);

  const update = (mode: UpdateMode) => {
    setDialog(null);
    setPhase("triggering");
    const started = (msg: string) => {
      expecting.current = true;
      setPhase("updating");
      setSnack({ msg, sev: "info" });
    };
    api
      .triggerUpdate(mode)
      .then((r) => {
        if (r.waiting) {
          expecting.current = true;
          setPhase("idle");
          setSnack({ msg: r.detail || "PathBrain will update when the current test finishes.", sev: "info" });
          void check();
        } else {
          started("Updating. This page reloads by itself when the new build is up.");
        }
      })
      .catch((e) => {
        // A *successful* update severs this very request as the container is recreated, so a
        // dropped connection (ApiError status 0) means "it's happening", not a failure. Only a real
        // HTTP error from a still-alive backend (busy, Watchtower unreachable, bad token) is one.
        if (e instanceof ApiError && e.status === 0) {
          started("Updating. This page reloads by itself when the new build is up.");
        } else {
          setPhase("idle");
          setSnack({ msg: e instanceof Error ? e.message : "Update failed to start.", sev: "error" });
          void check();
        }
      });
  };

  const callOff = () =>
    api
      .cancelWaitingUpdate()
      .then(() => {
        expecting.current = false;
        setDialog(null);
        return check();
      })
      .catch((e) => setSnack({ msg: e instanceof Error ? e.message : "Could not cancel.", sev: "error" }));

  const busy = info?.update_busy ?? [];
  const busyText = busy.join(", ");
  // The server's own word on a wait that came to nothing; there is no press to answer to by then.
  const waitError = info?.update_wait_error;
  useEffect(() => {
    if (waitError) setSnack({ msg: `The update didn't happen: ${waitError}`, sev: "error" });
  }, [waitError]);

  let control: ReactNode = null;
  if (stale) {
    control = (
      <Tooltip title={`PathBrain was updated to build ${info?.git_sha_short}. This page is from the older one.`}>
        <Button
          size="small"
          variant="contained"
          onClick={() => window.location.reload()}
          sx={{ mr: 1, flexShrink: 0, whiteSpace: "nowrap" }}
        >
          Reload
        </Button>
      </Tooltip>
    );
  } else if (info?.update_available || waiting || phase !== "idle") {
    const canUpdate = !!info?.self_update;
    control = (
      <>
        <Chip
          icon={<SystemUpdateAltIcon />}
          label={waiting ? "Update waiting" : "Update available"}
          color="warning"
          size="small"
          variant="outlined"
          onClick={() => setDialog("update")}
          // On a phone the bar can't fit both; the button is the one that matters. While an
          // update waits there is no button, so the chip stays.
          sx={{
            mr: 1,
            flexShrink: 0,
            display: canUpdate && !waiting ? { xs: "none", sm: "inline-flex" } : "inline-flex",
          }}
        />
        {canUpdate && !waiting && (
          <Button
            size="small"
            variant="contained"
            color="warning"
            // Nothing running: one press updates. Something running: ask first.
            onClick={() => (busy.length ? setDialog("update") : update("now"))}
            disabled={phase !== "idle"}
            startIcon={phase === "idle" ? <SystemUpdateAltIcon /> : <CircularProgress size={14} color="inherit" />}
            // Never let the action button shrink or wrap out of the toolbar on mobile.
            sx={{ mr: 1, flexShrink: 0, whiteSpace: "nowrap" }}
          >
            {phase === "idle" ? "Update now" : phase === "triggering" ? "Starting…" : "Updating…"}
          </Button>
        )}
      </>
    );
  }

  return (
    <>
      {control}
      <ChangesDialog
        open={dialog === "update"}
        title={waiting ? "Update waiting" : "Update available"}
        onClose={() => setDialog(null)}
        note={
          (waiting || busy.length > 0) && (
            <Alert severity={waiting ? "info" : "warning"} sx={{ mb: 2 }}>
              {waiting
                ? `PathBrain will update when this finishes: ${busyText || "the current test"}.`
                : `Running now: ${busyText}. Updating restarts PathBrain and would cut it off.`}
            </Alert>
          )
        }
        actions={
          <>
            <Button onClick={() => setDialog(null)}>Close</Button>
            {waiting && <Button onClick={() => void callOff()}>Don&apos;t update</Button>}
            {info?.self_update && busy.length > 0 && (
              <Button color="error" onClick={() => update("force")}>
                Interrupt and update
              </Button>
            )}
            {info?.self_update && !waiting && (
              <Button variant="contained" onClick={() => update(busy.length ? "when_idle" : "now")}>
                {busy.length ? "Update when it finishes" : "Update now"}
              </Button>
            )}
          </>
        }
      />
      <ChangesDialog open={dialog === "changes"} since={snack?.since} onClose={() => { setDialog(null); setSnack(null); }} />
      <Snackbar
        open={!!snack && dialog === null}
        autoHideDuration={phase === "updating" ? null : 8000}
        onClose={(_, reason) => reason !== "clickaway" && setSnack(null)}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      >
        {snack ? (
          <Alert
            severity={snack.sev}
            variant="filled"
            onClose={phase === "updating" ? undefined : () => setSnack(null)}
            action={
              snack.since ? (
                <Button color="inherit" size="small" onClick={() => setDialog("changes")}>
                  What changed
                </Button>
              ) : undefined
            }
          >
            {snack.msg}
          </Alert>
        ) : undefined}
      </Snackbar>
    </>
  );
}
