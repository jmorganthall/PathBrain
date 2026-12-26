import Alert from "@mui/material/Alert";
import Link from "@mui/material/Link";
import { Link as RouterLink } from "react-router-dom";

/** Said above any ranking of NAS scores once the PC decides the crown (`usePcDecides`). */
export default function RetiredScoresNotice() {
  return (
    <Alert severity="info" sx={{ mb: 2 }}>
      These are old scores, measured by the NAS. They no longer decide the winner: your PC&apos;s head-to-head tests do.
      They only suggest which profiles your PC tests first. See who is next, and why, under &ldquo;Who would fight
      next&rdquo; on{" "}
      <Link component={RouterLink} to="/duels">
        Duels
      </Link>
      .
    </Alert>
  );
}
