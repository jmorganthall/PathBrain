// How much each front profile's tests vary: a shape around its dot, and a line of words for each.
// The shape is about single tests. "Could move" is about the dot, which rests on all of them.
import { useEffect, useMemo, useState } from "react";
import Box from "@mui/material/Box";
import ButtonBase from "@mui/material/ButtonBase";
import FormControlLabel from "@mui/material/FormControlLabel";
import Switch from "@mui/material/Switch";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { ResultsTable, TestSpread, TestSpreads } from "../api/types";
import { COLORS } from "../theme";

export interface TestVariation {
  data: TestSpreads | null;
  on: boolean;
  setOn: (on: boolean) => void;
  /** The ones to draw: none while switched off. */
  shown: TestSpread[];
}

const NONE: TestSpread[] = [];

/** Read again whenever the table is, so the shapes and the dots come from the same tests. */
export function useTestSpread(table: ResultsTable | null): TestVariation {
  const [data, setData] = useState<TestSpreads | null>(null);
  const [on, setOn] = useState(true);
  const fromPc = table?.source === "desktop";
  useEffect(() => {
    if (!fromPc) { setData(null); return; }
    let live = true;
    // The chart stands without its shapes, so a failed read keeps the last ones.
    api.testSpread().then((d) => { if (live) setData(d); }).catch(() => undefined);
    return () => { live = false; };
  }, [table, fromPc]);
  return useMemo(() => ({ data, on, setOn, shown: on && data ? data.rows : NONE }), [data, on]);
}

/** Every corner drawn, for a chart to make room for. */
export const shapeCorners = (spreads: TestSpread[]) => spreads.flatMap((s) => s.shape);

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
            fill={color} fillOpacity={on ? 0.16 : 0.03} stroke={color} strokeOpacity={on ? 0.9 : 0.3} strokeWidth={on ? 2 : 1} strokeLinejoin="round" />
        );
      })}
    </g>
  );
}

const range = (s: TestSpread) => (s.best_place === s.worst_place ? `Stays #${s.place}` : `#${s.best_place} to #${s.worst_place}`);

const COLUMNS = { display: "grid", gridTemplateColumns: { xs: "2.25rem minmax(0, 1fr) 4.5rem 6.5rem", sm: "2.5rem minmax(0, 1fr) 9rem 9rem" }, columnGap: 1, textAlign: "left", width: "100%", px: 1 } as const;

/** The front profiles in order, each a press that lights its shape. */
export function TestShapeList({ vary, lit, onPick }: { vary: TestVariation; lit: string | null; onPick: (fingerprint: string) => void }) {
  const { data, on, setOn } = vary;
  if (!data?.rows.length) return null;
  const first = data.rows[0];
  return (
    <Box sx={{ mt: 2 }}>
      <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", columnGap: 2 }}>
        <Typography variant="subtitle1" component="h3" sx={{ fontWeight: 600 }}>How much the top {data.rows.length} vary</Typography>
        <FormControlLabel control={<Switch checked={on} onChange={(e) => setOn(e.target.checked)} />} label="Show shapes" sx={{ mr: 0 }} />
      </Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5, maxWidth: "75ch" }}>
        {first.slow_test_place != null && `${first.name} is #1 on all its tests together, but one slow test of it looks like #${first.slow_test_place} of ${data.profiles}. `}
        Each shape covers {Math.round(data.kept_share * 100)}% of a profile&apos;s tests and leaves out the outliers. Press a name to light its shape, or hide the shapes to zoom in on the dots.
      </Typography>
      <Box sx={{ ...COLUMNS, typography: "caption", color: "text.secondary", pb: 0.5 }}>
        <span>Place</span><span>Profile</span><span>One slow test</span><span>Place could move</span>
      </Box>
      <Box component="ol" sx={{ m: 0, p: 0, listStyle: "none", fontVariantNumeric: "tabular-nums" }}>
        {data.rows.map((s) => {
          const picked = s.fingerprint === lit;
          return (
            <Box component="li" key={s.fingerprint}>
              <ButtonBase onClick={() => onPick(s.fingerprint)} aria-pressed={picked}
                sx={{ ...COLUMNS, py: 1, alignItems: "baseline", borderRadius: 1, typography: "body2", bgcolor: picked ? "action.selected" : undefined, "&:hover": { bgcolor: "action.hover" } }}>
                <Box component="span" sx={{ color: "text.secondary" }}>#{s.place}</Box>
                <Box component="span" sx={{ fontWeight: 600, overflowWrap: "anywhere" }}>{s.name}</Box>
                <span>{s.slow_test_place == null ? `${s.tests} tests, no shape` : `Like #${s.slow_test_place}`}</span>
                <span>{range(s)}</span>
              </ButtonBase>
            </Box>
          );
        })}
      </Box>
    </Box>
  );
}
