// The last real briefing, on Home with all its items and on a topic page with those about the topic. On a quiet, late or
// failed night it stays, with its day and a line saying how the last run went (status.json, scripts/daily/sections.py).
// While publishing is off the list is empty, and this takes no room.
import { useEffect, useState } from "react";
import { dayName } from "../chart/model";
import { useSectionRun } from "../SectionDate";
import { AboutBriefing, BriefingItems } from "./BriefingItems";
import { briefingPath, readBriefing, readList, type Briefing } from "./briefing";

/** What a page says of the last nightly run when the briefing shown is not tonight's. */
function notice(state: string | undefined, checked: string | null, day: string) {
  const last = `This is the last briefing, from ${dayName(day)}.`;
  const when = checked ? ` on ${dayName(checked.slice(0, 10))}` : "";
  switch (state) {
    case "nothing_new": return `Sources were checked${when} and nothing important was new. ${last}`;
    case "partly_checked": return `Some sources could not be checked${when}, and nothing important was new in the others. ${last}`;
    case "failed": return `The last update of the briefing failed. ${last}`;
    case "late": return `The briefing is late: its sources have not been checked for more than 36 hours. ${last}`;
    case "partly_updated": return "Some sources could not be checked for this briefing.";
    default: return null;
  }
}

type Read = { briefing: Briefing } | "none" | "failed";

export function LatestBriefing({ topic, leave }: { topic?: string; leave?: (path: string) => void }) {
  const [read, setRead] = useState<Read | null>(null);
  const run = useSectionRun("briefing");
  useEffect(() => {
    let current = true;
    readList()
      .then(async list => {
        // A topic page shows the newest briefing that has an item about it, with that briefing's day.
        const newest = list.find(entry => !topic || entry.topics.includes(topic));
        const briefing = newest && await readBriefing(newest.date);
        return briefing ? { briefing } : "none" as const;
      })
      .catch(() => "failed" as const)
      .then(result => current && setRead(result));
    return () => { current = false; };
  }, [topic]);

  // Nothing published, or not while it loads: the place takes no room. A list that cannot be read hides nothing else.
  if (read === null || read === "none") return null;
  const heading = topic ? "From the energy briefing" : "Energy briefing";
  if (read === "failed") return (
    <section className="briefing" aria-labelledby="briefing-heading">
      <h2 id="briefing-heading">{heading}</h2>
      <p>Could not load the briefing. Please try again later.</p>
    </section>
  );
  const { briefing } = read;
  const items = briefing.items.filter(item => !topic || item.topics.includes(topic));
  const said = run && notice(run.state, run.checked_at, briefing.date);
  return (
    <section className="briefing" aria-labelledby="briefing-heading">
      <h2 id="briefing-heading">{heading}</h2>
      <p className="section-date"><strong>Briefing of {dayName(briefing.date)}</strong></p>
      {said && <p className="briefing-notice">{said}</p>}
      <AboutBriefing />
      <BriefingItems briefing={briefing} items={items} leave={leave} />
      <p className="briefing-links">
        <a href={briefingPath(briefing.date)}>Open this briefing’s own page</a>
        <a href="/briefings">All briefings</a>
      </p>
    </section>
  );
}
