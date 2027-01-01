// Very different profiles that all race each other, in rounds over a few days.
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { LineUpView } from "../api/types";
import { useMatch } from "../hooks/useMatch";

type Entrant = LineUpView["entrants"][number];

function gap(e: Entrant, measure: "first_paint" | "largest_paint") {
  const g = e.gaps.find((x) => x.measure === measure);
  if (!g) return "—";
  const ms = Math.round(g.faster_ms);
  return ms === 0 ? "level" : `${Math.abs(ms)} ms ${ms > 0 ? "faster" : "slower"}`;
}

export default function LineUp() {
  const { view, saving, error, send } = useMatch(api.lineUp);

  if (!view) return null;
  const open = view.state === "waiting" || view.state === "testing";
  return (
    <Box sx={{ my: 2 }}>
      <Typography variant="body1" component="h2" sx={{ fontWeight: 700 }}>Very different profiles</Typography>
      <Typography variant="body2" color="text.secondary">
        Eight sharply different profiles all race each other, in {view.rounds} rounds of under two hours, up to three a
        day. During a round your whole connection is slower at times, down to 300 Mbit, and runs without shaping for
        about an eighth of it. Your firewall settings go back after each round.
      </Typography>
      <Typography variant="body2" role="status" sx={{ my: 1 }}>
        {view.state === "done" && "All rounds are done. "}
        {(open || view.state === "stopped") && view.entrants.length > 0 &&
          `Round ${view.round} of ${view.rounds}: ${view.matchups} of ${view.matchups_planned} matchups done. `}
        {view.says}
      </Typography>
      {view.entrants.length > 0 && (
        <TableContainer>
          <Typography variant="caption" color="text.secondary">Typical gap to the others, head to head</Typography>
          <Table size="small" aria-label="Each profile against all the others">
            <TableHead>
              <TableRow>
                <TableCell>Profile</TableCell>
                <TableCell>First paint</TableCell>
                <TableCell>Largest paint</TableCell>
                <TableCell align="right">Comparisons</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {view.entrants.map((e) => (
                <TableRow key={e.fingerprint}>
                  <TableCell>
                    {e.name}
                    <Typography variant="caption" color="text.secondary" component="div">{e.what}</Typography>
                    {e.skipped && <Typography variant="caption" color="error" component="div">Out: {e.skipped}</Typography>}
                  </TableCell>
                  <TableCell>{gap(e, "first_paint")}</TableCell>
                  <TableCell>{gap(e, "largest_paint")}</TableCell>
                  <TableCell align="right">{e.compared}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
      <Button variant="outlined" disabled={saving} sx={{ mt: 1 }}
        onClick={() => void send(open ? api.stopLineUp : api.startLineUp)}>{open ? "Stop" : view.state === "stopped" ? "Carry on" : "Start"}</Button>
    </Box>
  );
}
