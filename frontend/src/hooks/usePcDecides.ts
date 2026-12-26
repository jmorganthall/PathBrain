import { useEffect, useState } from "react";
import { api } from "../api/client";

/** Does the PC decide the crown (`lab.decides_crown`)? Then every NAS score is an old score.
 *  False until the answer lands, or when it can't be read. */
export function usePcDecides(): boolean {
  const [decides, setDecides] = useState(false);
  useEffect(() => {
    let live = true;
    api
      .labStatus()
      .then((s) => live && setDecides(s.decides_crown))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);
  return decides;
}
