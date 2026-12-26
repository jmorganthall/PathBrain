// The browser extension this PathBrain ships: download it, and how to set it up on the test PC.
import { useState } from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Collapse from "@mui/material/Collapse";
import IconButton from "@mui/material/IconButton";
import Stack from "@mui/material/Stack";
import Tooltip from "@mui/material/Tooltip";
import DownloadIcon from "@mui/icons-material/Download";

import { api } from "../api/client";

/** The same download as an icon, for a page's top right corner. */
export function ExtensionDownloadIcon({ version }: { version: string }) {
  const label = `Download the browser extension, version ${version}`;
  return (
    <Tooltip title={label}>
      <IconButton href={api.labExtensionUrl()} download aria-label={label} color="primary" size="large">
        <DownloadIcon />
      </IconButton>
    </Tooltip>
  );
}

export default function ExtensionDownload() {
  const [steps, setSteps] = useState(false);
  return (
    <>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mt: 1.5 }}>
        <Button size="small" variant="outlined" startIcon={<DownloadIcon />} href={api.labExtensionUrl()} download>
          Download the extension
        </Button>
        <Button size="small" onClick={() => setSteps((s) => !s)} aria-expanded={steps}>
          {steps ? "Hide setup steps" : "Setup steps"}
        </Button>
      </Stack>
      <Collapse in={steps} unmountOnExit>
        <Box component="ol" sx={{ pl: 3, my: 1, typography: "body2", maxWidth: 720, "& li": { mb: 0.5 } }}>
          <li>On the PC, unzip the download somewhere it can stay.</li>
          <li>
            Double-click <code>start-lab-browser.cmd</code>. It opens a separate Edge used only for testing.
          </li>
          <li>
            In that Edge, open <code>edge://extensions</code>, turn on Developer mode, choose Load unpacked and
            pick the <code>pathbrain-extension</code> folder.
          </li>
          <li>
            Click the extension's toolbar icon, then Settings. PathBrain's address is filled in; enter the token
            set as <code>PATHBRAIN_FIELD_INGEST_TOKEN</code> on the server and save.
          </li>
          <li>
            Under Automatic updates, choose the same <code>pathbrain-extension</code> folder and press Allow. Then press
            Finish and choose Allow on every visit. New versions then install themselves.
          </li>
          <li>Turn on Lab mode, save, and press Test it now.</li>
          <li>Press Test while locked, then lock the PC for 4 minutes, to check it can measure while locked.</li>
          <li>Turn on Measure on the PC, on the dashboard's Test PC card. To measure right away, press Run now in the extension.</li>
        </Box>
      </Collapse>
    </>
  );
}
