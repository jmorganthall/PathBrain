// The browser extension this PathBrain ships, as a download. ConnectBrowser.tsx sets it up.
import IconButton from "@mui/material/IconButton";
import Tooltip from "@mui/material/Tooltip";
import DownloadIcon from "@mui/icons-material/Download";

import { api } from "../api/client";

/** An icon for a page's top right corner. */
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
