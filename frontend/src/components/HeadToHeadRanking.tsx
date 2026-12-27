// Profiles ranked by whatever measure is picked, from the head-to-head pairs already stored.
// Looking at another measure changes nothing. Letting it pick the winner takes a press, after the
// dialog says who that would be.
import { useEffect, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Link from "@mui/material/Link";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import CheckIcon from "@mui/icons-material/Check";

import { api } from "../api/client";
import type { Ranking, RankMeasure, RankOption, RankRow } from "../api/types";
import GradeRuleDialog from "./GradeRuleDialog";
import { SqmOffChip } from "./SqmOff";

const SAVED = "pathbrain.rankBy";
const DEFAULT_RULE: RankMeasure[] = ["first_paint", "largest_paint"];
/** Offered before "More measures". */
const FIRST: RankMeasure[] = ["first_paint", "largest_paint", "first_paint_slowest", "largest_paint_slowest"];
/** How far back pairs count, in days. 0: all of them. */
const DAYS = [0, 30, 7];
const REFRESH_MS = 60_000;

const COLUMNS = {
  xs: "28px minmax(0, 1fr) auto",
  md: "36px minmax(180px, 1.4fr) 110px minmax(150px, 1.2fr) minmax(190px, 1.4fr) 64px",
};

function saved(): RankMeasure[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(SAVED) ?? "null");
    return Array.isArray(v) && v.length ? (v as RankMeasure[]) : DEFAULT_RULE;
  } catch {
    return DEFAULT_RULE;
  }
}

const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

function amount(v: number, unit: RankOption["unit"]): string {
  if (unit === "ms") return `${Math.round(v).toLocaleString()} ms`;
  return unit === "score" ? v.toFixed(3) : v.toFixed(1).replace(/\.0$/, "");
}

/** "FCP 34 ms slower · LCP 80 ms slower" */
function gaps(row: RankRow, options: RankOption[]): string {
  return row.behind
    .map(({ measure, gap }) => {
      const o = options.find((x) => x.measure === measure);
      if (!o || gap == null) return null;
      const size = amount(Math.abs(gap), o.unit);
      const [more, less] = o.unit === "ms" ? ["slower", "faster"] : ["more", "less"];
      return size === amount(0, o.unit) ? `${o.label} the same` : `${o.label} ${size} ${gap > 0 ? more : less}`;
    })
    .filter((x) => x != null)
    // Break between measures, never inside one
    .map((x) => x.replace(/ /g, "\u00a0"))
    .join(" · ");
}

const names = (measures: RankMeasure[], options: RankOption[]) =>
  measures.map((m) => options.find((o) => o.measure === m)?.label ?? m).join(" × ");

function versusBest(row: RankRow, best: RankRow): string {
  const over = `in ${count(row.against_best_pairs, "pair")}`;
  if (row.against_best === "loses") return `Clearly behind ${best.name} ${over}`;
  if (row.against_best === "wins") return `Beat ${best.name} directly ${over}`;
  if (row.against_best === "unsettled") return `Not settled against ${best.name} ${over}`;
  return `Hasn't met ${best.name}. Placed through profiles both met`;
}

function headline(data: Ranking, ranked: RankRow[]): { title: string; detail: string } {
  if (ranked.length === 0) {
    return {
      title: `No profile can be ranked by ${data.label} yet`,
      detail: `A profile needs ${count(data.pairs_to_rank, "back-to-back pair")} on your PCs. ${
        `${data.pairs ? count(data.pairs, "pair") : "None"} ${data.days ? `in the last ${data.days} days` : "so far"}.`
      }`,
    };
  }
  const [best, ...rest] = ranked;
  const clear = rest.filter((r) => r.against_best === "loses").length;
  const lost = rest.filter((r) => r.against_best === "wins").length;
  const open = rest.length - clear - lost;
  return {
    title: clear === rest.length ? `${best.name} is best on ${data.label}` : `${best.name} leads on ${data.label}`,
    detail: [
      `It clearly beat ${clear} of the ${rest.length} other ranked profile${rest.length === 1 ? "" : "s"}.`,
      open ? `${open} ${open === 1 ? "is" : "are"} not settled against it yet.` : "",
      lost ? `${lost} beat it directly, so more pairs are needed.` : "",
    ]
      .filter(Boolean)
      .join(" "),
  };
}

function Row({ row, best, options }: { row: RankRow; best: RankRow; options: RankOption[] }) {
  const isBest = row === best;
  const behind = isBest ? "Best" : (row.behind_pct ?? 0) < 0.05 ? "Even" : `${row.behind_pct?.toFixed(1)}% behind`;
  const detail = isBest ? (row.beat.length ? `Beat ${row.beat.join(", ")}` : "No clear win yet") : versusBest(row, best);
  const sizes = isBest ? "" : gaps(row, options);
  return (
    <Box
      component="li"
      sx={{
        display: "grid",
        gridTemplateColumns: COLUMNS,
        columnGap: 1.5,
        alignItems: "baseline",
        py: 1,
        borderTop: 1,
        borderColor: "divider",
        fontVariantNumeric: "tabular-nums",
      }}
    >
      <Typography variant="body2" color="text.secondary">{row.place}</Typography>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ minWidth: 0 }}>
        <Link component={RouterLink} to={`/profiles/${row.fingerprint}`} variant="body2" sx={{ fontWeight: isBest ? 700 : 500, overflowWrap: "anywhere" }}>
          {row.sqm_off ? <SqmOffChip /> : row.name}
        </Link>
      </Stack>
      {/* Colored only once its own match against the best is settled */}
      <Typography variant="body2" sx={{ fontWeight: isBest ? 700 : 400, whiteSpace: "nowrap", color: isBest ? "success.main" : row.against_best === "loses" ? "error.main" : "text.secondary" }}>{behind}</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ gridColumn: { xs: "2 / -1", md: "auto" }, display: { xs: sizes ? "block" : "none", md: "block" } }}>
        {sizes}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ gridColumn: { xs: "2 / -1", md: "auto" } }}>{detail}</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ display: { xs: "none", md: "block" }, textAlign: "right" }}>
        {row.pairs}
      </Typography>
    </Box>
  );
}

/** `onRuleChanged`: the winner may be another profile now, so whatever shows it should read it again. */
export default function HeadToHeadRanking({ onRuleChanged }: { onRuleChanged: () => void }) {
  const [rule, setRule] = useState<RankMeasure[]>(saved);
  const [days, setDays] = useState<number | null>(null); // null: as far back as the rule that picks the winner
  const [more, setMore] = useState(() => rule.some((m) => !FIRST.includes(m)));
  const [data, setData] = useState<Ranking | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState<{ measures: RankMeasure[]; days: number } | null>(null); // the rule to confirm; no measures: the standard one
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    const read = () =>
      api
        .labRanking(rule, days)
        .then((d) => {
          if (!live) return;
          setData(d);
          setError(null);
        })
        .catch((e: unknown) => {
          if (live) setError(e instanceof Error ? e.message : "Couldn't read the head-to-head results");
        });
    void read();
    const id = window.setInterval(read, REFRESH_MS);
    return () => {
      live = false;
      window.clearInterval(id);
    };
  }, [rule, days, version]);

  const options = data?.options ?? [];
  const combines = (m: RankMeasure) => options.find((o) => o.measure === m)?.combines ?? false;

  /** Times multiply together. A measure that can be 0 ranks by itself, so it replaces the rest. */
  const pick = (o: RankOption) => {
    let next = [o.measure];
    if (rule.includes(o.measure)) next = rule.filter((m) => m !== o.measure);
    else if (o.combines) next = [...rule.filter(combines), o.measure];
    if (next.length === 0) return; // one measure always stays on
    setRule(next);
    try {
      localStorage.setItem(SAVED, JSON.stringify(next));
    } catch {
      // The choice just isn't remembered.
    }
  };

  const ranked = (data?.rows ?? []).filter((r) => r.place != null);
  const waiting = (data?.rows ?? []).filter((r) => r.place == null);
  const said = data ? headline(data, ranked) : null;
  const official = data != null && data.decides_by.join() === data.measures.join() && data.decides_days === data.days;
  const offered = options.filter((o) => more || FIRST.includes(o.measure));

  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Typography variant="h6" component="h2" aria-live="polite">{said?.title ?? "Head-to-head ranking"}</Typography>
        {said && <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{said.detail}</Typography>}
        {error && (
          <Alert severity="error" sx={{ mt: 2 }} action={<Button color="inherit" size="small" onClick={() => setRule([...DEFAULT_RULE])}>Use FCP × LCP</Button>}>
            {error}
          </Alert>
        )}

        <Stack direction="row" useFlexGap flexWrap="wrap" spacing={1} alignItems="center" sx={{ mt: 2, mb: 2 }} role="group" aria-label="Rank by">
          <Typography variant="body2" sx={{ mr: 0.5 }}>Rank by</Typography>
          {offered.map((o) => {
            const on = rule.includes(o.measure);
            return (
              <Chip
                key={o.measure}
                label={o.label}
                icon={on ? <CheckIcon /> : undefined}
                color={on ? "primary" : "default"}
                variant={on ? "filled" : "outlined"}
                onClick={() => pick(o)}
                aria-pressed={on}
              />
            );
          })}
          {!more && options.length > 0 && <Button size="small" onClick={() => setMore(true)}>More measures</Button>}
          <TextField select size="small" label="Count" value={data?.days ?? 0} onChange={(e) => setDays(Number(e.target.value))} sx={{ minWidth: 130, mt: { xs: 1, md: 0 }, ml: { md: "auto" } }}>
            {[...new Set([...DAYS, data?.days ?? 0])].map((d) => (
              <MenuItem key={d} value={d}>{d ? `Last ${d} days` : "All pairs"}</MenuItem>
            ))}
          </TextField>
        </Stack>

        {data && ranked.length > 0 && (
          <>
            <Box aria-hidden sx={{ display: { xs: "none", md: "grid" }, gridTemplateColumns: COLUMNS, columnGap: 1.5, pb: 0.5 }}>
              {["", "Profile", data.label, "Against the best", "How sure", "Pairs"].map((h, i) => (
                <Typography key={i} variant="caption" color="text.secondary" sx={{ textAlign: i === 5 ? "right" : "left" }}>{h}</Typography>
              ))}
            </Box>
            <Box component="ol" sx={{ listStyle: "none", p: 0, m: 0 }}>
              {ranked.map((r) => (
                <Row key={r.fingerprint} row={r} best={ranked[0]} options={options} />
              ))}
            </Box>
          </>
        )}

        {data && waiting.length > 0 && (
          <Box sx={{ mt: 2 }}>
            <Typography variant="subtitle2" component="h3">Not ranked yet</Typography>
            {waiting.map((r) => (
              <Typography key={r.fingerprint} variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
                <Link component={RouterLink} to={`/profiles/${r.fingerprint}`}>{r.name}</Link>
                {": "}
                {r.waiting === "few_pairs"
                  ? `${count(r.pairs, "pair")} so far, needs ${r.pairs_needed} more`
                  : `${count(r.pairs, "pair")}, but none that link it to the ranked profiles`}
              </Typography>
            ))}
          </Box>
        )}

        <Typography variant="body2" color="text.secondary" sx={{ mt: 2, maxWidth: "75ch" }}>
          Every measure is read from the same stored back-to-back page loads, so a new one needs no new tests. Several
          measures are multiplied. Trying them here changes nothing on your firewall.
        </Typography>
        {data && (
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1} useFlexGap sx={{ mt: 1.5, alignItems: { xs: "flex-start", sm: "center" } }}>
            <Typography variant="body2">
              {official
                ? `${data.label} picks the winner.`
                : `The winner is picked by ${data.decides_by.length ? names(data.decides_by, options) : "the standard rule, which judges each measure by itself"}, counting ${data.decides_days ? `the last ${data.decides_days} days` : "every pair"}.`}
            </Typography>
            {!official && <Button size="small" variant="outlined" onClick={() => setAsking({ measures: rule, days: data.days })}>Pick the winner by {data.label}{data.days ? `, last ${data.days} days` : ""}</Button>}
            {(data.decides_by.length > 0 || data.decides_days > 0) && <Button size="small" onClick={() => setAsking({ measures: [], days: 0 })}>Use the standard rule</Button>}
          </Stack>
        )}
        {asking && <GradeRuleDialog measures={asking.measures} days={asking.days} onClose={() => setAsking(null)} onUsed={() => { setAsking(null); setVersion((v) => v + 1); onRuleChanged(); }} />}
      </CardContent>
    </Card>
  );
}
