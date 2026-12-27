// Words for the PC's head-to-heads. Who is ahead comes from the server (`LabHeadToHead.leader`).
import type { LabHeadToHead } from "../api/types";

export const listed = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

/** What the matches are scored on: the rule someone chose, or the standard one. */
export const scoredOn = (h: LabHeadToHead) => (h.grade.length ? listed(h.judged_on) : "FCP × LCP");
