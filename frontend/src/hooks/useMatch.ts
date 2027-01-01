// What a match a person starts looks like now, looked up again while the page is open, and its buttons.
import { useCallback, useEffect, useState } from "react";

const POLL_MS = 15_000;

/** `read` has to stay the same function from render to render. */
export function useMatch<T>(read: () => Promise<T>) {
  const [view, setView] = useState<T | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      const now = await read();
      setView(() => now);
    } catch {
      /* the page already says when PathBrain doesn't answer */
    }
  }, [read]);
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(t);
  }, [refresh]);
  const send = async (what: () => Promise<T>) => {
    setSaving(true);
    setError(null);
    try {
      const now = await what();
      setView(() => now);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't do that");
    } finally {
      setSaving(false);
    }
  };
  return { view, saving, error, send };
}
