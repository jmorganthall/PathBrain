// SQM off against the shaped profiles: one color and one label, wherever a profile is listed.
import Chip from "@mui/material/Chip";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";

import { COLORS, TEXT } from "../theme";

export const SQM_OFF_COLOR = COLORS.magenta;

export function SqmOffChip() {
  return (
    <Tooltip title="Shaping switched off. Every other profile is compared with this one.">
      <Chip size="small" label="SQM off" sx={{ height: 22, bgcolor: SQM_OFF_COLOR, color: TEXT.onFill, fontWeight: 700 }} />
    </Tooltip>
  );
}

/** A pooled median beside SQM off's, as an arrow and a percent. Kept gray: the pooled record
 *  mixes good and bad days, so this has not been checked against noise. */
export function PooledVsOff({ value, off, higherIsBetter }: { value: number | null; off: number | null; higherIsBetter: boolean }) {
  if (value == null || !off) return null;
  const pct = (100 * (value - off)) / Math.abs(off);
  const same = Math.abs(pct) < 0.5;
  const better = pct > 0 === higherIsBetter;
  return (
    <Tooltip title="Against SQM off, over all runs. Not checked for noise or for slow days; the page-load columns are.">
      <Typography variant="caption" color="text.secondary" component="div" sx={{ lineHeight: 1.35, whiteSpace: "nowrap" }}>
        {same ? "same as off" : `${better ? "▲" : "▼"} ${Math.abs(pct).toFixed(0)}% ${better ? "better" : "worse"}`}
      </Typography>
    </Tooltip>
  );
}
