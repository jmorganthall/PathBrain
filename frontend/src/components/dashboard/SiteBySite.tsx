// One site at a time: the best profile, the one on the firewall and SQM off, as bars of one
// measure. A profile can win overall and still be the slower one on a site; this shows where.
import { useState } from "react";
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Typography from "@mui/material/Typography";
import { visuallyHidden } from "@mui/utils";

import type { ResultsMeasure, ResultsProfile, ResultsTable } from "../../api/types";
import { count, MEASURES, ROLE_COLOR, rowOf, say, unitOf, type Cast, type Role } from "./shared";

interface Shown { role: Role; row: ResultsProfile; name: string }

export default function SiteBySite({ table, cast, nameOf }: { table: ResultsTable; cast: Cast; nameOf: (fp: string) => string }) {
  const [measure, setMeasure] = useState<ResultsMeasure>("largest_paint");
  const shown: Shown[] = (["best", "firewall", "off"] as Role[]).flatMap((role) => {
    const fp = cast[role];
    const row = rowOf(table, fp);
    if (!fp || !row || (role === "firewall" && (fp === cast.best || fp === cast.off))) return [];
    return [{ role, row, name: role === "off" ? "SQM off" : nameOf(fp) }];
  });
  if (!shown.length) return null;

  const measures = MEASURES.filter((m) => m.key !== "smoothness" || table.smoothness_label);
  const unit = unitOf(measure, table);
  const valueOf = (s: Shown, site: string) => s.row.sites.find((x) => x.site === site)?.readings[measure].value ?? null;
  const most = Math.max(0, ...table.sites.flatMap((site) => shown.map((s) => valueOf(s, site) ?? 0)));
  const label = measure === "smoothness" ? table.smoothness_label ?? "Smoothness" : MEASURES.find((m) => m.key === measure)!.label;

  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", columnGap: 2, rowGap: 1.5 }}>
          <Box sx={{ minWidth: 0, flex: "1 1 240px" }}>
            <Typography variant="h6" component="h2">Site by site</Typography>
            <Typography variant="body2" color="text.secondary">{label} on each test site as measured, last {count(table.days, "day")}, slow hours and all. A shorter bar is faster.</Typography>
          </Box>
          <ToggleButtonGroup size="small" exclusive value={measure} aria-label="Measure" onChange={(_e, v: ResultsMeasure | null) => v && setMeasure(v)}>
            {measures.map((m) => <ToggleButton key={m.key} value={m.key} sx={{ px: 1.5, textTransform: "none" }}>{m.label}</ToggleButton>)}
          </ToggleButtonGroup>
        </Box>
        <Box component="ul" sx={{ m: 0, mt: 1, p: 0, listStyle: "none", display: "flex", flexWrap: "wrap", columnGap: 2, rowGap: 0.5, typography: "body2", color: "text.secondary" }}>
          {shown.map((s) => (
            <Box component="li" key={s.role} sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
              <Box component="span" aria-hidden sx={{ width: 10, height: 10, borderRadius: "2px", bgcolor: ROLE_COLOR[s.role] }} />
              {s.name}
            </Box>
          ))}
        </Box>
        <Box sx={{ mt: 1, display: "grid", gridTemplateColumns: { xs: "minmax(0, 1fr)", sm: "minmax(120px, max-content) minmax(0, 1fr)" }, columnGap: 3 }}>
          {table.sites.map((site) => (
            <Box key={site} sx={{ display: "contents" }}>
              <Typography sx={{ pt: { xs: 1.5, sm: 1.25 }, pb: { xs: 0.5, sm: 1.25 }, borderTop: 1, borderColor: "divider", fontWeight: 600, overflowWrap: "anywhere" }}>{site}</Typography>
              <Box sx={{ py: { xs: 0, sm: 1.25 }, pb: { xs: 1.5 }, borderTop: { xs: 0, sm: 1 }, borderColor: { sm: "divider" }, display: "grid", rowGap: 0.5 }}>
                {shown.map((s) => {
                  const v = valueOf(s, site);
                  return (
                    <Box key={s.role} sx={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 76px", alignItems: "center", columnGap: 1.5 }}>
                      <Box aria-hidden sx={{ height: 10, borderRadius: "3px", bgcolor: ROLE_COLOR[s.role], width: v != null && most > 0 ? `${Math.max(1, (100 * v) / most)}%` : 0, transition: "width 200ms ease-out", "@media (prefers-reduced-motion: reduce)": { transition: "none" } }} />
                      <Typography variant="body2" sx={{ textAlign: "right", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
                        <Box component="span" sx={visuallyHidden}>{s.name}: </Box>
                        {say(v, unit)}
                      </Typography>
                    </Box>
                  );
                })}
              </Box>
            </Box>
          ))}
        </Box>
      </CardContent>
    </Card>
  );
}
