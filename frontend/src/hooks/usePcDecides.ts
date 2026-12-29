import { useEffect, useState } from "react";
import { api } from "../api/client";

const KEPT = "pcDecides";

/** Does the PC decide the crown (`lab.decides_crown`)? Then every NAS score is an old score.
 *  The last answer stands until the new one lands or when it can't be read, so a page asks for the
 *  right results the first time. */
export function usePcDecides(): boolean {
  const [decides, setDecides] = useState(() => localStorage.getItem(KEPT) === "1");
  useEffect(() => {
    let live = true;
    api
      .labStatus()
      .then((s) => {
        localStorage.setItem(KEPT, s.decides_crown ? "1" : "0");
        if (live) setDecides(s.decides_crown);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);
  return decides;
}
