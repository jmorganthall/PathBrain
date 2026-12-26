import Alert from "@mui/material/Alert";
import Link from "@mui/material/Link";
import { Link as RouterLink } from "react-router-dom";

import type { FrozenKind } from "../api/types";
import { useFrozen } from "../hooks/useFrozen";

/** What a frozen page says about itself. With `kinds`, it names those tools and shows only
 *  while one is frozen; without, the page has no engine of its own and is only set aside. */
export default function FrozenNotice({ kinds }: { kinds?: FrozenKind[] }) {
  const { tools } = useFrozen();
  if (!kinds) {
    return (
      <Alert severity="info" sx={{ mb: 2 }}>
        Frozen: this page is set aside while PathBrain focuses on the head-to-head duels. Past results stay readable.
      </Alert>
    );
  }
  const off = tools.filter((t) => t.frozen && kinds.includes(t.kind));
  if (off.length === 0) return null;
  return (
    <Alert severity="info" sx={{ mb: 2 }}>
      Frozen: {off.map((t) => t.label).join(", ")}. No new sessions start, and past results stay readable. Turn{" "}
      {off.length === 1 ? "it" : "one"} back on under Frozen tools in{" "}
      <Link component={RouterLink} to="/config">
        Configuration
      </Link>
      .
    </Alert>
  );
}
