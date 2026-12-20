import type { DatedEvent } from "./types";

// An event Karim accepted (scripts/dated_events/review.py), with the short name and the level he gave it.
export type Importance = "major" | "significant" | "context";
export type ApprovedEvent = DatedEvent & { label: string; importance: Importance };

export type Visibility = "major" | "major_and_significant" | "all";
// The selector's three choices and the levels each one shows.
const VISIBLE: Record<Visibility, Importance[]> = {
  major: ["major"],
  major_and_significant: ["major", "significant"],
  all: ["major", "significant", "context"],
};

// The events a view shows on a past day. The normal view holds only those whose document was available by then; one of
// unknown availability never counts as known. Looking back adds the rest, whose
// knownThen is false. The selector only narrows this.
export function eventsAt(
  events: ApprovedEvent[],
  { asOf, lookingBack = false, visibility = "major_and_significant" }:
    { asOf: string; lookingBack?: boolean; visibility?: Visibility },
) {
  return events
    .filter((event) => VISIBLE[visibility].includes(event.importance))
    .map((event) => ({ event, knownThen: event.availability !== "unknown" && event.published_on <= asOf }))
    .filter(({ knownThen }) => lookingBack || knownThen);
}
