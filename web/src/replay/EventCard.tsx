// The small card an event's marker shows on the replay's chart: a picture of what kind of event it is, its name, level and
// day, and the start of EIA's sentence. The full sentence and its source open under the chart (EventList.tsx).
import type { ReactNode } from "react";
import { dayName } from "../chart/model";
import { LEVEL_NAMES, type ShownEvent } from "../datedEvents";

// The picture goes by the words of the short name Karim gave the event, the first kind that fits. It is only a picture:
// it says nothing of the event's importance, and nothing on the page is worked out from it. 24 by 24.
const KINDS: { name: string; words: RegExp; picture: ReactNode }[] = [
  { name: "conflict", words: /\b(strikes?|attacks?|military|war|missiles?|drones?)\b/i,
    picture: <path d="M12 2.5l2.2 5.2 5.3-2.3-2.3 5.3 5.3 2.3-5.3 1.9 2.1 5.1-5-2.3-2.3 5-2.1-5.1-5.2 2.2 2.2-5.1-5.2-2 5.2-2.1-2.2-5.2 5.2 2.2z" /> },
  { name: "sanctions", words: /\b(sanctions?|embargo|ban|tariffs?)\b/i,
    picture: <><circle cx={12} cy={12} r={8.5} /><path d="M6 6l12 12" /></> },
  { name: "agreement", words: /\b(memorandum|ceasefire|truce|treaty|accord|deal)\b/i,
    picture: <><path d="M6 3h8.5l4 4v14H6z" /><path d="M9 9.5h6M9 13h6M9 17.5c1.5-2 2.5-2 3 0s1.5 0 3-.5" /></> },
  { name: "stocks", words: /\b(strategic|stocks?|storage|reserves?|exchange)\b/i,
    picture: <><path d="M4 8v11h16V8" /><path d="M4 8c0-4 16-4 16 0" /><path d="M4 13h16" /></> },
  { name: "shipping", words: /\b(LNG|vessels?|ships?|shipping|tankers?|cargo|strait|jones act)\b/i,
    picture: <><path d="M3 14h18l-2.5 5h-13z" /><path d="M6 14v-3.5h8V14M16.5 14V6.5h2V14" /></> },
  { name: "output", words: /\b(OPEC\+?|output|production|quotas?|barrels?|oil|crude)(?!\w)/i,
    picture: <><path d="M6 5v14c0 2.5 12 2.5 12 0V5" /><ellipse cx={12} cy={5} rx={6} ry={2} /><path d="M6 10c0 2 12 2 12 0M6 14.5c0 2 12 2 12 0" /></> },
];
const OTHER = { name: "other", picture: <><path d="M4 6h16v14H4zM4 10.5h16M8 3v5M16 3v5" /></> };

export const kindOf = (label: string) => KINDS.find(({ words }) => words.test(label)) ?? OTHER;

export function EventCard({ event, knownThen, left, top, width }: ShownEvent & { left: number; top: number; width: number }) {
  const kind = kindOf(event.label);
  // The marker's own label and the text under the chart say all of this to a screen reader.
  return (
    <div className="event-card" aria-hidden="true" style={{ left, top, width }}>
      <svg className={`event-picture ${event.importance}`} width={36} height={36} viewBox="-6 -6 36 36" data-kind={kind.name}>{kind.picture}</svg>
      <div>
        <p className="event-card-name">{event.label}</p>
        <p className="event-card-day">{LEVEL_NAMES[event.importance]} event, {dayName(event.day)}</p>
      </div>
      {!knownThen && <p className="event-card-late">Not known at this step</p>}
      {event.quote && <p className="event-card-quote">“{event.quote}”</p>}
    </div>
  );
}
