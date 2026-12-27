import {
  CartesianGrid,
  Cell,
  Customized,
  LabelList,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { useTheme } from "@mui/material/styles";
import Box from "@mui/material/Box";
import Typography from "@mui/material/Typography";

import type { MetricThreshold, SettingsProfile } from "../api/types";
import type { FieldDef } from "../utils/profileFields";
import { fmtFieldValue } from "../utils/profileFields";
import { SQM_OFF_COLOR } from "./SqmOff";
import { shapeCorners, TestShapeList, TestShapes, type TestVariation } from "./TestShapes";

/** Whole numbers for ms-sized values, two decimals for small ones. */
const roundTick = (v: number) => String(Math.abs(v) >= 100 ? Math.round(v) : Number(v.toFixed(2)));

// A scatter of profiles over any two numeric fields. When both axes are
// higher-is-better the top-right corner is "best" (the default Speed × Smoothness
// view); for lower-is-better fields the per-axis "↑/↓ better" hints make the good
// direction explicit. The crowned "best" profile is ringed so it's locatable in any
// projection. Confident profiles are coloured; limited-data ones are greyed.
interface Point {
  x: number;
  y: number;
  zRaw: number | null; // the third field's value → drives dot opacity (+ tooltip)
  // `name` is the profile's call sign ("Speedy Sloth"), `label` the technical settings
  // summary. The tooltip leads with the name — a wall of near-identical "880Mbit q7313 t3
  // i60 ecn" strings doesn't identify which dot you're hovering.
  name?: string;
  label: string;
  fingerprint: string;
  iterations: number;
  confident: boolean;
  isBest: boolean;
  isCoLeader: boolean; // statistically tied with the crown → dashed ring
  isActive: boolean; // currently live on the firewall → drawn as a triangle
  isBaseline: boolean; // the SQM-off baseline → drawn in fuchsia
}

/** What recharts hands a custom layer for one axis: ms to the chart's own place. */
type AxisMap = Record<string, { scale: (v: number) => number }>;

function median(xs: number[]): number {
  if (!xs.length) return 0;
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function QuadrantTooltip({
  active,
  payload,
  xField,
  yField,
  sizeField,
  counted,
}: {
  active?: boolean;
  payload?: Array<{ payload: Point }>;
  xField: FieldDef;
  yField: FieldDef;
  sizeField?: FieldDef | null;
  counted: string;
}) {
  if (!active || !payload || !payload.length) return null;
  const p = payload[0].payload;
  return (
    <Box
      sx={{
        bgcolor: "background.paper",
        border: 1,
        borderColor: "divider",
        borderRadius: 1,
        p: 1,
        // Bounded so a long settings summary can't run off the side of a phone screen.
        maxWidth: 300,
      }}
    >
      <Typography variant="caption" sx={{ display: "block", fontWeight: 700, overflowWrap: "anywhere" }}>
        {p.name || p.label}
        {p.isBest ? " · winner" : ""}
        {p.isCoLeader && !p.isBest ? " · tied with pooled #1" : ""}
        {p.isActive ? " · active" : ""}
        {p.isBaseline ? " · SQM off" : ""}
      </Typography>
      {p.name && (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: "block", overflowWrap: "anywhere", opacity: 0.8 }}
        >
          {p.label}
        </Typography>
      )}
      <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
        {yField.label} {fmtFieldValue(p.y, yField.unit)} · {xField.label} {fmtFieldValue(p.x, xField.unit)}
      </Typography>
      {sizeField && sizeField.key !== xField.key && sizeField.key !== yField.key && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
          {sizeField.label} {p.zRaw == null ? "—" : fmtFieldValue(p.zRaw, sizeField.unit)} (opacity)
        </Typography>
      )}
      <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
        {p.iterations.toLocaleString()} {counted}{p.iterations === 1 ? "" : "s"}{p.confident ? "" : " — limited data"}
      </Typography>
    </Box>
  );
}

function arrow(higher: boolean) {
  return higher ? "↑ better" : "↓ better";
}

// True when every plotted profile already sits on the "good" side of the metric's
// scoring "best" threshold — so the score saturates (all ~100) and the raw spread the
// user sees on this axis carries no signal about the crown. Only meaningful for axes that
// are scored metrics (have a threshold); non-metric axes return false.
function axisSaturated(field: FieldDef, values: number[], th?: MetricThreshold): boolean {
  if (!th || !values.length) return false;
  return field.higherIsBetter
    ? values.every((v) => v >= th.best)
    : values.every((v) => v <= th.best);
}

export default function ProfileQuadrant({
  profiles,
  xField,
  yField,
  shadeField,
  bestFingerprint,
  currentFingerprint,
  coLeaders,
  testing,
  thresholds,
  counted = "iteration",
  onSelect,
  vary = null,
  lit = null,
}: {
  profiles: SettingsProfile[];
  xField: FieldDef;
  yField: FieldDef;
  shadeField?: FieldDef | null;
  bestFingerprint: string | null;
  currentFingerprint?: string | null;
  // Profiles statistically tied with the crown (the response's co_leaders): drawn with a
  // dashed ring so the tie reads as a GROUP — one anointed dot over a field the noise
  // can't actually separate misleads about how settled the verdict is.
  coLeaders?: string[];
  /** A test has the firewall on another profile for now. */
  testing?: boolean;
  // Per-metric effective scoring thresholds (keyed by metric key), for the saturated-axis
  // warning. Omitted → no warning shown.
  thresholds?: Record<string, MetricThreshold>;
  // What `iterations` counts here, in the singular.
  counted?: string;
  // Called with a profile's fingerprint when its dot is clicked (for the select-and-act
  // panel). Omitted → dots aren't clickable.
  onSelect?: (fingerprint: string) => void;
  /** How much the front profiles' tests vary, when the axes are FCP across and LCP up. */
  vary?: TestVariation | null;
  /** The profile picked, whose shape is lit. null: the winner's. */
  lit?: string | null;
}) {
  const theme = useTheme();
  // The third dimension drives dot OPACITY (better = fully opaque, worse fades out) —
  // only when it's a distinct field from the two plotted axes (otherwise it'd just
  // restate an axis). Opacity reads with any number of points, unlike bubble size.
  const shadeOn =
    shadeField != null && shadeField.key !== xField.key && shadeField.key !== yField.key;
  const coLeaderSet = new Set(coLeaders ?? []);
  const points: Point[] = profiles
    .map((p) => ({ p, x: xField.get(p), y: yField.get(p) }))
    .filter((r): r is { p: SettingsProfile; x: number; y: number } => r.x != null && r.y != null)
    .map(({ p, x, y }) => ({
      x,
      y,
      zRaw: shadeOn ? shadeField!.get(p) ?? null : null,
      name: p.name,
      label: p.label,
      fingerprint: p.fingerprint,
      iterations: p.iterations,
      confident: p.confident,
      isBest: p.fingerprint === bestFingerprint,
      isCoLeader: coLeaderSet.has(p.fingerprint),
      isActive: currentFingerprint != null && p.fingerprint === currentFingerprint,
      isBaseline: !!p.is_sqm_off,
    }));

  if (points.length < 2) {
    return (
      <Typography variant="caption" color="text.secondary">
        Need at least two profiles with both “{xField.label}” and “{yField.label}” to plot the quadrant.
      </Typography>
    );
  }

  // The live profile is drawn separately as a triangle; everyone else as circles.
  const active = points.filter((p) => p.isActive);
  const off = points.filter((p) => p.isBaseline && !p.isActive);
  const confident = points.filter((p) => p.confident && !p.isActive && !p.isBaseline);
  const limited = points.filter((p) => !p.confident && !p.isActive && !p.isBaseline);
  const xMid = median(points.map((p) => p.x));
  const yMid = median(points.map((p) => p.y));
  const greyColor = theme.palette.text.disabled;
  const goodColor = theme.palette.success.main;
  const bestColor = theme.palette.warning.main;
  // The unshaped "SQM off" baseline — the honest floor every shaped profile is measured
  // against — is always drawn in fuchsia so it's instantly locatable, whatever its score.
  const baselineColor = SQM_OFF_COLOR;
  const bothHigher = xField.higherIsBetter && yField.higherIsBetter;

  // Baseline takes precedence so it's always fuchsia; the crown still gets its ring (stroke).
  const cellColor = (p: Point) =>
    p.isBaseline ? baselineColor : p.isBest ? bestColor : p.confident ? goodColor : greyColor;

  // recharts hands the clicked entry (sometimes wrapped in `.payload`) to onClick.
  const handleDotClick = (d: unknown) => {
    if (!onSelect) return;
    const node = d as { fingerprint?: string; payload?: { fingerprint?: string } };
    const fp = node?.fingerprint ?? node?.payload?.fingerprint;
    if (fp) onSelect(fp);
  };
  const dotCursor = onSelect ? "pointer" : undefined;

  // Flag any axis whose every value already clears the scoring "best" threshold: the
  // score is pinned at ~100 there, so the visible spread is perceptually meaningless and
  // the crown is *not* decided on this axis (a common surprise when the network is fast
  // enough to bottom out FCP/load_event). The shade axis can saturate the same way.
  const xSat = axisSaturated(xField, points.map((p) => p.x), thresholds?.[xField.key]);
  const ySat = axisSaturated(yField, points.map((p) => p.y), thresholds?.[yField.key]);
  const shadeSat =
    shadeOn &&
    axisSaturated(
      shadeField!,
      points.map((p) => p.zRaw).filter((v): v is number => v != null),
      thresholds?.[shadeField!.key],
    );
  const saturated: string[] = [];
  if (xSat) saturated.push(`X · ${xField.label}`);
  if (ySat) saturated.push(`Y · ${yField.label}`);
  if (shadeSat) saturated.push(`Shade · ${shadeField!.label}`);

  // Opacity encodes the third field: best on it = fully opaque, worst fades to 15%.
  // We spread by **rank** (percentile), not raw value, so a tight cluster of scores
  // (e.g. 85–88) still separates clearly instead of all looking near-opaque — and one
  // low outlier doesn't squash everyone else. Honours the field's "better" direction;
  // the crowned dot is always full opacity.
  const MIN_OPACITY = 0.15;
  const shadeVals = points.map((p) => p.zRaw).filter((v): v is number => v != null);
  const sorted = [...shadeVals].sort((a, b) => a - b);
  const n = sorted.length;
  // value → averaged 0..1 rank fraction (ties share a rank).
  const fracByVal = new Map<number, number>();
  for (let i = 0; i < n; ) {
    let j = i;
    while (j < n && sorted[j] === sorted[i]) j++;
    fracByVal.set(sorted[i], n > 1 ? (i + j - 1) / 2 / (n - 1) : 1);
    i = j;
  }
  const opacityOf = (p: Point): number => {
    if (!shadeOn || p.isBest || p.isActive || p.isBaseline) return 1; // always show best + active + baseline clearly
    if (p.zRaw == null) return MIN_OPACITY; // no value on the third axis → faint
    if (n <= 1) return 1; // nothing to rank against
    const frac = fracByVal.get(p.zRaw) ?? 0; // 0 = lowest rank, 1 = highest
    const good = shadeField!.higherIsBetter ? frac : 1 - frac;
    return MIN_OPACITY + (1 - MIN_OPACITY) * good;
  };

  const crowned = points.some((p) => p.isBest);
  const corners = shapeCorners(vary?.shown ?? []);
  const wide = (own: number[], more: number[]): [number, number] => [Math.min(...own, ...more), Math.max(...own, ...more)];
  const xRange = wide(points.map((p) => p.x), corners.map((c) => c.fcp_ms));
  const yRange = wide(points.map((p) => p.y), corners.map((c) => c.lcp_ms));
  const litNow = lit ?? bestFingerprint;
  const thin = points.some((p) => !p.confident);
  return (
    <Box>
      {saturated.length > 0 && (
        <Box
          sx={{
            mb: 1,
            px: 1,
            py: 1,
            borderRadius: 1,
            bgcolor: "warning.dark",
            color: "warning.contrastText",
            display: "flex",
            alignItems: "flex-start",
            gap: 1,
          }}
        >
          <Typography variant="caption" component="span" sx={{ fontWeight: 700 }}>
            ⚠ Saturated {saturated.length > 1 ? "axes" : "axis"}: {saturated.join(", ")}
          </Typography>
          <Typography variant="caption" component="span" sx={{ opacity: 0.9 }}>
            — every profile is already past “best”, so the score pins at ~100 here and this
            axis carries no signal about the crown. Pick a metric with spread to see what
            actually separates the profiles.
          </Typography>
        </Box>
      )}
      <Box sx={{ width: "100%", height: 360 }}>
        <ResponsiveContainer>
          <ScatterChart margin={{ top: 16, right: 24, bottom: 36, left: 12 }}>
            <CartesianGrid strokeDasharray="3 3" stroke={theme.palette.divider} />
            <XAxis
              type="number"
              dataKey="x"
              name={xField.label}
              domain={xRange}
              tickFormatter={roundTick}
              tick={{ fill: theme.palette.text.secondary, fontSize: 12 }}
              label={{
                value: `${xField.label} (${arrow(xField.higherIsBetter)})`,
                position: "insideBottom",
                offset: -18,
                fill: theme.palette.text.secondary,
                fontSize: 12,
              }}
            />
            <YAxis
              type="number"
              dataKey="y"
              name={yField.label}
              domain={yRange}
              tickFormatter={roundTick}
              tick={{ fill: theme.palette.text.secondary, fontSize: 12 }}
              label={{
                value: `${yField.label} (${arrow(yField.higherIsBetter)})`,
                angle: -90,
                position: "insideLeft",
                fill: theme.palette.text.secondary,
                fontSize: 12,
                style: { textAnchor: "middle" },
              }}
            />
            {vary && (
              <Customized
                component={({ xAxisMap, yAxisMap }: { xAxisMap?: AxisMap; yAxisMap?: AxisMap }) => {
                  const x = xAxisMap && Object.values(xAxisMap)[0], y = yAxisMap && Object.values(yAxisMap)[0];
                  return x && y ? <TestShapes spreads={vary.shown} px={x.scale} py={y.scale} lit={litNow} best={bestFingerprint} /> : null;
                }}
              />
            )}
            {/* Uniform dot size — the third field is encoded as opacity, not size. */}
            <ZAxis range={[90, 90]} />
            <ReferenceLine x={xMid} stroke={theme.palette.divider} />
            <ReferenceLine y={yMid} stroke={theme.palette.divider} />
            <Tooltip
              content={<QuadrantTooltip xField={xField} yField={yField} sizeField={shadeField} counted={counted} />}
              cursor={{ strokeDasharray: "3 3" }}
            />
            <Scatter name="Confident" data={confident} fill={goodColor} onClick={handleDotClick} cursor={dotCursor}>
              {confident.map((p) => (
                <Cell
                  key={p.fingerprint}
                  fill={cellColor(p)}
                  fillOpacity={opacityOf(p)}
                  stroke={
                    p.isBest
                      ? theme.palette.warning.light
                      : p.isBaseline
                        ? baselineColor
                        : p.isCoLeader
                          ? theme.palette.warning.light
                          : undefined
                  }
                  strokeWidth={p.isBest || p.isBaseline ? 3 : p.isCoLeader ? 2 : 0}
                  strokeDasharray={p.isCoLeader && !p.isBest && !p.isBaseline ? "3 3" : undefined}
                />
              ))}
            </Scatter>
            <Scatter name="Limited data" data={limited} fill={greyColor} onClick={handleDotClick} cursor={dotCursor}>
              {limited.map((p) => (
                <Cell
                  key={p.fingerprint}
                  fill={cellColor(p)}
                  fillOpacity={opacityOf(p)}
                  stroke={p.isBaseline ? baselineColor : undefined}
                  strokeWidth={p.isBaseline ? 3 : 0}
                />
              ))}
            </Scatter>
            {/* SQM off: its own shape and its name beside it, so it never rests on color alone. */}
            <Scatter name="SQM off" data={off} shape="diamond" fill={baselineColor} onClick={handleDotClick} cursor={dotCursor}>
              {off.map((p) => (
                <Cell key={p.fingerprint} stroke={p.isBest ? theme.palette.warning.light : theme.palette.common.white} strokeWidth={p.isBest ? 3 : 1.5} />
              ))}
              <LabelList
                valueAccessor={() => "SQM off"}
                content={({ viewBox }) => {
                  const { x = 0, y = 0, width = 0, height = 0 } = viewBox as { x?: number; y?: number; width?: number; height?: number };
                  // Toward the middle of the chart, so the name is never cut off at an edge.
                  const left = x > 200;
                  return (
                    <text x={left ? x - 8 : x + width + 8} y={y + height / 2} dy="0.35em" textAnchor={left ? "end" : "start"} fill={baselineColor} fontSize={12} fontWeight={700}>
                      SQM off
                    </text>
                  );
                }}
              />
            </Scatter>
            {/* The live-on-the-firewall profile: a triangle so it stands out among the
                circles, regardless of its position/score. Drawn last (on top). */}
            <Scatter name="Active" data={active} shape="triangle" fill={goodColor} onClick={handleDotClick} cursor={dotCursor}>
              {active.map((p) => (
                <Cell
                  key={p.fingerprint}
                  fill={cellColor(p)}
                  fillOpacity={1}
                  stroke={theme.palette.common.white}
                  strokeWidth={1.5}
                />
              ))}
            </Scatter>
          </ScatterChart>
        </ResponsiveContainer>
      </Box>
      <Typography variant="caption" color="text.secondary">
        {bothHigher ? (
          <>
            Top-right is best: <b>high {xField.label} and high {yField.label}</b>. {crowned && <>The <b style={{ color: bestColor }}>ringed</b> dot is the winner{thin ? "; grey dots don’t yet have enough iterations to trust" : ""}.</>}
          </>
        ) : (
          <>
            Each axis is labelled with its “better” direction. {crowned && <>The <b style={{ color: bestColor }}>ringed</b> dot is the winner{thin ? "; grey dots are limited-data profiles" : ""}.</>}
          </>
        )}
        {points.some((p) => p.isCoLeader && !p.isBest) ? (
          <>
            {" "}Dots with a <b style={{ color: bestColor }}>dashed ring</b> are statistically
            tied with the crown — the lead is inside run-to-run noise.
          </>
        ) : null}
        {shadeOn ? <> Opacity = <b>{shadeField!.label}</b> (brighter = better; faded = worse).</> : null}
        {active.length > 0 ? <> The <b>▲ triangle</b> is the profile on the firewall now{testing ? ", there for a test" : ""}.</> : null}
        {points.some((p) => p.isBaseline) ? (
          <> The <b style={{ color: baselineColor }}>pink ◆ diamond</b> is SQM off.</>
        ) : null}
        {onSelect ? <> <b>Click a dot</b> to apply that profile or view its run history.</> : null}
      </Typography>
      {vary && <TestShapeList vary={vary} lit={litNow} onPick={(fp) => onSelect?.(fp)} />}
    </Box>
  );
}
