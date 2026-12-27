import type { DatedEvent } from "./types";

export type Importance = "major" | "significant" | "context";
/** A sentence of an edition's report that names the event as a reason for that edition's change in a series. */
export type Reason = { series: string; edition: string; quote: string; url: string; published_on: string };
// An event Karim accepted (scripts/dated_events/review.py), with the short name and the level he gave it, as events.json
// publishes it (scripts/dated_events/events_file.py). Importance, availability and evidence of a cause are three
// separate fields: none is read from another.
export type ApprovedEvent = Omit<DatedEvent, "quote" | "title"> & {
  label: string;
  importance: Importance;
  /** EIA's sentence and its document's title, unchanged; null while EIA's text may not be quoted on the site. */
  quote: string | null;
  title: string | null;
  publisher: string;
  passage_ref: string;
  collected_on: string;
  /** The first day the copy holding the quote counts as public: the document's date, or later for an edited copy. */
  available_on: string;
  /** Only where EIA's own report names the event as a reason for a change; empty otherwise. */
  reasons: Reason[];
};

export const EVENTS_FILE = "events.json";
export const EVENTS_FORMAT = "dated-events-file/1";
export type EventsFile = { format: string; events: ApprovedEvent[]; withheld: string[] | null };

export const LEVELS: Importance[] = ["major", "significant", "context"];
/** The one level the site names: an event that disrupted or changed oil or gas supply on a large scale, or that started,
 * widened or ended a conflict that threatened it. The others are shown without a level. */
export const isMajor = ({ importance }: Pick<ApprovedEvent, "importance">) => importance === "major";

export type Visibility = "major" | "all";
// The selector's two choices and the levels each one shows.
const VISIBLE: Record<Visibility, Importance[]> = {
  major: ["major"],
  all: LEVELS,
};
export const VISIBILITIES = Object.keys(VISIBLE) as Visibility[];
export const DEFAULT_VISIBILITY: Visibility = "all";

/** An event as a view shows it, and whether it was known on the view's day. */
export type ShownEvent = { event: ApprovedEvent; knownThen: boolean };

// The events a view shows on a past day. The normal view holds only those whose copy was available by then: the day an
// edited copy was first seen, not the date it carries. One of unknown availability never counts as known. Looking back
// adds the rest, whose knownThen is false. The selector only narrows this.
export function eventsAt(
  events: ApprovedEvent[],
  { asOf, lookingBack = false, visibility = DEFAULT_VISIBILITY }:
    { asOf: string; lookingBack?: boolean; visibility?: Visibility },
): ShownEvent[] {
  return events
    .filter((event) => VISIBLE[visibility].includes(event.importance))
    .map((event) => ({ event, knownThen: event.availability !== "unknown" && event.available_on <= asOf }))
    .filter(({ knownThen }) => lookingBack || knownThen);
}
