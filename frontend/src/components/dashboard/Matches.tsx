// The head-to-heads your PCs have played: who is ahead of whom and by how many ms. Who is ahead is
// the server's answer.
import { useState } from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Link from "@mui/material/Link";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router-dom";

import type { LabHeadToHead, LabMatchups } from "../../api/types";
import { scoredOn } from "../../utils/matchScore";
import { GAP_COLOR, toMatch, type Match } from "../BestProfile";
import { count, ROLE_COLOR, roleOf, type Cast } from "./shared";

/** Rows shown before "Show all". */
const FIRST = 4;
const PAINTS = ["FCP", "LCP"];

interface Told { me: string; match: Match; key: string }

/** One match, told from the side of whoever is ahead. */
function tell(h: LabHeadToHead): Told {
  const me = h[h.leader ?? "a"];
  return { me, match: toMatch(h, me), key: `${h.a}|${h.b}` };
}

const VERB: Record<Match["result"], string> = { won: "leads", lost: "trails", even: "is level with" };

export default function Matches({ met, cast, nameOf }: { met: LabMatchups; cast: Cast; nameOf: (fp: string) => string }) {
  const [all, setAll] = useState(false);
  const told = met.matchups.map(tell).sort((x, y) => y.match.pairs - x.match.pairs);
  const shown = all ? told : told.slice(0, FIRST);

  const Name = ({ fp }: { fp: string }) => {
    const role = roleOf(fp, cast);
    return <Box component="span" sx={{ fontWeight: 600, color: role ? ROLE_COLOR[role] : "text.primary" }}>{nameOf(fp)}</Box>;
  };

  return (
    <Card sx={{ height: "100%" }}>
      <CardContent>
        <Typography variant="h6" component="h2">Head-to-heads</Typography>
        <Typography variant="body2" color="text.secondary">
          {told.length
            ? `${count(told.length, "match", "matches")} so far. ${met.days ? `Last ${count(met.days, "day")}` : "Every pair counts"}. Scored on ${scoredOn(met.matchups[0])}.`
            : "No two profiles have been tested back to back on a PC yet. A match starts when all-day testing or the night runs two of them one after the other."}
        </Typography>
        <Box component="ul" sx={{ m: 0, mt: told.length ? 1.5 : 0, p: 0, listStyle: "none" }}>
          {shown.map(({ me, match, key }) => {
            return (
              <Box component="li" key={key} sx={{ py: 1.25, borderTop: 1, borderColor: "divider" }}>
                <Typography sx={{ overflowWrap: "anywhere", lineHeight: 1.4 }}>
                  <Name fp={me} /> <Box component="span" sx={{ color: match.result === "won" ? "success.main" : "text.secondary" }}>{VERB[match.result]}</Box> <Name fp={match.other} />
                </Typography>
                <Typography variant="body2" sx={{ mt: 0.25, fontVariantNumeric: "tabular-nums" }}>
                  {match.gaps.map((g, i) => g && (
                    <Box component="span" key={PAINTS[i]} sx={{ mr: 2, whiteSpace: "nowrap" }}>
                      <Box component="span" sx={{ color: "text.secondary" }}>{PAINTS[i]} </Box>
                      <Box component="span" sx={{ color: GAP_COLOR[g.call], fontWeight: g.call === "unclear" ? 400 : 600 }}>{g.size} {g.word}</Box>
                    </Box>
                  ))}
                </Typography>
                <Typography variant="body2" color="text.secondary" sx={{ mt: 0.25 }}>
                  {count(match.pairs, "pair")}
                </Typography>
              </Box>
            );
          })}
        </Box>
        <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", columnGap: 2, mt: 1 }}>
          {told.length > FIRST && (
            <Button size="small" sx={{ ml: -0.5 }} aria-expanded={all} onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${told.length}`}</Button>
          )}
          <Link component={RouterLink} to="/duels" variant="body2">See who is tested next</Link>
        </Box>
      </CardContent>
    </Card>
  );
}
