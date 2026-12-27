// The card an event's marker opens on the replay's chart: a photograph where a free one fits, the event's name and day,
// what happened in a sentence or two (eventNotes.ts) and, once pressed, the documents that say so. EIA's own sentence
// stays in the list under the chart (EventList.tsx).
import { useEffect, useRef } from "react";
import { dayName } from "../chart/model";
import { isMajor, type ShownEvent } from "../datedEvents";
import { EVENT_NOTES, type EventNote } from "./eventNotes";

export function EventCard({ event, knownThen, held, focused, onClose, left, top, width, notes = EVENT_NOTES }: ShownEvent & {
  /** Pressed, so it stays open and its links can be followed; else it only follows the pointer or the keyboard. */
  held: boolean;
  /** Opened from the keyboard, so the keyboard goes on from it. */
  focused: boolean;
  onClose: () => void;
  left: number; top: number; width: number;
  notes?: Record<string, EventNote>;
}) {
  const card = useRef<HTMLElement>(null);
  useEffect(() => { if (held && focused) card.current?.focus(); }, [held, focused, event.id]);
  // While EIA's words may not be quoted, neither may a retelling of them be shown.
  const note = event.quote === null ? undefined : notes[event.id];
  const inside = (
    <>
      {note?.photo && (
        <figure>
          <img src={note.photo.src} alt={note.photo.alt} />
          <figcaption>{note.photo.caption} {held ? <a href={note.photo.url}>{note.photo.credit}</a> : note.photo.credit}</figcaption>
        </figure>
      )}
      <p className="event-card-name">{event.label}</p>
      <p className="event-card-day">{isMajor(event) && <strong>Major event</strong>} {dayName(event.day)}</p>
      {!knownThen && <p className="event-card-late">Not known at this step</p>}
      {note ? <p>{note.text}</p> : event.quote && <p>“{event.quote}”</p>}
    </>
  );
  const place = { left, top, width };
  // Until it is pressed, the marker's own label says enough to a screen reader.
  if (!held) return <div className="event-card" aria-hidden="true" style={place}>{inside}</div>;
  return (
    <section ref={card} className="event-card held" aria-label="Chosen event" tabIndex={-1} style={place}
      onKeyDown={press => { if (press.key === "Escape") onClose(); }}>
      <div role="status">{inside}</div>
      <div className="event-card-foot">
        <p>
          {note?.sources.length ? "Sources:" : "Source:"}{" "}
          {[{ name: "EIA", url: event.url }, ...(note?.sources ?? [])].map(({ name, url }) => <a key={url} href={url}>{name}</a>)}
        </p>
        <button type="button" onClick={onClose}>Close</button>
      </div>
    </section>
  );
}
