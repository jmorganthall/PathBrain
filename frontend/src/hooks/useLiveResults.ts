import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import type { ResultsRunning, ResultsSource, ResultsTable } from "../api/types";

const POLL_MS = 5_000;

/** The page-load results, kept current: the test in progress is asked for every few seconds,
 *  and `onLanded` runs when it ends or gives way to the next one, which is when there are new
 *  numbers to read. `source` null lets PathBrain choose. Earlier tests are read in a few at a time, only while nothing is measuring. */
export function useLiveResults(source: ResultsSource | null, onLanded: (run: ResultsRunning) => void) {
  const [table, setTable] = useState<ResultsTable | null>(null);
  const [running, setRunning] = useState<ResultsRunning | null>(null);
  const [failed, setFailed] = useState(false);
  const last = useRef<ResultsRunning | null>(null);
  const landed = useRef(onLanded);
  landed.current = onLanded;

  const wanted = useRef(source);
  wanted.current = source;

  const reload = useCallback(async (): Promise<ResultsTable | null> => {
    try {
      const t = await api.resultsTable(source);
      if (wanted.current !== source) return null; // the reader switched while this was on its way
      setTable(t);
      setFailed(false);
      return t;
    } catch {
      setFailed(true); // the page keeps the numbers it has, and says so
      return null;
    }
  }, [source]);

  useEffect(() => {
    void reload();
    const ask = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const now = await api.resultsRunning();
        const before = last.current;
        last.current = now;
        setRunning(now);
        if (before && before.run_id !== now?.run_id) landed.current(before);
      } catch {
        /* the next poll asks again */
      }
    };
    void ask();
    const id = window.setInterval(ask, POLL_MS);
    return () => window.clearInterval(id);
  }, [reload]);

  const unread = table?.unread_tests ?? 0;
  const idle = running == null;
  const unreadBefore = useRef(0);
  useEffect(() => {
    // Nothing is read in while a session is measuring, so ask seldom when the last ask got nowhere.
    const stuck = unread === unreadBefore.current;
    unreadBefore.current = unread;
    if (!unread || !idle) return;
    const id = window.setTimeout(() => void reload(), stuck ? 60_000 : 1_000);
    return () => window.clearTimeout(id);
  }, [table, unread, idle, reload]);

  return { table, running, failed, reload };
}
