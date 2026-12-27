// How much each front profile's tests vary: a shape around its dot, and a line of words for each.
// The shape is about single tests; "could place" is about the dot, which rests on all of them.
import Box from "@mui/material/Box";
import ButtonBase from "@mui/material/ButtonBase";
import Typography from "@mui/material/Typography";

import type { TestSpread } from "../api/types";
import { COLORS } from "../theme";

/** The shapes, for inside a chart's svg and under its dots. `px` and `py` turn ms into the chart's own places. */
export function TestShapes({ spreads, px, py, lit, best }: {
  spreads: TestSpread[];
  px: (fcp: number) => number;
  py: (lcp: number) => number;
  /** The one profile picked out. The others stay faint. */
  lit: string | null;
  best: string | null;
}) {
  // The picked one last, so no other covers it.
  const drawn = spreads.filter((s) => s.shape.length > 2).sort((a, b) => Number(a.fingerprint === lit) - Number(b.fingerprint === lit));
  return (
    <g style={{ pointerEvents: "none" }}>
      {drawn.map((s) => {
        const on = s.fingerprint === lit;
        const color = s.fingerprint === best ? COLORS.accent : on ? COLORS.ink : COLORS.slate;
        return (
          <polygon key={s.fingerprint} points={s.shape.map((c) => `${px(c.fcp_ms)},${py(c.lcp_ms)}`).join(" ")}
            fill={color} fillOpacity={on ? 0.18 : 0.04} stroke={color} strokeOpacity={on ? 0.9 : 0.35} strokeWidth={on ? 2 : 1} strokeLinejoin="round" />
        );
      })}
    </g>
  );
}

const places = (s: TestSpread) => (s.best_place === s.worst_place ? `#${s.place}` : `#${s.best_place} to #${s.worst_place}`);

/** The front profiles in order, each a press that lights its shape. */
export function TestShapeList({ spreads, nameOf, lit, onPick, keptShare }: {
  spreads: TestSpread[];
  nameOf: (fingerprint: string) => string;
  lit: string | null;
  onPick: (fingerprint: string) => void;
  keptShare: number;
}) {
  if (!spreads.length) return null;
  const lines = { display: "grid", gridTemplateColumns: { xs: "2.25rem 1fr", sm: "2.25rem minmax(9rem, 1fr) 1.2fr 1fr" }, columnGap: 1, textAlign: "left", width: "100%" } as const;
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="subtitle2" component="h3">How much the top {spreads.length} vary</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        A shape covers {Math.round(keptShare * 100)}% of a profile's tests, with the outliers left out. Press a name to light its shape.
      </Typography>
      <Box component="ol" sx={{ m: 0, p: 0, listStyle: "none", fontVariantNumeric: "tabular-nums" }}>
        {spreads.map((s) => {
          const on = s.fingerprint === lit;
          return (
            <Box component="li" key={s.fingerprint}>
              <ButtonBase onClick={() => onPick(s.fingerprint)} aria-pressed={on}
                sx={{ ...lines, px: 1, py: 1, borderRadius: 1, bgcolor: on ? "action.selected" : undefined, "&:hover": { bgcolor: "action.hover" } }}>
                <Typography component="span" variant="body2" color="text.secondary">#{s.place}</Typography>
                <Typography component="span" variant="body2" sx={{ fontWeight: 600, overflowWrap: "anywhere" }}>{nameOf(s.fingerprint)}</Typography>
                <Typography component="span" variant="body2" sx={{ gridColumn: { xs: 2, sm: "auto" } }}>
                  {s.slow_test_place == null ? `${s.tests} tests, too few for a shape` : `A slow test looks like #${s.slow_test_place}`}
                </Typography>
                <Typography component="span" variant="body2" color="text.secondary" sx={{ gridColumn: { xs: 2, sm: "auto" } }}>
                  More tests could put it {places(s)}
                </Typography>
              </ButtonBase>
            </Box>
          );
        })}
      </Box>
    </Box>
  );
}
