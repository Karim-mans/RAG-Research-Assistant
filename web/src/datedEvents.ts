import type { DatedEvent } from "./types";

// An event Karim accepted (scripts/dated_events/review.py), with the short name and the level he gave it.
export type ApprovedEvent = DatedEvent & { label: string; importance: "major" | "significant" | "context" };

// The selector's three choices and the levels each one shows.
const VISIBLE = {
  major: ["major"],
  major_and_significant: ["major", "significant"],
  all: ["major", "significant", "context"],
};
export type Visibility = keyof typeof VISIBLE;

// The events a view shows on a past day. The normal view holds only those whose document was available by then; one of
// unknown availability never counts as known. Looking back adds the rest, marked later. The selector only narrows this.
export function eventsAt(
  events: ApprovedEvent[],
  { asOf, lookingBack = false, visibility = "major_and_significant" }:
    { asOf: string; lookingBack?: boolean; visibility?: Visibility },
) {
  return events
    .filter((event) => VISIBLE[visibility].includes(event.importance))
    .map((event) => ({ event, later: event.availability === "unknown" || event.published_on > asOf }))
    .filter(({ later }) => lookingBack || !later);
}
