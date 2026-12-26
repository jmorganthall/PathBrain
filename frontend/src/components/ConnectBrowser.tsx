// Connect this browser: make the browser you are looking at a test PC, with nothing to copy.
// The extension's own page asks for the browser's permission and gets the key; this only opens it.
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { TestDevice } from "../api/types";

/** Fixed by the key in extension/manifest.json. */
const PAGE = "chrome-extension://ocfdagedpmcnfecmanjblkkjejeoakkf/connect.html";

/** Does this browser have an extension that can connect? Its page can be read only if so. */
async function installed(): Promise<boolean> {
  try {
    return (await fetch(PAGE)).ok;
  } catch {
    return false;
  }
}

/** Says that a browser was just connected, at the top of the page it comes back to. */
export function JustConnected({ testingOn, onTurnOn }: { testingOn: boolean; onTurnOn: () => void }) {
  const [params, setParams] = useSearchParams();
  const done = params.get("connected");
  if (!done) return null;
  return (
    <Alert severity="success" sx={{ mb: 2 }} onClose={() => setParams({}, { replace: true })}>
      {done} is connected.{" "}
      {testingOn ? "It tests when nobody has used it for 5 minutes, or at once with Force test now." : (
        <>
          PathBrain isn&apos;t set to use PCs in its tests yet.{" "}
          <Button size="small" color="inherit" variant="outlined" onClick={onTurnOn}>Use PCs in tests</Button>
        </>
      )}
    </Alert>
  );
}

/** The last row of the device list: add the computer you are on. */
export default function ConnectBrowser({ sites, devices }: { sites: string[]; devices: TestDevice[] }) {
  const [params, setParams] = useSearchParams();
  const [steps, setSteps] = useState(false);
  const wanted = params.get("connect") !== null;

  const connect = useCallback(async () => {
    if (await installed()) {
      window.location.assign(`${PAGE}#${new URLSearchParams({ server: window.location.origin, sites: sites.join(",") })}`);
    } else {
      setSteps(true);
    }
  }, [sites]);

  // The extension opened this page to be connected. Drop that from the address, so Back works.
  useEffect(() => {
    if (!wanted) return;
    setParams({}, { replace: true });
    void connect();
  }, [wanted, setParams, connect]);

  const pcs = devices.filter((d) => d.kind === "pc");
  return (
    <>
      <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 1.5, borderTop: 1, borderColor: "divider", px: { xs: 2, sm: 3 }, py: 2 }}>
        <Typography variant="body2">
          {pcs.length ? "On a computer that isn't listed?" : "No PC is connected yet. Start with the computer you're on."}
        </Typography>
        <Button size="small" variant={pcs.length ? "outlined" : "contained"} onClick={() => void connect()}>Connect this browser</Button>
      </Box>
      <Dialog open={steps} onClose={() => setSteps(false)}>
        <DialogTitle>Add PathBrain to this browser</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: 1 }}>For Edge or Chrome on a computer. You do this once.</Typography>
          <Box component="ol" sx={{ pl: 3, m: 0, typography: "body2", "& li": { mb: 1 } }}>
            <li>Download the extension and unzip it where it can stay, such as Documents.</li>
            <li>
              Go to <code>edge://extensions</code> (<code>chrome://extensions</code> in Chrome) and turn on Developer mode.
            </li>
            <li>Choose Load unpacked and pick the <code>pathbrain-extension</code> folder. PathBrain then opens to connect.</li>
          </Box>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            Already added, but older? Unzip over the same folder and press Reload on that page. Then press Connect this browser again.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setSteps(false)}>Close</Button>
          <Button variant="contained" href={api.labExtensionUrl()} download>Download</Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
