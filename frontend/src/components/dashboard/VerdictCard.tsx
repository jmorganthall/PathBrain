// **Which profile should I run?** — the one answer, at the top of the page.
//
// PathBrain measures a great deal and, until this card, said so in pieces: the two crowns
// side by side with "following" / "for reference" chips, the ring's #1 as a third claim on
// the Duels page, and a standings table of rating, proven floor, points, win rate, pair
// rate and median margin. Every one of those is true and none of them is the sentence a
// person opens the dashboard for — reported, exactly: *"we've got ALL of these metrics and
// numbers and crowns and win rate and pts and margin — where is the THIS IS THE BEST
// PROFILE rating?"*
//
// Three deliberate choices about what this says and what it refuses to say:
//
//   • **It names a profile, always.** The answer is the argmax among confident profiles —
//     no floor, no hysteresis — because a profile better by a hair is better. A tie is an
//     annotation on that answer, never a replacement for it: "Palm Oyster, and fourteen
//     profiles are tied with it" is complete, while "it's a tie" has declined to answer.
//   • **It prices the choice.** The crown's lead over the unshaped baseline is on the card
//     beside the lead over the runner-up, because a reader deciding where to spend a night
//     needs to know shaping is worth a couple of points and the pick between the tied
//     leaders is worth a fraction of one. Without that, the ranking looks like the
//     important question when it is the small one.
//   • **It never offers a firewall change.** It says what to run and whether you are
//     running it; applying is Auto-apply's job, on the ring's crown, and lives behind the profile.
//
// The answer is the FUSED ranking (`GET /overall`, the Overall page): the pooled record
// and the ring fitted together, so the card and the page can never name different
// profiles. The pooled-only reading survives as one corner on that page.
import { useCallback, useEffect, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Stack from "@mui/material/Stack";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import EmojiEventsIcon from "@mui/icons-material/EmojiEvents";

import { useVerdict } from "../../hooks/useVerdict";
import { api } from "../../api/client";
import FastestGapLine from "../FastestGapLine";
import type { OverallOut, OverallProfile } from "../../api/types";
import { fmtNum } from "../../utils/format";
import { sopsColor } from "../../theme";

const nameOf = (p: OverallProfile) => p.name || p.label || p.fingerprint.slice(0, 8);

/** One "tied with the leader" pill, linking to the profile it names. */
function TiedChip({ p }: { p: OverallProfile }) {
  return (
    <Tooltip title={`Overall ${fmtNum(p.fused, 1)} ± ${fmtNum(p.fused_se, 2)} · ${p.iterations} iterations, ${p.rounds} rounds in the ring`}>
      <Chip
        size="small"
        variant="outlined"
        clickable
        component={RouterLink}
        to={`/profiles/${encodeURIComponent(p.fingerprint)}`}
        label={nameOf(p)}
      />
    </Tooltip>
  );
}

export default function VerdictCard() {
  const [data, setData] = useState<OverallOut | null>(null);
  // The crown the Verdict names. When it is not the fused #1 (the speed budget or the
  // policy named another), the card says which profile Auto-apply actually runs.
  const crownNow = useVerdict();

  const load = useCallback(async () => {
    try {
      setData(await api.overall({ backtest: false }));
    } catch {
      /* transient — the card stays hidden rather than showing a broken answer */
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (!data) return null;

  const { best, tied, tied_count: tiedCount, lead, noise_bar: bar, clear } = data;

  // No answer — either nothing is confident yet, or the methodology's crown is
  // field-relative and this card declines rather than contradicting the standings. Still
  // worth a card either way: "measure one and this becomes an answer" is an instruction,
  // where an absent card is just an absence.
  if (!best) {
    return (
      <Card sx={{ mb: 2 }}>
        <CardContent>
          <Stack direction="row" spacing={2} alignItems="center">
            <EmojiEventsIcon sx={{ color: "text.disabled", fontSize: 34 }} />
            <Box>
              <Typography variant="overline" color="text.secondary">
                Which profile to run
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {data.verdict}
              </Typography>
            </Box>
          </Stack>
        </CardContent>
      </Card>
    );
  }

  const onIt = data.on_firewall === true;
  const crownFp = crownNow?.fingerprint ?? null;
  const fusedIsCrown = crownFp != null && crownFp === best.fingerprint;
  const crownRow = crownFp ? data.profiles.find((p) => p.fingerprint === crownFp) ?? null : null;
  // The named profile against the field's fastest FCP and LCP — read off whichever corner
  // names the same profile (the fused one, normally), so the price of the verdict sits
  // directly under it.
  const corners = (data.corners || {}) as OverallOut["corners"] & Record<string, never>;
  const bestCorner = [corners.fused, corners.pooled, corners.ring].find(
    (c) => c && c.fingerprint === best.fingerprint
  );

  return (
    <Card sx={{ mb: 2, borderLeft: 4, borderColor: "primary.main" }}>
      <CardContent>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2} alignItems={{ sm: "center" }}>
          <Stack direction="row" spacing={2} alignItems="center" sx={{ minWidth: 0, flex: 1 }}>
            <EmojiEventsIcon sx={{ color: "warning.main", fontSize: 40, flexShrink: 0 }} />
            <Box sx={{ minWidth: 0 }}>
              <Typography variant="overline" color="text.secondary" sx={{ lineHeight: 1.4 }}>
                {crownFp == null || fusedIsCrown ? "Run this profile" : "Best on the fused Overall"}
              </Typography>
              <Typography variant="h5" sx={{ lineHeight: 1.2 }}>
                <Box
                  component={RouterLink}
                  to={`/profiles/${encodeURIComponent(best.fingerprint)}`}
                  sx={{ color: "inherit", textDecoration: "underline", textDecorationColor: "rgba(232,234,237,0.4)", textUnderlineOffset: "0.18em" }}
                >
                  {nameOf(best)}
                </Box>
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                Best of {data.confident_profiles} profile{data.confident_profiles === 1 ? "" : "s"} with enough
                evidence · {best.iterations} iterations
                {best.rounds ? ` + ${best.rounds} ring round${best.rounds === 1 ? "" : "s"}` : ", never fought in the ring"}
              </Typography>
              <FastestGapLine gaps={bestCorner?.vs_fastest} fastest={corners.fastest} />
              {crownNow && crownFp && !fusedIsCrown && (
                <Typography variant="caption" color="warning.main" sx={{ display: "block" }}>
                  The crown Auto-apply follows is{" "}
                  <Box component={RouterLink} to={`/profiles/${encodeURIComponent(crownFp)}`} sx={{ color: "inherit" }}>
                    {crownRow ? nameOf(crownRow) : crownFp.slice(0, 8)}
                  </Box>
                  : {crownNow.detail}
                </Typography>
              )}
              {data.speed_budget?.within === false && (
                <Typography variant="caption" color="warning.main" sx={{ display: "block" }}>
                  Over the speed budget (
                  {(data.speed_budget.over ?? [])
                    .map((o) => `${o.leg.toUpperCase()} +${o.pct.toFixed(0)}%, limit ${o.limit_pct}%`)
                    .join(" · ")}
                  ) — Auto-apply follows the first crown within it instead; the crowns card names it.
                </Typography>
              )}
              {(data.crown_budget?.passed_over?.length ?? 0) > 0 && (
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  Within the speed budget. Passed over{" "}
                  {data.crown_budget!.passed_over
                    .slice(0, 2)
                    .map((p) => `${p.name ?? p.fingerprint.slice(0, 8)} (${p.over
                      .map((o) => `${o.leg.toUpperCase()} +${o.pct.toFixed(0)}%`)
                      .join(", ")})`)
                    .join(", ")}
                  {data.crown_budget!.passed_over.length > 2 ? ` and ${data.crown_budget!.passed_over.length - 2} more` : ""}
                  : over the budget, so not eligible for the crown.
                </Typography>
              )}
            </Box>
          </Stack>

          {/* The number the answer rests on, and whether the firewall is actually on it —
              "what should I run" is much less useful without "and are you running it". */}
          <Stack direction="row" spacing={2} alignItems="center" sx={{ flexShrink: 0 }}>
            <Box sx={{ textAlign: "center" }}>
              <Typography variant="h4" sx={{ fontWeight: 700, color: sopsColor(best.fused), lineHeight: 1 }}>
                {fmtNum(best.fused, 1)}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                ± {fmtNum(best.fused_se, 2)} Overall
              </Typography>
            </Box>
            {data.on_firewall != null && (
              <Tooltip
                title={
                  onIt
                    ? "The firewall is on this profile now."
                    : "The firewall is on a different profile. Turn on Auto-apply (top bar) to keep it on this one, or apply it from the profile page."
                }
              >
                <Chip
                  size="small"
                  color={onIt ? "success" : "default"}
                  variant={onIt ? "filled" : "outlined"}
                  icon={onIt ? <CheckCircleIcon /> : undefined}
                  label={onIt ? "running now" : `running ${data.live ? nameOf(data.live) : "something else"}`}
                  sx={{ maxWidth: 220 }}
                />
              </Tooltip>
            )}
          </Stack>
        </Stack>

        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
          {data.verdict}
        </Typography>

        {/* The two facts that make the verdict usable, as chips rather than prose repeats. */}
        <Stack direction="row" spacing={1} sx={{ mt: 2 }} flexWrap="wrap" useFlexGap alignItems="center">
          {lead != null && bar != null && (
            <Tooltip
              title={
                clear
                  ? "The lead is larger than the combined noise of the pooled record and the ring — a real ordering."
                  : "The lead is inside the combined noise, so the ordering is not demonstrated. The higher fused Overall still wins; it just hasn't been shown to."
              }
            >
              <Chip
                size="small"
                color={clear ? "success" : "default"}
                variant={clear ? "filled" : "outlined"}
                label={`+${fmtNum(lead, 2)} over next · noise ±${fmtNum(bar, 2)}`}
              />
            </Tooltip>
          )}
          {data.vs_sqm_off != null && (
            <Tooltip title="How much better the crown measures than the best unshaped (SQM off) baseline — what shaping itself is worth, next to what picking a profile is worth.">
              <Chip
                size="small"
                variant="outlined"
                color={data.vs_sqm_off > 0 ? "success" : "warning"}
                label={`${data.vs_sqm_off > 0 ? "+" : ""}${fmtNum(data.vs_sqm_off, 1)}% vs no shaper`}
              />
            </Tooltip>
          )}
          {data.rounds_to_settle != null && data.rounds_to_settle > 0 && (
            <Tooltip title="Head-to-head rounds between the top two that would settle the order, if the gap holds — what a duel night buys.">
              <Chip
                size="small"
                variant="outlined"
                component={RouterLink}
                to="/duels"
                clickable
                label={`~${data.rounds_to_settle} round${data.rounds_to_settle === 1 ? "" : "s"} would settle it`}
              />
            </Tooltip>
          )}
          <Tooltip title="How this was decided: the pooled record and the head-to-head ring fitted together, with what each said alone.">
            <Chip
              size="small"
              variant="outlined"
              color="primary"
              component={RouterLink}
              to="/overall"
              clickable
              label="how this was decided"
            />
          </Tooltip>
        </Stack>

        {tiedCount > 0 && (
          <Box sx={{ mt: 2, pt: 2, borderTop: 1, borderColor: "divider" }}>
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
              Statistically tied with it ({tiedCount}) — the evidence does not separate these,
              so any of them is a defensible thing to run:
            </Typography>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
              {tied.map((p) => (
                <TiedChip key={p.fingerprint} p={p} />
              ))}
              {tiedCount > tied.length && (
                <Chip
                  size="small"
                  variant="outlined"
                  component={RouterLink}
                  to="/overall"
                  clickable
                  label={`+${tiedCount - tied.length} more`}
                />
              )}
            </Stack>
          </Box>
        )}
      </CardContent>
    </Card>
  );
}
