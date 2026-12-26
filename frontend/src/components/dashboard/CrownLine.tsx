// Who holds the crown and why, in one line, pointing to the table with the evidence.
import { Link as RouterLink } from "react-router-dom";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Link from "@mui/material/Link";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import EmojiEventsIcon from "@mui/icons-material/EmojiEvents";

import type { VerdictNow } from "../../api/types";
import { HelpTip } from "../Explain";

const WHY: Record<string, string> = {
  lab: "holds the crown. It won its back-to-back matches on the test PC.",
  lab_tie: "keeps the crown. Its matches on the test PC are too close to call.",
  lab_hold: "keeps the crown for now. The test PC hasn't run enough back-to-back matches to name a winner.",
  ring: "holds the crown. It won the overnight head-to-head matches.",
  pooled: "holds the crown until the first head-to-head matches are in.",
};

export default function CrownLine({ verdict, name }: { verdict: VerdictNow | null; name: string | null }) {
  if (!verdict) return null;
  const fp = verdict.fingerprint;
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2} alignItems={{ sm: "center" }}>
          <Stack direction="row" spacing={2} alignItems="flex-start" sx={{ flex: 1 }}>
            <EmojiEventsIcon sx={{ color: "warning.main" }} />
            <Typography variant="body1">
              {fp ? (
                <>
                  <Link component={RouterLink} to={`/profiles/${encodeURIComponent(fp)}`} color="inherit" sx={{ fontWeight: 700 }}>
                    {name ?? fp.slice(0, 8)}
                  </Link>{" "}
                  {verdict.source in WHY ? WHY[verdict.source] : "holds the crown."}
                </>
              ) : (
                "No profile holds the crown yet."
              )}
              <HelpTip title={verdict.detail} />
            </Typography>
          </Stack>
          <Button variant="outlined" size="small" component={RouterLink} to="/settings" sx={{ flexShrink: 0, alignSelf: { xs: "flex-start", sm: "center" } }}>
            Compare profiles
          </Button>
        </Stack>
      </CardContent>
    </Card>
  );
}
