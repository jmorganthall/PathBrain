// Top-bar "Follow best" control: a switch that arms the crown follower (keep the
// firewall's SQM settings on the crowned best profile as the crown changes), plus a
// popover with the follower's status, the crown-churn statistics ("how often does the
// best profile change?"), and the recent crown-change ledger. Tracking (the ledger)
// runs whether or not the switch is on — the switch only arms the firewall write.
import { useCallback, useEffect, useState } from "react";
import FastestGapLine from "./FastestGapLine";
import { useFastestGaps } from "../hooks/useFastestGaps";
import { usePcDecides } from "../hooks/usePcDecides";
import { Link as RouterLink } from "react-router-dom";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Collapse from "@mui/material/Collapse";
import CircularProgress from "@mui/material/CircularProgress";
import Divider from "@mui/material/Divider";
import FormControlLabel from "@mui/material/FormControlLabel";
import IconButton from "@mui/material/IconButton";
import Link from "@mui/material/Link";
import Popover from "@mui/material/Popover";
import Radio from "@mui/material/Radio";
import RadioGroup from "@mui/material/RadioGroup";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import EmojiEventsIcon from "@mui/icons-material/EmojiEvents";

import { api } from "../api/client";
import type { CrownFollowStatus, CrownJudgement, CrownMeasure } from "../api/types";
import { fmtTimeShort } from "../utils/format";

const POLL_MS = 60_000;

function fmtHours(h: number | null | undefined): string {
  if (h == null || Number.isNaN(h)) return "—";
  if (h < 1) return `${Math.round(h * 60)} min`;
  if (h < 48) return `${h.toFixed(h < 10 ? 1 : 0)} h`;
  return `${(h / 24).toFixed(1)} d`;
}

export default function FollowBest() {
  const [info, setInfo] = useState<CrownFollowStatus | null>(null);
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [busy, setBusy] = useState(false); // toggle or sync in flight
  const [snack, setSnack] = useState<{ msg: string; sev: "success" | "error" | "info" } | null>(
    null,
  );

  const load = useCallback(() => {
    api
      .crownFollow()
      .then(setInfo)
      .catch(() => {});
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [load]);

  const enabled = info?.config.enabled ?? false;

  // ── The draft: the speed budget, then Apply ────────────────────────────────────────
  // Only under a methodology that states no judgement of its own (v20 and earlier) is the
  // speed budget a setting; it is edited as one draft and written by Apply, so the
  // follower acts on a settled budget instead of on every keystroke on the way to it. The
  // on/off switch stays instant: it is the master switch, not a setting. There is no
  // ranking to choose: the overnight ring alone decides the crown.
  const saved = draftFrom(info);
  const [draft, setDraft] = useState<Draft>(saved);
  const dirty = !sameDraft(draft, saved);
  const savedKey = JSON.stringify(saved);
  useEffect(() => {
    // Follow the server while nothing is being edited (the 60 s poll, another tab).
    if (!dirty) setDraft(saved);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedKey]);
  const openPopover = (el: HTMLElement) => {
    setDraft(saved); // every visit starts from what is actually saved
    setAnchor(el);
  };
  const edit = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }));

  const apply = () => {
    const problem = validateDraft(draft);
    if (problem) {
      setSnack({ msg: problem, sev: "error" });
      return;
    }
    const body: Parameters<typeof api.crownFollowUpdate>[0] = {};
    const sb: { enabled?: boolean; lcp_pct?: number; fcp_pct?: number } = {};
    if (draft.budgetOn !== saved.budgetOn) sb.enabled = draft.budgetOn;
    if (Number(draft.budgetLcp) !== Number(saved.budgetLcp)) sb.lcp_pct = Number(draft.budgetLcp);
    if (Number(draft.budgetFcp) !== Number(saved.budgetFcp)) sb.fcp_pct = Number(draft.budgetFcp);
    if (Object.keys(sb).length) body.speed_budget = sb;
    if (!Object.keys(body).length) return;
    setBusy(true);
    api
      .crownFollowUpdate(body)
      .then(() => {
        setSnack({
          msg: enabled
            ? "Applied: the speed budget is saved. The firewall switches within a minute if the crown moves."
            : "Saved: the speed budget. Auto-apply is off, so the firewall stays as it is.",
          sev: "success",
        });
        load();
      })
      .catch((e) => setSnack({ msg: e instanceof Error ? e.message : "Could not save.", sev: "error" }))
      .finally(() => setBusy(false));
  };

  const toggle = (next: boolean) => {
    setBusy(true);
    // Optimistic flip so the switch feels instant; reconcile with the server response.
    setInfo((v) => (v ? { ...v, config: { ...v.config, enabled: next } } : v));
    api
      .crownFollowUpdate({ enabled: next })
      .then(() => {
        setSnack(
          next
            ? {
                msg: "Auto-apply is on — the firewall will be kept on the best profile.",
                sev: "success",
              }
            : { msg: "Auto-apply is off — changes of the best profile are still recorded.", sev: "info" },
        );
        load();
      })
      .catch((e) => {
        setSnack({ msg: e instanceof Error ? e.message : "Could not update.", sev: "error" });
        load();
      })
      .finally(() => setBusy(false));
  };

  const syncNow = () => {
    setBusy(true);
    api
      .crownFollowSync()
      .then(({ result }) => {
        if (result.applied) setSnack({ msg: "Crown applied to the firewall.", sev: "success" });
        else if (result.error) setSnack({ msg: result.error, sev: "error" });
        else if (result.apply_skipped)
          setSnack({ msg: result.apply_skipped, sev: "info" });
        else if (result.on_crown)
          setSnack({ msg: "Firewall is already on the crowned profile.", sev: "success" });
        else if (result.governing_source === "lab_hold")
          setSnack({ msg: "Your PC hasn't tested two profiles back to back yet, so your settings stay.", sev: "info" });
        else if (!result.crown_fingerprint)
          setSnack({ msg: "No confident crown yet — nothing to follow.", sev: "info" });
        else setSnack({ msg: "Checked.", sev: "info" });
        load();
      })
      .catch((e) => {
        setSnack({ msg: e instanceof Error ? e.message : "Check failed.", sev: "error" });
      })
      .finally(() => setBusy(false));
  };

  const stats = info?.stats;
  const last = info?.status.last_result;
  // With the PC deciding, the ring's rules and the old scores' changes say nothing about the winner.
  const pcDecides = usePcDecides();
  // The PC hasn't compared two profiles yet: nothing is followed.
  const noWinner = last?.governing_source === "lab_hold";
  // The profile the follower actually writes: the Verdict's crown. Falls back to the
  // pooled crown for a check that predates the governing fields.
  const followedFp = noWinner ? null : last?.governing_fingerprint ?? last?.crown_fingerprint ?? null;
  const followedName =
    last?.governing_name || last?.governing_label || last?.crown_name || followedFp;
  const followedLabel = last?.governing_label ?? last?.crown_label ?? null;
  const followedSource = last?.governing_source ?? "ring";
  // What the followed profile (and the duel champion) give up against the field's fastest
  // FCP and LCP — the trade automation is making, stated where it is chosen.
  const legGaps = useFastestGaps([followedFp, info?.duel_champion?.fingerprint]);
  const pooledDiffers = !!(
    last?.crown_fingerprint &&
    followedFp &&
    last.crown_fingerprint !== followedFp
  );
  const changes = (info?.events ?? []).filter((e) => e.kind === "change").slice(0, 5);
  // The ring decides the crown under every methodology. One that states its judgement
  // fixes every number; one that does not (v20 and earlier) reads the speed budget from
  // the settings, so only then does the card offer the budget controls.
  const judged = info?.config.judgement ?? null;
  // SQM off may hold the crown or not: a methodology number, so flipping it publishes.
  const setUnshaped = (allow: boolean) => {
    setBusy(true);
    api
      .publishUnshapedCrown(allow)
      .then((r) => {
        setSnack({
          msg: allow
            ? `SQM off may now hold the crown (published ${r.version}).`
            : `SQM off races but may not hold the crown (published ${r.version}).`,
          sev: "success",
        });
        load();
      })
      .catch((e: unknown) => {
        setSnack({ msg: e instanceof Error ? e.message : "Could not publish.", sev: "error" });
      })
      .finally(() => setBusy(false));
  };

  // What the ring scores head to head: a methodology's Overall, so applying it publishes.
  const setMeasure = (measure: CrownMeasure) => {
    setBusy(true);
    api
      .publishCrownMeasure(measure)
      .then((r) => {
        setSnack({
          msg: `The ring now scores ${CROWN_MEASURE_LABEL[measure].toLowerCase()} head to head (published ${r.version}). History is re-grading.`,
          sev: "success",
        });
        load();
      })
      .catch((e: unknown) => {
        setSnack({ msg: e instanceof Error ? e.message : "Could not publish.", sev: "error" });
      })
      .finally(() => setBusy(false));
  };

  return (
    <>
      <Box sx={{ display: "flex", alignItems: "center", mr: 1, flexShrink: 0 }}>
        <Tooltip
          title={
            enabled
              ? "Auto-apply is ON — the firewall is kept on the best profile. Click for status."
              : "Auto-apply is OFF — the best profile is tracked but never applied for you. Click for history."
          }
        >
          <IconButton size="small" onClick={(e) => openPopover(e.currentTarget)}>
            <EmojiEventsIcon fontSize="small" color={enabled ? "warning" : "disabled"} />
          </IconButton>
        </Tooltip>
        <Typography
          variant="caption"
          color={enabled ? "text.primary" : "text.secondary"}
          sx={{
            display: { xs: "none", sm: "block" },
            cursor: "pointer",
            userSelect: "none",
            whiteSpace: "nowrap",
          }}
          onClick={(e) => openPopover(e.currentTarget as HTMLElement)}
        >
          Auto-apply best
        </Typography>
        <Tooltip title="Keep the firewall on the best profile automatically, switching when the ranking changes">
          <span>
            {/* On phones the toolbar is tight (menu, title, update button, jobs) — collapse
                to the trophy icon alone and let the popover carry the switch, so the
                "Update now" button is never crowded off the right edge. */}
            <Switch
              size="small"
              checked={enabled}
              disabled={busy || info === null}
              onChange={(e) => toggle(e.target.checked)}
              inputProps={{ "aria-label": "Auto-apply best" }}
              sx={{ display: { xs: "none", sm: "inline-flex" } }}
            />
          </span>
        </Tooltip>
      </Box>

      <Popover
        open={!!anchor}
        anchorEl={anchor}
        onClose={() => setAnchor(null)}
        anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
        transformOrigin={{ vertical: "top", horizontal: "right" }}
        slotProps={{ paper: { sx: { p: 2, width: 360, maxWidth: "95vw" } } }}
      >
        <Stack spacing={1}>
          <Stack direction="row" alignItems="center" spacing={1}>
            <EmojiEventsIcon fontSize="small" color={enabled ? "warning" : "disabled"} />
            <Typography variant="subtitle2" sx={{ flexGrow: 1 }}>
              Auto-apply best
            </Typography>
            <Chip
              size="small"
              label={enabled ? "applying" : "tracking only"}
              color={enabled ? "warning" : "default"}
              variant="outlined"
            />
            {/* The popover always carries the switch — on phones it's the only one (the
                toolbar switch is hidden on xs to keep the update button visible). */}
            <Switch
              size="small"
              checked={enabled}
              disabled={busy || info === null}
              onChange={(e) => toggle(e.target.checked)}
              inputProps={{ "aria-label": "Auto-apply best" }}
            />
          </Stack>
          <Typography variant="caption" color="text.secondary">
            When on, the firewall is switched to the profile that wins its matches.
            Re-checked after every run, with a full check every{" "}
            {Math.round(((info?.config.interval_minutes ?? 360) / 60) * 10) / 10} h.
          </Typography>

          {/* Who decides the crown while the ring does. The judgement says by which rules. */}
          {judged && !(pcDecides && judged.source !== "methodology") && <MethodologyJudges j={judged} busy={busy} onAllowUnshaped={setUnshaped} onMeasure={setMeasure} />}
          {judged && !pcDecides && judged.source !== "methodology" && (
          <Box>
            {/* This methodology states no budget of its own, so the setting is the budget. */}
            <Tooltip title="The crown may not be a profile clearly slower than one it raced in the ring, on LCP or FCP, by more than this; the next profile in the ring's standings that fits holds it instead, and the card says so. Gaps inside the measurement noise never count.">
              <Box sx={{ mt: 1 }}>
                <Stack direction="row" spacing={1} alignItems="center">
                  <Switch
                    size="small"
                    checked={draft.budgetOn}
                    onChange={(e) => edit({ budgetOn: e.target.checked })}
                    disabled={busy}
                    inputProps={{ "aria-label": "Speed budget" }}
                  />
                  <Typography variant="caption" color="text.secondary">
                    Speed budget
                  </Typography>
                </Stack>
                <Collapse in={draft.budgetOn} unmountOnExit>
                  <Stack direction="row" spacing={1} alignItems="center" sx={{ pl: 1 }} flexWrap="wrap" useFlexGap>
                    <Typography variant="caption" color="text.secondary">
                      At most
                    </Typography>
                    <PctField value={draft.budgetLcp} onChange={(v) => edit({ budgetLcp: v })} disabled={busy} max={200} label="LCP budget" />
                    <Typography variant="caption" color="text.secondary">
                      % slower LCP and
                    </Typography>
                    <PctField value={draft.budgetFcp} onChange={(v) => edit({ budgetFcp: v })} disabled={busy} max={200} label="FCP budget" />
                    <Typography variant="caption" color="text.secondary">
                      % slower FCP than a profile it raced
                    </Typography>
                  </Stack>
                </Collapse>
              </Box>
            </Tooltip>

            <Stack direction="row" spacing={1} justifyContent="flex-end" alignItems="center" sx={{ mt: 1 }}>
              {dirty && (
                <Typography variant="caption" color="warning.main" sx={{ flexGrow: 1 }}>
                  Not applied yet
                </Typography>
              )}
              <Button size="small" onClick={() => setDraft(saved)} disabled={busy || !dirty}>
                Discard
              </Button>
              <Button
                size="small"
                variant="contained"
                color="warning"
                onClick={apply}
                disabled={busy || !dirty}
                startIcon={busy && dirty ? <CircularProgress size={12} /> : undefined}
              >
                Apply
              </Button>
            </Stack>
          </Box>
          )}

          <Divider />

          {/* What the follower actually WRITES is the governing crown — the Verdict's. The
              pooled crown is still shown, demoted, because it is the tracked statistic the
              churn stats count. */}
          <Box>
            <Typography variant="caption" color="text.secondary">
              {noWinner ? "Nothing to follow yet" : followedSource.startsWith("lab") ? "Following · the winner on your PC" : followedSource === "ring"
                ? "Following · the ring's champion"
                : followedSource === "pooled"
                  ? "Following · pooled crown (the ring has decided nothing yet)"
                  : `Following · ${followedSource}`}
            </Typography>
            {followedFp ? (
              <>
                <Typography variant="body2">
                  <Link
                    component={RouterLink}
                    to={`/profiles/${encodeURIComponent(followedFp)}`}
                    onClick={() => setAnchor(null)}
                   
                  >
                    {followedName}
                  </Link>{" "}
                  {/* The chip belongs to the FOLLOWED profile — `on_crown` is computed
                      against the governing target, so pinning it to the pooled crown (as
                      it was) described a profile it wasn't measuring. */}
                  {last?.on_crown === true && (
                    <Chip size="small" label="on the firewall" color="success" variant="outlined" />
                  )}
                  {last?.on_crown === false && (
                    <Chip size="small" label="firewall elsewhere" color="warning" variant="outlined" />
                  )}
                </Typography>
                <FastestGapLine gaps={followedFp ? legGaps.gaps[followedFp] : null} fastest={legGaps.fastest} />
                {/* The settings that name stands for — kept, demoted, clamped. A summary is
                    what you read once you already know which profile you are looking at. */}
                {followedName !== followedLabel && followedLabel && (
                  <Typography
                    variant="caption"
                    color="text.disabled"
                    title={followedLabel}
                    sx={{
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                    }}
                  >
                    {followedLabel}
                  </Typography>
                )}
                {/* The other verdict, when it names someone else. Saying it outright is the
                    point: the churn stats and the change list below are all about THIS
                    profile, which is not the one on the firewall. */}
                {pooledDiffers && (
                  <Typography variant="caption" color="warning.main" display="block">
                    Pooled crown is{" "}
                    {last?.crown_name || last?.crown_label || last?.crown_fingerprint} — tracked
                    below, not followed.
                  </Typography>
                )}
              </>
            ) : (
              <Typography variant="body2" color="text.secondary">
                {noWinner ? "Your settings stay as they are until your PC has tested two profiles back to back." : stats?.current_crown_name ||
                  stats?.current_crown_label ||
                  stats?.current_crown_fingerprint ||
                  "No confident crown yet"}
              </Typography>
            )}
            <Typography variant="caption" color="text.disabled">
              Last check: {info?.status.last_check_at ? fmtTimeShort(info.status.last_check_at) : "—"}
              {last?.apply_skipped && !noWinner ? ` · ${last.apply_skipped}` : ""}
              {last?.error ? ` · ${last.error}` : ""}
            </Typography>
          </Box>

          {/* Churn stats: how often does the best profile change? */}
          {!pcDecides && <Box>
            <Typography variant="caption" color="text.secondary">
              Crown stability
            </Typography>
            {stats && stats.tracked_since ? (
              <>
                <Typography variant="body2">
                  Changed <b>{stats.changes_7d}×</b> in 7 days ({stats.changes_24h}× in 24 h,{" "}
                  {stats.changes_30d}× in 30 days)
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Median reign {fmtHours(stats.median_reign_hours)} · current reign{" "}
                  {fmtHours(stats.current_reign_hours)}
                  {stats.changes_per_day != null ? ` · ${stats.changes_per_day}/day` : ""} · tracked
                  since {fmtTimeShort(stats.tracked_since)}
                </Typography>
              </>
            ) : (
              <Typography variant="body2" color="text.secondary">
                No crown observations yet — stats appear after the first check.
              </Typography>
            )}
          </Box>}

          {/* Recent crown changes */}
          {!pcDecides && changes.length > 0 && (
            <Box>
              <Typography variant="caption" color="text.secondary">
                Recent changes
              </Typography>
              <Stack spacing={0.5} sx={{ mt: 0.5 }}>
                {changes.map((e) => (
                  <Typography key={e.id} variant="caption" sx={{ display: "block" }}>
                    {fmtTimeShort(e.created_at)} ·{" "}
                    {e.previous_fingerprint
                      ? `${e.previous_name || e.previous_label || e.previous_fingerprint} → ${
                          e.name || e.label || e.fingerprint
                        }`
                      : `tracking started (${e.name || e.label || e.fingerprint})`}
                    {e.applied && (
                      <Chip
                        size="small"
                        label="applied"
                        color="success"
                        variant="outlined"
                        sx={{ ml: 0.5, height: 16, fontSize: "0.65rem" }}
                      />
                    )}
                    {e.error && (
                      <Chip
                        size="small"
                        label="apply failed"
                        color="error"
                        variant="outlined"
                        sx={{ ml: 0.5, height: 16, fontSize: "0.65rem" }}
                      />
                    )}
                  </Typography>
                ))}
              </Stack>
            </Box>
          )}

          <Stack direction="row" spacing={1} justifyContent="flex-end">
            <Button
              size="small"
              onClick={syncNow}
              disabled={busy}
              startIcon={busy ? <CircularProgress size={12} /> : undefined}
            >
              Check now
            </Button>
          </Stack>
        </Stack>
      </Popover>

      <Snackbar
        open={!!snack}
        autoHideDuration={6000}
        onClose={() => setSnack(null)}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      >
        {snack ? (
          <Alert severity={snack.sev} variant="filled" onClose={() => setSnack(null)}>
            {snack.msg}
          </Alert>
        ) : undefined}
      </Snackbar>
    </>
  );
}

// ── Who decides, and the draft ──────────────────────────────────────────────────

/** Who decides the crown: the ring, under every methodology. Read-only, because changing
 * it is publishing a new methodology, not a setting. */
const CROWN_MEASURE_LABEL: Record<CrownMeasure, string> = {
  speed_smoothness: "Speed plus smoothness",
  fastest_on_paper: "Fastest on paper",
};

const CROWN_MEASURE_HELP: Record<CrownMeasure, string> = {
  speed_smoothness: "Each round is scored on first paint, main content and delivery cadence.",
  fastest_on_paper: "Each round is scored on first paint and main content time alone.",
};

/** What the overnight ring scores head to head. Pick one, then Apply: applying publishes
 * the methodology with that Overall (a new scale, so history re-grades). */
function CrownMeasurePick({
  current,
  busy,
  onApply,
}: {
  current: CrownMeasure;
  busy: boolean;
  onApply: (m: CrownMeasure) => void;
}) {
  const [picked, setPicked] = useState<CrownMeasure>(current);
  useEffect(() => setPicked(current), [current]);
  return (
    <Box sx={{ mt: 1 }}>
      <Typography variant="caption" color="text.secondary">
        What the ring scores head to head
      </Typography>
      <RadioGroup
        value={picked}
        onChange={(e) => setPicked(e.target.value as CrownMeasure)}
        aria-label="What the ring scores head to head"
      >
        {(Object.keys(CROWN_MEASURE_LABEL) as CrownMeasure[]).map((m) => (
          <FormControlLabel
            key={m}
            value={m}
            disabled={busy}
            control={<Radio size="small" />}
            label={
              <Box>
                <Typography variant="body2">
                  {CROWN_MEASURE_LABEL[m]}
                  {m === current ? " (current)" : ""}
                </Typography>
                {picked === m && (
                  <Typography variant="caption" color="text.secondary">
                    {CROWN_MEASURE_HELP[m]}
                  </Typography>
                )}
              </Box>
            }
          />
        ))}
      </RadioGroup>
      {picked !== current && (
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 0.5 }}>
          <Button size="small" variant="contained" disabled={busy} onClick={() => onApply(picked)}>
            Apply
          </Button>
          <Typography variant="caption" color="text.secondary">
            Publishes a new methodology version. Runs re-grade and past ring rounds are re-read on
            this measure; past match results stand. A running ring restarts its open matches.
          </Typography>
        </Stack>
      )}
    </Box>
  );
}

function MethodologyJudges({
  j,
  busy,
  onAllowUnshaped,
  onMeasure,
}: {
  j: CrownJudgement;
  busy: boolean;
  onAllowUnshaped: (allow: boolean) => void;
  onMeasure: (m: CrownMeasure) => void;
}) {
  const short = j.version.replace(/^speed-smoothness-/, "");
  const b = j.speed_budget;
  return (
    <Box>
      <Typography variant="caption" color="text.secondary">
        Who decides the crown · methodology {short}
      </Typography>
      <Typography variant="body2" sx={{ mt: 0.5 }}>
        {`The overnight ring's champion (${j.ring_crown_rule} rule${j.ring_min_margin > 0 ? `, wins by ${j.ring_min_margin} pts or more` : ", a win is a win"}). A draw leaves the crown where it is.`}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
        {b.enabled
          ? `Kept within the speed budget: at most ${b.lcp_pct}% slower LCP and ${b.fcp_pct}% slower FCP than a profile it raced, judged on head-to-head milliseconds.`
          : "No speed budget."}{" "}
      </Typography>
      {j.source === "methodology" ? (
        <>
          <Tooltip title="SQM off always races in the ring. This decides whether it may win the crown. SQM is what protects the link when it is saturated or chatty, so it is off by default. Flipping it publishes the methodology with this one change; scores carry over.">
            <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 0.5 }}>
              <Switch
                size="small"
                checked={j.allow_unshaped_crown}
                disabled={busy}
                onChange={(e) => onAllowUnshaped(e.target.checked)}
                inputProps={{ "aria-label": "SQM off may hold the crown" }}
              />
              <Typography variant="caption" color="text.secondary">
                SQM off may hold the crown
              </Typography>
            </Stack>
          </Tooltip>
          <CrownMeasurePick current={j.crown_measure} busy={busy} onApply={onMeasure} />
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
            The rest are part of the methodology, so changing them means publishing a new version.
          </Typography>
        </>
      ) : (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
          This methodology states no judgement of its own, so the ring's rules and the speed
          budget below come from the settings.
        </Typography>
      )}
    </Box>
  );
}

type Draft = {
  budgetOn: boolean;
  budgetLcp: string;
  budgetFcp: string;
};

function draftFrom(info: CrownFollowStatus | null): Draft {
  const budget = info?.config.speed_budget ?? { enabled: true, lcp_pct: 20, fcp_pct: 25 };
  return {
    budgetOn: budget.enabled,
    budgetLcp: String(budget.lcp_pct),
    budgetFcp: String(budget.fcp_pct),
  };
}

function sameDraft(a: Draft, b: Draft): boolean {
  return (
    a.budgetOn === b.budgetOn &&
    Number(a.budgetLcp) === Number(b.budgetLcp) &&
    Number(a.budgetFcp) === Number(b.budgetFcp)
  );
}

function validateDraft(d: Draft): string | null {
  const inRange = (v: string, max: number) => {
    const n = Number(v);
    return v.trim() !== "" && Number.isFinite(n) && n >= 0 && n <= max;
  };
  if (d.budgetOn && (!inRange(d.budgetLcp, 200) || !inRange(d.budgetFcp, 200)))
    return "A speed budget must be between 0 and 200%.";
  return null;
}

function PctField(props: {
  value: string;
  onChange: (v: string) => void;
  disabled: boolean;
  max: number;
  label: string;
}) {
  return (
    <TextField
      size="small"
      type="number"
      value={props.value}
      onChange={(e) => props.onChange(e.target.value)}
      disabled={props.disabled}
      inputProps={{
        min: 0,
        max: props.max,
        step: 1,
        "aria-label": props.label,
        style: { width: 44, padding: "2px 6px", fontSize: 12 },
      }}
    />
  );
}
