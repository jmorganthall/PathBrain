// Every page load the test PC recorded, per site and profile. The winner is judged on medians;
// this shows what they came from: the spread, the odd loads, and what was left out and why.
import { useEffect, useState } from "react";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { LabLoads, LabSiteSpread } from "../api/types";
import { COLORS, SURFACE } from "../theme";
import { fmtDateTime } from "../utils/format";
import { FoldCard } from "./Explain";

const DAYS = 7;
/** Profiles shown before "Show all": the ones with the most loads. */
const FIRST_PROFILES = 4;

const words = (metric: string) => metric.charAt(0).toUpperCase() + metric.slice(1).replace(/_/g, " ");

function fmt(v: number | null, unit: LabLoads["unit"]): string {
  if (v == null) return "—";
  if (unit === "ms") return `${Math.round(v).toLocaleString()} ms`;
  return unit === "score" ? v.toFixed(3) : v.toFixed(1).replace(/\.0$/, "");
}

/** One dot per load on the site's shared scale; the bar is the median, a diamond an outlier. */
function Strip({ row, max, unit }: { row: LabSiteSpread; max: number; unit: LabLoads["unit"] }) {
  const left = (v: number) => `${max > 0 ? (v / max) * 100 : 0}%`;
  return (
    <Box sx={{ position: "relative", height: 24, minWidth: 160, mx: 1 }}>
      <Box sx={{ position: "absolute", top: 12, left: 0, right: 0, height: "1px", bgcolor: "divider" }} />
      {row.median != null && (
        <Box sx={{ position: "absolute", left: left(row.median), top: 3, width: 2, height: 18, ml: "-1px", bgcolor: COLORS.ink }} />
      )}
      {row.loads.map((x, i) => (
        <Tooltip key={i} title={`${fmt(x.value, unit)}${x.outlier ? ", an outlier" : ""}${x.forced ? ", forced test" : ""} · ${fmtDateTime(x.at)} · run #${x.run_id}`}>
          <Box sx={{ position: "absolute", left: left(x.value), top: 0, width: 16, height: 24, ml: "-8px", display: "grid", placeItems: "center" }}>
            <Box
              sx={{
                width: 9,
                height: 9,
                bgcolor: x.outlier ? COLORS.amber : COLORS.accent,
                opacity: x.outlier ? 1 : 0.75,
                borderRadius: x.outlier ? 0 : "50%",
                transform: x.outlier ? "rotate(45deg)" : "none",
                boxShadow: `0 0 0 1px ${SURFACE.paper}`,
              }}
            />
          </Box>
        </Tooltip>
      ))}
    </Box>
  );
}

/** Re-read whenever `version` changes: new loads arrived, or their test finished. */
export default function LabLoadsCard({ version }: { version: string }) {
  const [metric, setMetric] = useState<string | null>(null); // null: the server's default
  const [data, setData] = useState<LabLoads | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [all, setAll] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .labLoads(DAYS, metric)
      .then((d) => {
        if (!live) return;
        setData(d);
        setError(null);
      })
      .catch((e: unknown) => {
        if (live) setError(e instanceof Error ? e.message : "Couldn't read the page loads");
      });
    return () => {
      live = false;
    };
  }, [metric, version]);

  const rows = data?.rows ?? [];
  const perProfile = new Map<string, number>();
  for (const r of rows) perProfile.set(r.fingerprint, (perProfile.get(r.fingerprint) ?? 0) + r.loads.length);
  const ranked = [...perProfile.keys()].sort((a, b) => (perProfile.get(b) ?? 0) - (perProfile.get(a) ?? 0));
  const shown = new Set(all ? ranked : ranked.slice(0, FIRST_PROFILES));
  const visible = rows.filter((r) => shown.has(r.fingerprint));
  const sites = [...new Set(visible.map((r) => r.site))];
  const total = rows.reduce((n, r) => n + r.loads.length, 0);
  const odd = rows.reduce((n, r) => n + r.outliers, 0);
  const unit = data?.unit ?? "ms";
  // Nothing to compare until something was left out
  const profiles = (data?.profiles ?? []).some((p) => p.left_out.length) ? (data?.profiles ?? []) : [];

  return (
    <FoldCard
      title="Every page load on the test PC"
      summary={
        total
          ? `${total.toLocaleString()} loads in ${DAYS} days, ${odd} marked as outliers. Shows how much each profile varies, site by site.`
          : "Each load, not just the median. Nothing recorded in the last 7 days."
      }
    >
      <Stack spacing={2}>
        <Typography variant="body2" color="text.secondary">
          Each dot is one load and the bar is the median. A diamond is an outlier, far from that profile's other loads
          of the site. It is still used, because a slow load is a real result. Outliers need at least 8 loads. Loads from
          forced tests are here too, but no head-to-head uses them: they have no back-to-back partner.
        </Typography>
        <Stack direction="row" spacing={2} alignItems="center">
          <TextField
            select
            size="small"
            label="Measure"
            value={data?.metric ?? ""}
            onChange={(e) => setMetric(e.target.value)}
            sx={{ minWidth: 200 }}
          >
            {(data?.metrics ?? []).map((m) => (
              <MenuItem key={m} value={m}>
                {words(m)}
              </MenuItem>
            ))}
          </TextField>
          {ranked.length > FIRST_PROFILES && (
            <Button size="small" onClick={() => setAll((v) => !v)}>
              {all ? `Show the ${FIRST_PROFILES} most tested` : `Show all ${ranked.length} profiles`}
            </Button>
          )}
        </Stack>
        {error && <Alert severity="error">{error}</Alert>}
        {profiles.length > 0 && (
          <Box>
            <Typography variant="subtitle2">Loads that weren&apos;t usable, by profile</Typography>
            <Typography variant="body2" color="text.secondary">
              Something went wrong while they loaded, so they say nothing about the profile. In a head-to-head, the other profile&apos;s matching load is dropped too. A
              profile that fails more often than the others may be causing it.
            </Typography>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Profile</TableCell>
                    <TableCell align="right">Not usable</TableCell>
                    <TableCell>Why</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {profiles.map((p) => {
                    const out = p.left_out.reduce((n, x) => n + x.loads, 0);
                    return (
                      <TableRow key={p.fingerprint}>
                        <TableCell sx={{ whiteSpace: "nowrap" }}>{p.name}</TableCell>
                        <TableCell align="right" sx={{ whiteSpace: "nowrap" }}>
                          {out} of {p.loads} ({((100 * out) / p.loads).toFixed(1)}%)
                        </TableCell>
                        <TableCell>{p.left_out.map((x) => `${x.loads}: ${x.reason}`).join("; ") || "—"}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
          </Box>
        )}
        {sites.map((site) => {
          const here = visible.filter((r) => r.site === site);
          const max = Math.max(0, ...here.map((r) => r.slowest ?? 0));
          return (
            <Box key={site}>
              <Typography variant="subtitle2">{site}</Typography>
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Profile</TableCell>
                      <TableCell sx={{ width: "32%" }}>
                        <Stack direction="row" justifyContent="space-between">
                          <span>0</span>
                          <span>{fmt(max, unit)}</span>
                        </Stack>
                      </TableCell>
                      <TableCell align="right">Loads</TableCell>
                      <TableCell align="right">Median</TableCell>
                      <TableCell align="right">Middle half</TableCell>
                      <TableCell align="right">Fastest to slowest</TableCell>
                      <TableCell align="right">Outliers</TableCell>
                      <TableCell sx={{ minWidth: 150, width: "18%" }}>Not usable</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {here.map((r) => (
                      <TableRow key={r.fingerprint}>
                        <TableCell sx={{ whiteSpace: "nowrap" }}>{r.name}</TableCell>
                        <TableCell>
                          <Strip row={r} max={max} unit={unit} />
                        </TableCell>
                        <TableCell align="right">{r.loads.length}</TableCell>
                        <TableCell align="right" sx={{ whiteSpace: "nowrap" }}>{fmt(r.median, unit)}</TableCell>
                        <TableCell align="right" sx={{ whiteSpace: "nowrap" }}>
                          {r.quarter == null ? "—" : `${fmt(r.quarter, unit)} to ${fmt(r.three_quarters, unit)}`}
                        </TableCell>
                        <TableCell align="right" sx={{ whiteSpace: "nowrap" }}>
                          {r.fastest == null ? "—" : `${fmt(r.fastest, unit)} to ${fmt(r.slowest, unit)}`}
                        </TableCell>
                        <TableCell align="right">{r.quarter == null ? "—" : r.outliers}</TableCell>
                        <TableCell>
                          {[
                            ...r.left_out.map((x) => `${x.loads}: ${x.reason}`),
                            ...(r.unmeasured ? [`${r.unmeasured}: the page never reported this`] : []),
                          ].join("; ") || "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </Box>
          );
        })}
      </Stack>
    </FoldCard>
  );
}
