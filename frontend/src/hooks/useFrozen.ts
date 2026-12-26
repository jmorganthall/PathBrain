import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { FrozenKind, FrozenTool } from "../api/types";

// Which overlapping tools are frozen (may not start a session). One read shared by every
// button on a page; `reloadFrozen` re-reads it after a switch changes. The server refuses a
// frozen start whatever the page shows, so until the read lands nothing is marked frozen.
let shared: Promise<FrozenTool[]> | null = null;
const listeners = new Set<() => void>();

function read(): Promise<FrozenTool[]> {
  if (!shared) {
    shared = api
      .frozenTools()
      .then((r) => r.tools)
      .catch((e) => {
        shared = null; // a failed read is asked again, never remembered
        throw e;
      });
  }
  return shared;
}

export function reloadFrozen(): void {
  shared = null;
  listeners.forEach((fn) => fn());
}

export function useFrozen(): { tools: FrozenTool[]; frozen: (kind: FrozenKind) => boolean } {
  const [tools, setTools] = useState<FrozenTool[]>([]);
  useEffect(() => {
    let live = true;
    const load = () => {
      read()
        .then((t) => live && setTools(t))
        .catch(() => undefined);
    };
    load();
    listeners.add(load);
    return () => {
      live = false;
      listeners.delete(load);
    };
  }, []);
  const frozen = useCallback((kind: FrozenKind) => tools.some((t) => t.kind === kind && t.frozen), [tools]);
  return { tools, frozen };
}
