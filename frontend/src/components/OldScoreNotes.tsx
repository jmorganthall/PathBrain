// Everything the NAS's own scoring has to say about itself, in one closed section: a title per
// note, its detail under it. Each note is listed only while it applies.
import type { ReactNode } from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router-dom";

import type { MetricSaturation, SeededField, SettingsImpact, SettingsProfilesResponse } from "../api/types";
import { FoldCard } from "./Explain";
import FrozenNotice from "./FrozenNotice";
import RetiredScoresNotice from "./RetiredScoresNotice";

interface Props {
  /** The PC's head-to-heads decide the crown, so these scores no longer do. */
  retired: boolean;
  impact: SettingsImpact | null;
  saturation: MetricSaturation[];
  seeded: SeededField | null;
  fading: SettingsProfilesResponse["crown_fading"];
  weather: SettingsProfilesResponse["weather_crown_suspect"];
  host: SettingsProfilesResponse["host_crown_suspect"];
  ranking: "fused" | "ring" | "pooled";
  sources: { fused: number; shrunk: number; pooled: number } | null;
  ringRated: number;
  poolSeeded: number;
  /** Starts a challenger race, or null while that can't be done. */
  onRace: (() => void) | null;
}

interface Note { title: string; body: ReactNode; race?: boolean }

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

function notesOf({ impact, saturation, seeded, fading, weather, host, ranking, sources, ringRated, poolSeeded }: Props): Note[] {
  const out: Note[] = [];
  if (fading) {
    out.push({
      title: "The top profile's recent runs are worse than its record", race: true,
      body: <>{fading.label}: median {fading.recent} over its last {fading.recent_n} runs, against {fading.prior} before. Test it again before you trust its rank.</>,
    });
  }
  if (weather) {
    out.push({
      title: "The top profile may owe its rank to good network conditions", race: true,
      body: <>{weather.label} does better than others tested in the same conditions (+{weather.delta_median}), but not in the plain ranking.</>,
    });
  }
  if (host) {
    const at = (v: number | null | undefined) => (v == null ? "no score" : v.toFixed(2));
    out.push({
      title: "The top profile may owe its rank to a faster measuring machine", race: true,
      body: <>With the machine&apos;s speed taken out, {host.name ?? host.label} scores {at(host.overall_host_adjusted)} against {at(host.crown_overall_host_adjusted)} for {host.crown_name ?? host.crown_label}.</>,
    });
  }
  const flat = saturation.filter((s) => s.flagged);
  if (flat.length > 0) {
    out.push({
      title: `${flat.map((s) => s.label).join(", ")} can't tell your profiles apart`,
      body: (
        <>
          Most profiles score about 100, because the &ldquo;best&rdquo; mark is too easy to reach.
          {flat.map((s) => (
            <Box key={s.key} sx={{ mt: 0.5 }}>
              {s.label}: {Math.round(s.saturated_fraction * 100)}% of {plural(s.profiles, "profile")} reach {s.best}{s.unit}.{" "}
              {s.suggested_best != null && (
                <Button size="small" component={RouterLink}
                  to={`/methodology?reanchor=${encodeURIComponent(s.key)}&best=${s.suggested_best}&saturated=${flat.length}`}>
                  Move it to {s.suggested_best}{s.unit}
                </Button>
              )}
            </Box>
          ))}
        </>
      ),
    });
  }
  if (impact?.changed && impact.delta_pct != null) {
    const verdict = impact.enough_data === false
      ? `Too early to call: ${impact.before?.iterations ?? 0} and ${impact.after?.iterations ?? 0} iterations, and each side needs ${impact.min_iterations ?? 15}.`
      : impact.significant ? "That is more than your threshold." : `That is under your ${impact.threshold_pct}% threshold.`;
    out.push({
      title: `Median Overall is ${(impact.delta_abs ?? 0) >= 0 ? "up" : "down"} ${Math.abs(impact.delta_pct)}% since the settings changed`,
      body: <>{impact.before?.name ?? impact.before?.label} ({impact.before?.median}) to {impact.after?.name ?? impact.after?.label} ({impact.after?.median}). {verdict}</>,
    });
  }
  if (seeded) {
    out.push({
      title: seeded.current_crown
        ? `${plural(seeded.profiles_without_data, "profile")} not measured under the current scoring yet`
        : "No profile has a comparable run under the current scoring yet",
      body: (
        <>
          Until then they are tested in the order {seeded.version} ranked them
          {seeded.best_name ? `, where ${seeded.best_name} was best${seeded.best_prior_overall != null ? ` (${seeded.best_prior_overall.toFixed(1)})` : ""}` : ""}.
          Those scores only set the order. They never count here.
        </>
      ),
    });
  }
  if (ranking === "fused" && sources) {
    out.push({
      title: "How the rows are ordered",
      body: <>{plural(sources.fused, "profile")} by all runs and head-to-head rounds together, {sources.shrunk} by all runs, pulled toward the average when there are few{sources.pooled > 0 ? `, and ${sources.pooled} by the plain median` : ""}.</>,
    });
  } else if (ranking === "ring" && (ringRated > 0 || poolSeeded > 0)) {
    out.push({ title: "How the rows are ordered", body: <>{plural(ringRated, "profile")} by the NAS&apos;s head-to-head results first, then {poolSeeded} by Overall.</> });
  }
  return out;
}

export default function OldScoreNotes(props: Props) {
  const { retired, onRace } = props;
  const notes = notesOf(props);
  if (!retired && notes.length === 0) return <FrozenNotice kinds={["race", "refresh", "profile_test"]} />;
  return (
    <FoldCard title={retired ? "Old NAS scores" : "About these scores"}
      summary={retired
        ? `They no longer pick the winner.${notes.length ? ` ${plural(notes.length, "note")}.` : ""}`
        : `${notes[0].title}${notes.length > 1 ? `, and ${notes.length - 1} more` : ""}`}>
      {retired && <RetiredScoresNotice />}
      <Stack spacing={2} sx={{ mb: 2 }}>
        {notes.map((n) => (
          <Box key={n.title}>
            <Typography variant="body2" component="h3" sx={{ fontWeight: 700 }}>{n.title}</Typography>
            <Typography variant="body2" color="text.secondary" component="div" sx={{ mt: 0.25, maxWidth: "75ch" }}>{n.body}</Typography>
            {n.race && onRace && <Button size="small" sx={{ ml: -0.5 }} onClick={onRace}>Race challengers</Button>}
          </Box>
        ))}
      </Stack>
      <FrozenNotice kinds={["race", "refresh", "profile_test"]} />
    </FoldCard>
  );
}
