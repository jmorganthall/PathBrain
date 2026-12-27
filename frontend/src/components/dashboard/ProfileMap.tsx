// Every profile a PC has measured, as one dot each: first paint across, largest paint up, so the
// fastest sit at the bottom left. The lines are SQM off. Press a dot (or pick a name) for its numbers.
// The paints are read off the scale that picks the winner, so the chart and the winner can't disagree.
import { useEffect, useMemo, useRef, useState } from "react";
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Link from "@mui/material/Link";
import MenuItem from "@mui/material/MenuItem";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router-dom";

import type { ResultsProfile, ResultsTable } from "../../api/types";
import { COLORS, SURFACE, TEXT } from "../../theme";
import { measured } from "../PageLoads";
import { shapeCorners, TestShapeList, TestShapes, useTestSpread } from "../TestShapes";
import { SqmOffChip } from "../SqmOff";
import { count, MEASURES, ROLE_COLOR, roleOf, say, unitOf, type Cast, type Role } from "./shared";

const MARGIN = { top: 16, right: 16, bottom: 40, left: 52 };
/** How near a press has to land to pick a dot, in px. A finger is not a mouse. */
const REACH = 36;

interface Dot { row: ResultsProfile; x: number; y: number; role: Role | null }

/** Round steps that give about `want` ticks between `lo` and `hi`. */
function ticks(lo: number, hi: number, want: number): number[] {
  const raw = (hi - lo) / want;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(v);
  return out;
}

function useWidth(): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const see = () => setWidth(el.clientWidth);
    see();
    const watch = new ResizeObserver(see);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  return [ref, width];
}

const ROLE_WORDS: Record<Role, string> = { best: "Best", firewall: "On your firewall", off: "SQM off" };

function Legend({ cast }: { cast: Cast }) {
  const roles = (["best", "firewall", "off"] as Role[]).filter((r) => cast[r] && !(r === "firewall" && (cast.firewall === cast.best || cast.firewall === cast.off)));
  const key = (color: string, text: string) => (
    <Box component="li" key={text} sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
      <Box component="span" aria-hidden sx={{ width: 10, height: 10, borderRadius: "50%", bgcolor: color }} />
      {text}
    </Box>
  );
  return (
    <Box component="ul" sx={{ m: 0, mt: 1, p: 0, listStyle: "none", display: "flex", flexWrap: "wrap", columnGap: 2, rowGap: 0.5, typography: "body2", color: "text.secondary" }}>
      {roles.map((r) => key(ROLE_COLOR[r], r === "best" && cast.best === cast.firewall ? "Best, on your firewall" : ROLE_WORDS[r]))}
      {key(COLORS.slate, "Every other profile")}
    </Box>
  );
}

function Detail({ row, role, table, cast }: { row: ResultsProfile; role: Role | null; table: ResultsTable; cast: Cast }) {
  const played = row.record.won + row.record.lost + row.record.unsettled;
  const measures = MEASURES.filter((m) => m.key !== "smoothness" || table.smoothness_label);
  return (
    <Box aria-live="polite" sx={{ mt: 2, pt: 2, borderTop: 1, borderColor: "divider" }}>
      <Box sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 1 }}>
        {row.is_sqm_off ? <SqmOffChip /> : (
          <Link component={RouterLink} to={`/profiles/${encodeURIComponent(row.fingerprint)}`} sx={{ fontWeight: 600, overflowWrap: "anywhere" }}>{row.name}</Link>
        )}
        {role && role !== "off" && (
          <Typography component="span" variant="body2" sx={{ color: ROLE_COLOR[role] }}>
            {role === "best" && cast.firewall === cast.best ? "Best, on your firewall" : ROLE_WORDS[role]}
          </Typography>
        )}
      </Box>
      <Box component="dl" sx={{ m: 0, mt: 1, display: "flex", flexWrap: "wrap", columnGap: 4, rowGap: 1, fontVariantNumeric: "tabular-nums" }}>
        {measures.map((m) => (
          <Box key={m.key}>
            <Typography component="dt" variant="body2" color="text.secondary">{m.key === "smoothness" ? table.smoothness_label : m.label}</Typography>
            <Typography component="dd" sx={{ m: 0, fontWeight: 600 }}>{say(measured(row, m.key, table), unitOf(m.key, table))}</Typography>
          </Box>
        ))}
        <Box>
          <Typography component="dt" variant="body2" color="text.secondary">Place</Typography>
          <Typography component="dd" sx={{ m: 0 }}>{row.on_scale ? `${row.on_scale.place}, from ${count(row.on_scale.pairs, "comparison")}` : "None yet"}</Typography>
        </Box>
        <Box>
          <Typography component="dt" variant="body2" color="text.secondary">Measured</Typography>
          <Typography component="dd" sx={{ m: 0 }}>{count(row.loads, "page load")} in {count(row.tests, "test")}</Typography>
        </Box>
        <Box>
          <Typography component="dt" variant="body2" color="text.secondary">Matches</Typography>
          <Typography component="dd" sx={{ m: 0 }}>
            {played ? `ahead in ${row.record.won}, behind in ${row.record.lost}${row.record.unsettled ? `, level in ${row.record.unsettled}` : ""}` : "None yet"}
          </Typography>
        </Box>
      </Box>
    </Box>
  );
}

export default function ProfileMap({ table, cast }: { table: ResultsTable; cast: Cast }) {
  const [frame, width] = useWidth();
  const [picked, setPicked] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const vary = useTestSpread(table);

  const rows = useMemo(() => table.rows.flatMap((r) => (r.on_scale ? [{ ...r, on_scale: r.on_scale }] : [])), [table]);
  const chosen = rows.find((r) => r.fingerprint === picked) ?? rows.find((r) => r.fingerprint === cast.best) ?? rows.find((r) => r.fingerprint === cast.firewall) ?? rows[0] ?? null;

  const height = Math.round(Math.min(440, Math.max(280, width * 0.56)));
  const plot = { w: Math.max(0, width - MARGIN.left - MARGIN.right), h: height - MARGIN.top - MARGIN.bottom };
  const scale = useMemo(() => {
    const corners = shapeCorners(vary.shown);
    const xs = [...rows.map((r) => r.on_scale.first_paint), ...corners.map((c) => c.fcp_ms)];
    const ys = [...rows.map((r) => r.on_scale.largest_paint), ...corners.map((c) => c.lcp_ms)];
    const span = (v: number[]) => {
      const lo = Math.min(...v), hi = Math.max(...v);
      const pad = Math.max((hi - lo) * 0.08, hi * 0.01, 1);
      return [lo - pad, hi + pad] as const;
    };
    return { x: span(xs), y: span(ys) };
  }, [rows, vary.shown]);
  if (!rows.length) return null;

  const px = (v: number) => MARGIN.left + ((v - scale.x[0]) / (scale.x[1] - scale.x[0])) * plot.w;
  const py = (v: number) => MARGIN.top + plot.h - ((v - scale.y[0]) / (scale.y[1] - scale.y[0])) * plot.h;
  const dots: Dot[] = rows.map((row) => ({ row, x: px(row.on_scale.first_paint), y: py(row.on_scale.largest_paint), role: roleOf(row.fingerprint, cast) }));
  // The three the page points at are drawn last, so no other dot covers them.
  const drawn = [...dots].sort((a, b) => Number(!!a.role) - Number(!!b.role));
  const off = dots.find((d) => d.role === "off");

  const nearest = (e: React.PointerEvent<SVGSVGElement>): string | null => {
    const box = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - box.left, y = e.clientY - box.top;
    let best: Dot | null = null, dist = REACH;
    for (const d of dots) {
      const far = Math.hypot(d.x - x, d.y - y) - (d.role ? 4 : 0); // a tie goes to a named dot
      if (far < dist) [best, dist] = [d, far];
    }
    return best?.row.fingerprint ?? null;
  };

  const radius = (d: Dot) => (d.role ? 7 : 4.5 + Math.min(2.5, Math.sqrt(d.row.tests) * 0.5));
  const label = (d: Dot) => (d.role === "off" ? "SQM off" : d.row.name);

  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", columnGap: 2, rowGap: 1.5 }}>
          <Box sx={{ minWidth: 0, flex: "1 1 280px" }}>
            <Typography variant="h6" component="h2">Every profile your PCs have measured</Typography>
            <Typography variant="body2" color="text.secondary">
              {count(rows.length, "profile")}, last {count(table.days, "day")}. Down and to the left is faster.
              {off ? " The lines mark SQM off." : ""}
            </Typography>
          </Box>
          <TextField select size="small" label="Show a profile" value={chosen?.fingerprint ?? ""} onChange={(e) => setPicked(e.target.value)} sx={{ minWidth: 200, flex: { xs: "1 1 100%", sm: "0 0 auto" } }}>
            {[...rows].sort((a, b) => Number(b.is_sqm_off) - Number(a.is_sqm_off) || a.name.localeCompare(b.name)).map((r) => (
              <MenuItem key={r.fingerprint} value={r.fingerprint}>{r.is_sqm_off ? "SQM off" : r.name}</MenuItem>
            ))}
          </TextField>
        </Box>

        <Box ref={frame} sx={{ mt: 2, width: "100%" }}>
          {width > 0 && (
            <svg width={width} height={height} role="img" style={{ display: "block", touchAction: "manipulation", cursor: hover ? "pointer" : "default" }}
              aria-label={`A chart of ${rows.length} profiles by first paint and largest paint. The menu above lists them.`}
              onPointerMove={(e) => e.pointerType === "mouse" && setHover(nearest(e))} onPointerLeave={() => setHover(null)}
              onPointerDown={(e) => { const fp = nearest(e); if (fp) setPicked(fp); }}>
              {ticks(scale.y[0], scale.y[1], plot.h > 300 ? 5 : 4).map((v) => (
                <g key={`y${v}`}>
                  <line x1={MARGIN.left} x2={MARGIN.left + plot.w} y1={py(v)} y2={py(v)} stroke={TEXT.primary} strokeOpacity={0.08} />
                  <text x={MARGIN.left - 8} y={py(v)} dy="0.32em" textAnchor="end" fontSize={12} fill={TEXT.secondary} style={{ fontVariantNumeric: "tabular-nums" }}>{Math.round(v).toLocaleString()}</text>
                </g>
              ))}
              {ticks(scale.x[0], scale.x[1], plot.w > 520 ? 6 : 4).map((v) => (
                <g key={`x${v}`}>
                  <line y1={MARGIN.top} y2={MARGIN.top + plot.h} x1={px(v)} x2={px(v)} stroke={TEXT.primary} strokeOpacity={0.08} />
                  <text x={px(v)} y={MARGIN.top + plot.h + 16} textAnchor="middle" fontSize={12} fill={TEXT.secondary} style={{ fontVariantNumeric: "tabular-nums" }}>{Math.round(v).toLocaleString()}</text>
                </g>
              ))}
              <text x={MARGIN.left + plot.w} y={height - 6} textAnchor="end" fontSize={12} fill={TEXT.secondary}>First paint (FCP), ms</text>
              <text x={8} y={MARGIN.top - 4} fontSize={12} fill={TEXT.secondary}>Largest paint (LCP), ms</text>

              {off && (
                <g stroke={ROLE_COLOR.off} strokeOpacity={0.55} strokeDasharray="4 4">
                  <line x1={off.x} x2={off.x} y1={MARGIN.top} y2={MARGIN.top + plot.h} />
                  <line x1={MARGIN.left} x2={MARGIN.left + plot.w} y1={off.y} y2={off.y} />
                </g>
              )}

              <TestShapes spreads={vary.shown} px={px} py={py} lit={chosen?.fingerprint ?? null} best={cast.best} />

              {drawn.map((d) => {
                const on = d.row.fingerprint === chosen?.fingerprint;
                const lit = on || d.row.fingerprint === hover;
                return (
                  <g key={d.row.fingerprint}>
                    {lit && <circle cx={d.x} cy={d.y} r={radius(d) + 5} fill="none" stroke={TEXT.primary} strokeWidth={on ? 2 : 1} strokeOpacity={on ? 1 : 0.6} />}
                    <circle cx={d.x} cy={d.y} r={radius(d)} fill={d.role ? ROLE_COLOR[d.role] : COLORS.slate} fillOpacity={d.role ? 1 : 0.75}
                      stroke={SURFACE.paper} strokeWidth={d.role ? 2 : 1} />
                  </g>
                );
              })}
              {/* Names for the dots the page points at, and for the one picked. */}
              {drawn.filter((d) => d.role || d.row.fingerprint === chosen?.fingerprint).map((d) => {
                const left = d.x > MARGIN.left + plot.w * 0.6;
                return (
                  <text key={d.row.fingerprint} x={d.x + (left ? -1 : 1) * (radius(d) + (d.row.fingerprint === chosen?.fingerprint ? 11 : 6))} y={d.y} dy="0.32em" textAnchor={left ? "end" : "start"} fontSize={13} fontWeight={600}
                    fill={d.role ? ROLE_COLOR[d.role] : TEXT.primary} stroke={SURFACE.paper} strokeWidth={4} paintOrder="stroke" strokeLinejoin="round" style={{ pointerEvents: "none" }}>
                    {label(d)}
                  </text>
                );
              })}
            </svg>
          )}
        </Box>
        <Legend cast={cast} />
        {chosen && <Detail row={chosen} role={roleOf(chosen.fingerprint, cast)} table={table} cast={cast} />}
        <TestShapeList vary={vary} lit={chosen?.fingerprint ?? null} onPick={setPicked} />
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
          Corrected for the hour each profile was tested in, from the same back-to-back tests that pick the winner.{" "}
          <Link component={RouterLink} to="/settings">Open the table</Link>
        </Typography>
      </CardContent>
    </Card>
  );
}
