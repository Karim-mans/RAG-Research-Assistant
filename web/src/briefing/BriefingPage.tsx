// A briefing's own page, at the address that names its day, and the list of every published briefing. Both read only the
// published files, so they open while the API is stopped. A day with no briefing (never published, or publishing off)
// reads the same however the address was reached.
import { useEffect, useState } from "react";
import { dayName } from "../chart/model";
import { LoadProblem } from "../LoadProblem";
import { RecordPage } from "../RecordPage";
import { AboutBriefing, BriefingItems } from "./BriefingItems";
import { briefingPath, readBriefing, readList, type Briefing, type Listed } from "./briefing";

type Loaded<T> = { status: "loading" } | { status: "found"; data: T } | { status: "failed"; error: unknown };

function useLoaded<T>(read: () => Promise<T>, key: string): Loaded<T> {
  const [loaded, setLoaded] = useState<Loaded<T> & { key?: string }>({ status: "loading" });
  useEffect(() => {
    let current = true;
    read().then(data => current && setLoaded({ status: "found", data, key }),
      error => current && setLoaded({ status: "failed", error, key }));
    return () => { current = false; };
  }, [key]); // `read` is a new function each render; `key` names what it reads.
  return loaded.key === key ? loaded : { status: "loading" };
}

const capitalised = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

export function BriefingPage({ day, leave }: { day: string; leave?: (path: string) => void }) {
  const loaded = useLoaded(() => readBriefing(day), day);
  if (loaded.status === "loading") return <main className="ledger record"><div className="record-body" /></main>;
  if (loaded.status === "failed") return (
    <RecordPage title="Energy briefing" intro="A day’s energy briefing, opened by its link.">
      <LoadProblem error={loaded.error} otherwise="This briefing could not be loaded. Please try again later." />
    </RecordPage>
  );
  const briefing: Briefing | null = loaded.data;
  if (!briefing) return (
    <RecordPage title="No briefing for this day" intro="No briefing has been published at this address.">
      <p><a href="/briefings">All briefings</a></p>
    </RecordPage>
  );
  const link = `${window.location.origin}${briefingPath(briefing.date)}`;
  return (
    <RecordPage title={`Energy briefing, ${dayName(briefing.date)}`}
      intro="What was new in energy that day and why it matters, each item with the sources and quotes it rests on.">
      <p className="section-date">
        Published {dayName(briefing.published_at.slice(0, 10))}, {briefing.published_at.slice(11, 16)} UTC, from
        documents and figures published up to {dayName(briefing.cutoff.slice(0, 10))}.
      </p>
      <AboutBriefing />
      <BriefingItems briefing={briefing} items={briefing.items} open leave={leave} />
      <p>Link to this briefing: <a href={briefingPath(briefing.date)}>{link}</a></p>
      <p><a href="/briefings">All briefings</a></p>
    </RecordPage>
  );
}

export function BriefingsPage() {
  const loaded = useLoaded<Listed[]>(readList, "list");
  const intro = "One short account a day of what is new in energy and why it matters, written by AI from checked sources.";
  if (loaded.status === "loading") return <main className="ledger record"><div className="record-body" /></main>;
  return (
    <RecordPage title="Energy briefings" intro={intro}>
      <AboutBriefing />
      {loaded.status === "failed"
        ? <LoadProblem error={loaded.error} otherwise="The list of briefings could not be loaded. Please try again later." />
        : loaded.data.length === 0 ? <p>No briefing has been published yet.</p> : (
          <ul className="briefing-list">
            {loaded.data.map(entry => (
              <li key={entry.date}>
                <a href={briefingPath(entry.date)}>{dayName(entry.date)}</a>
                {" · "}{entry.items === 1 ? "1 item" : `${entry.items} items`}
                {entry.topics.length > 0 && ` · ${entry.topics.map(capitalised).join(", ")}`}
              </li>
            ))}
          </ul>
        )}
    </RecordPage>
  );
}
