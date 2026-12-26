import { useState } from "react";
import Alert from "@mui/material/Alert";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Typography from "@mui/material/Typography";

import { api } from "../api/client";
import type { FrozenTool } from "../api/types";
import { reloadFrozen, useFrozen } from "../hooks/useFrozen";

/** One switch per overlapping tool. Applies at once, unlike the rest of the page. */
export default function FrozenToolsCard({ onChanged }: { onChanged: (switches: Record<string, boolean>) => void }) {
  const { tools } = useFrozen();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggle = async (tool: FrozenTool, on: boolean) => {
    setBusy(true);
    setError(null);
    try {
      // Turning on a tool that runs through another one turns that one on too.
      const change: Record<string, boolean> = { [tool.kind]: !on };
      if (on && tool.needs) change[tool.needs] = false;
      const saved = await api.updateConfig({ frozen_tools: change });
      onChanged(saved.frozen_tools);
      reloadFrozen();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not change the switch.");
    } finally {
      setBusy(false);
    }
  };

  if (tools.length === 0) return null;
  return (
    <Card sx={{ mb: 2 }}>
      <CardContent>
        <Typography variant="h6">Frozen tools</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          These tools overlap the head-to-head duels, so they start no new sessions while off. Past results stay
          readable. A switch here applies at once, without Save.
        </Typography>
        {error && (
          <Alert severity="error" sx={{ mb: 1 }} onClose={() => setError(null)}>
            {error}
          </Alert>
        )}
        <Stack spacing={1}>
          {tools.map((t) => (
            <FormControlLabel
              key={t.kind}
              control={<Switch checked={!t.frozen} disabled={busy} onChange={(e) => void toggle(t, e.target.checked)} />}
              label={
                <>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    {t.label}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {t.why}
                    {t.needs ? ` Needs ${tools.find((o) => o.kind === t.needs)?.label ?? t.needs}.` : ""}
                  </Typography>
                </>
              }
            />
          ))}
        </Stack>
      </CardContent>
    </Card>
  );
}
