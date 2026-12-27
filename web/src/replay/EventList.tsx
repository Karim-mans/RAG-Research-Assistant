// The dated events of one step: the view and events controls, each event with what happened, its availability and EIA's
// own sentence, and what the page can and cannot say about them. It is given only the events eventsAt kept for the step,
// so nothing in it (a count, an option or an empty place) can tell of a later one.
import { dayName } from "../chart/model";
import { isMajor, VISIBILITIES, type ApprovedEvent, type ShownEvent, type Visibility } from "../datedEvents";
import { EVENT_NOTES } from "./eventNotes";
import { EventMark } from "./ReplayChart";

/** A series' events, or why there are none to give. */
export type EventsState = ApprovedEvent[] | "loading" | "missing" | "failed";

const CHOICES: Record<Visibility, string> = {
  major: "Major only", all: "All events",
};
const NOT_READY = {
  loading: "Loading the dated events…",
  missing: "No dated events are published yet.",
  failed: "The dated events could not be read. Please try again later.",
};

export function EventList({ status, shown, few, lookingBack, visibility, onChange }: {
  status: "ready" | keyof typeof NOT_READY;
  shown: ShownEvent[];
  /** Few events were approved for the series in all; said only when looking back, as it counts later ones. */
  few: boolean;
  lookingBack: boolean;
  visibility: Visibility;
  onChange: (changes: { lookingBack?: boolean; visibility?: Visibility }) => void;
}) {
  return (
    <section className="replay-events" aria-labelledby="replay-events">
      <h3 id="replay-events">{lookingBack ? "Dated events, looking back" : "Dated events known at this step"}</h3>
      <div className="chart-controls explorer-controls">
        <label className="field">
          View
          <select value={lookingBack ? "looking-back" : "normal"} onChange={e => onChange({ lookingBack: e.target.value === "looking-back" })}>
            <option value="normal">As known at this step</option>
            <option value="looking-back">Looking back</option>
          </select>
        </label>
        <label className="field">
          Events
          <select value={visibility} onChange={e => onChange({ visibility: e.target.value as Visibility })}>
            {VISIBILITIES.map(v => <option key={v} value={v}>{CHOICES[v]}</option>)}
          </select>
        </label>
      </div>
      <p className="replay-note">
        {lookingBack
          ? "Looking back adds the events reported after this step, each marked with the day it was published."
          : "Only events reported in a copy that was public by this step’s release are shown."}
      </p>
      {status !== "ready" ? <p>{NOT_READY[status]}</p>
        : shown.length ? <ul className="replay-event-list" aria-label="Events shown">{shown.map(each => <EventItem key={each.event.id} {...each} />)}</ul>
        : <p>{lookingBack ? visibility === "major" ? "No major dated event." : "No dated event." : `No ${visibility === "major" ? "major " : ""}dated event had been reported by this step.`}</p>}
      {few && <p className="replay-note">Few dated events have been approved for this series so far.</p>}
      <p className="replay-note">
        An event shown near a change in the forecast did not necessarily cause it: timing alone is not a cause. An event is
        given as a reason for a change only where the EIA’s own report says so, and that sentence is shown beside the step.
      </p>
      <p className="replay-note">
        Availability says how sure the archive is that the EIA’s sentence was public on the day. Confirmed: the archive held
        that copy then. Estimated: the archive’s copy was collected later, often long after it was published, and carries
        that date or an earlier one with no sign of a later edit; a version edited before it was collected is not known.
        An event whose availability is unknown is never shown as known at the time, only when looking back.
      </p>
      <p className="replay-note">
        Photographs come from US government agencies and are free to use. Some are older than the event, and their captions
        say so. The appearance of US Department of Defense images does not imply or constitute its endorsement.
      </p>
    </section>
  );
}

function Mark({ major, later = false }: { major: boolean; later?: boolean }) {
  return <svg width={20} height={20} aria-hidden="true"><EventMark major={major} x={10} y={10} later={later} /></svg>;
}

const EventName = ({ event, knownThen }: ShownEvent) => (
  <span className="event-name">
    <Mark major={isMajor(event)} later={!knownThen} />
    <span><strong>{event.label}</strong>, {dayName(event.day)}.{isMajor(event) && " Major."}</span>
  </span>
);

/** Closed, an event is its name, its day and whether it was known; opened, EIA's sentence and where it stands. */
function EventItem(each: ShownEvent) {
  return (
    <li className={each.knownThen ? "event" : "event later"}>
      <details>
        <summary>
          <EventName {...each} />
          {!each.knownThen && <span className="event-later">{laterText(each.event)}</span>}
        </summary>
        {each.event.quote && EVENT_NOTES[each.event.id] && <p>{EVENT_NOTES[each.event.id].text}</p>}
        <EventSource event={each.event} />
      </details>
    </li>
  );
}

function EventSource({ event }: { event: ApprovedEvent }) {
  return (
    <>
      {event.quote ? <blockquote>“{event.quote}”</blockquote> : <p>The EIA’s sentence is not shown on this site at present.</p>}
      <p className="source">
        {event.title ?? event.publisher}, published {dayName(event.published_on)}.
        {!event.year_stated && " The sentence gives no year; it is read from the document’s date."}{" "}
        <a href={event.url}>Read it at the EIA</a>
      </p>
      <p className={`event-availability ${event.availability}`}>{availabilityText(event)}</p>
    </>
  );
}

function laterText({ availability, published_on, available_on }: ApprovedEvent) {
  if (availability === "unknown") return `Not known at the time: its availability is unknown. Published ${dayName(published_on)}.`;
  if (available_on !== published_on) {
    return `Published later: dated ${dayName(published_on)}, but this sentence is only in a copy first seen on ${dayName(available_on)}.`;
  }
  return `Published later, on ${dayName(published_on)}.`;
}

function availabilityText({ availability, collected_on }: ApprovedEvent) {
  if (availability === "confirmed") return "Availability confirmed: the archive held this copy when it was published.";
  if (availability === "estimated") {
    return `Availability estimated: the archive’s copy was collected on ${dayName(collected_on)}, later than its date, with no sign of a later edit.`;
  }
  return "Availability unknown: the copy may have been edited after its date, so it is never shown as known at the time.";
}
