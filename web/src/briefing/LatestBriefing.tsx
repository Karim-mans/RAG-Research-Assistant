// The last real briefing, on Home with all its items and on a topic page with those about the topic. On a quiet, late or
// failed night it stays, with its day and a line saying how the last run went (status.json, scripts/daily/sections.py).
// While publishing is off the list is empty, and this takes no room.
import { useEffect, useState } from "react";
import { dayName } from "../chart/model";
import { Part } from "../Part";
import { useSectionRun } from "../SectionDate";
import { AboutBriefing, BriefingItems } from "./BriefingItems";
import { briefingPath, readBriefing, readList, shownItems, type Briefing } from "./briefing";

/** What a page says of the last nightly run when the briefing shown is not tonight's. */
function notice(state: string | undefined, checked: string | null, day: string) {
  const last = `This is the last briefing, from ${dayName(day)}.`;
  const when = checked ? ` on ${dayName(checked.slice(0, 10))}` : "";
  switch (state) {
    case "nothing_new": return `Sources were checked${when} and nothing important was new. ${last}`;
    case "partly_checked": return `Some sources could not be checked${when}, and nothing important was new in the others. ${last}`;
    case "failed": return `The last update of the briefing failed. ${last}`;
    // Kept back on purpose (publishing off, or no models switched on): neither a failure nor a check that found nothing.
    case "held": return `No new briefing was written${when}. ${last}`;
    case "late": return `The briefing is late: its sources have not been checked for more than 36 hours. ${last}`;
    case "partly_updated": return "Some sources could not be checked for this briefing.";
    default: return null;
  }
}

/** The briefing shown, and the day of the last briefing of all, which a topic page's may be older than. */
export type Read = { briefing: Briefing; last: string } | "none" | "failed";

/** The briefing a page shows: null while it loads, "none" when none is known to be published (or none about the topic). */
export function useLatestBriefing(topic?: string): Read | null {
  const [read, setRead] = useState<Read | null>(null);
  useEffect(() => {
    let current = true;
    // A list that cannot be read names no briefing, and there may be none: the page then says nothing of one.
    readList().catch(() => [])
      .then(async list => {
        // A topic page shows the newest briefing that has an item about it, with that briefing's day; a withdrawn one
        // is in the list only to mark it, and is left out here as it has nothing to show.
        const shown = list.filter(entry => !entry.withdrawn);
        const newest = shown.find(entry => !topic || entry.topics.includes(topic));
        const briefing = newest && await readBriefing(newest.date);
        return briefing ? { briefing, last: shown[0].date } : "none" as const;
      })
      .catch(() => "failed" as const)
      .then(result => current && setRead(result));
    return () => { current = false; };
  }, [topic]);
  return read;
}

export function LatestBriefing({ topic, leave }: { topic?: string; leave?: (path: string) => void }) {
  return <BriefingBlock read={useLatestBriefing(topic)} topic={topic} leave={leave} />;
}

type Props = { read: Read | null; topic?: string; leave?: (path: string) => void };

/** The briefing once read; Home reads it itself, since it decides where the briefing goes. */
export function BriefingBlock(props: Props) {
  return <Part name="The energy briefing"><Block {...props} /></Part>;
}

/** How the last nightly run went for the briefing, whose last one is `last`'s. */
function RunNotice({ last }: { last: string }) {
  const run = useSectionRun("briefing");
  const said = run && notice(run.state, run.checked_at, last);
  return said ? <p className="briefing-notice">{said}</p> : null;
}

function Block({ read, topic, leave }: Props) {
  // Nothing published, or not while it loads: the place takes no room. "failed" is a briefing the list names.
  if (read === null || read === "none") return null;
  const heading = topic ? "From the energy briefing" : "Energy briefing";
  if (read === "failed") return (
    <section className="briefing" aria-labelledby="briefing-heading">
      <h2 id="briefing-heading">{heading}</h2>
      <p>Could not load the briefing. Please try again later.</p>
    </section>
  );
  const { briefing, last } = read;
  const items = shownItems(briefing, topic);
  // The night's notice is about the last briefing of all; a topic page may show an older one, and says so.
  const older = briefing.date !== last && `The last briefing with an item about ${topic} is from ${dayName(briefing.date)}.`;
  return (
    <section className="briefing" aria-labelledby="briefing-heading">
      <h2 id="briefing-heading">{heading}</h2>
      <p className="section-date"><strong>Briefing of {dayName(briefing.date)}</strong></p>
      <Part name="How the last update went"><RunNotice last={last} /></Part>
      {older && <p className="briefing-notice">{older}</p>}
      <AboutBriefing />
      <BriefingItems briefing={briefing} items={items} leave={leave} />
      <p className="briefing-links">
        <a href={briefingPath(briefing.date)}>Open this briefing’s own page</a>
        <a href="/briefings">All briefings</a>
      </p>
    </section>
  );
}
