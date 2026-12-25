// A briefing's own page, at the address that names its day, and the list of every published briefing. Both read only the
// published files, so they open while the API is stopped. A day with no briefing (never published, or publishing off)
// reads the same however the address was reached. A corrected briefing says what changed and when and links to its
// earlier versions, each at its own address; a withdrawn one keeps its address and shows the notice and reason only.
import { useEffect, useState } from "react";
import { dayName } from "../chart/model";
import { LoadProblem } from "../LoadProblem";
import { known } from "../known";
import { Part } from "../Part";
import { RecordPage } from "../RecordPage";
import { AboutBriefing, BriefingItems } from "./BriefingItems";
import { briefingPath, readBriefing, readList, topicName, type Briefing, type Change, type Listed } from "./briefing";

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

/** One change as the page says it, with its day. */
function changeLine(change: Change) {
  const when = dayName(change.at.slice(0, 10));
  if (change.change === "corrected") return `Corrected on ${when}: ${change.note}`;
  if (change.change === "restored") return `Version ${change.from_version} brought back on ${when}.`;
  return `Withdrawn on ${when}: ${change.reason}`;
}

/** What has changed since the briefing was first published, and links to every earlier version. */
function History({ briefing, current }: { briefing: Briefing; current: boolean }) {
  if (briefing.history.length === 0 && current) return null;
  const earlier = Array.from({ length: briefing.version - 1 }, (_, n) => n + 1);
  return (
    <section className="briefing-history" aria-label="Changes to this briefing">
      {!current && (
        <p className="briefing-notice">
          This is version {briefing.version} of this briefing, which has changed since.{" "}
          <a href={briefingPath(briefing.date)}>Read the current version</a>
        </p>
      )}
      {current && (
        <ul>{briefing.history.map(change => <li key={change.version}>{changeLine(change)}</li>)}</ul>
      )}
      {current && earlier.length > 0 && (
        <p>Earlier versions: {earlier.map((number, n) => (
          <span key={number}>{n > 0 && ", "}<a href={briefingPath(briefing.date, number)}>Version {number}</a></span>
        ))}</p>
      )}
    </section>
  );
}

export function BriefingPage({ day, version, leave }: { day: string; version?: number; leave?: (path: string) => void }) {
  const loaded = useLoaded(() => readBriefing(day, version), `${day}/${version ?? ""}`);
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
      <NothingYet />
    </RecordPage>
  );
  const link = `${window.location.origin}${briefingPath(briefing.date)}`;
  if (briefing.withdrawn) return (
    <RecordPage title={`Energy briefing, ${dayName(briefing.date)}`} intro="This briefing has been withdrawn.">
      <p className="briefing-notice">
        This briefing was withdrawn on {dayName(briefing.withdrawn.at.slice(0, 10))}: {briefing.withdrawn.reason}
      </p>
      <p><a href="/briefings">All briefings</a></p>
    </RecordPage>
  );
  return (
    <RecordPage title={`Energy briefing, ${dayName(briefing.date)}`}
      intro="What was new in energy that day and why it matters, each item with the sources and quotes it rests on.">
      <Part name="When this briefing was published"><Published briefing={briefing} /></Part>
      <Part name="The changes to this briefing"><History briefing={briefing} current={version === undefined} /></Part>
      <AboutBriefing />
      <BriefingItems briefing={briefing} items={briefing.items} open leave={leave} followUp={version === undefined} />
      <p>Link to this briefing: <a href={briefingPath(briefing.date)}>{link}</a></p>
      <p><a href="/briefings">All briefings</a></p>
    </RecordPage>
  );
}

function Published({ briefing }: { briefing: Briefing }) {
  return (
    <p className="section-date">
      Published {dayName(briefing.published_at.slice(0, 10))}, {briefing.published_at.slice(11, 16)} UTC, from
      documents and figures published up to {dayName(briefing.cutoff.slice(0, 10))}.
    </p>
  );
}

/** Where a visitor goes on from a briefing that is not there: the newest forecast changes, which need no briefing. */
function NothingYet() {
  return <p><a href="/latest">See the latest changes</a> in the newest outlook meanwhile.</p>;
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
        : loaded.data.length === 0 ? <><p>No briefing has been published yet.</p><NothingYet /></> : (
          <ul className="briefing-list">
            {loaded.data.map(entry => (
              <li key={entry.date}>
                <a href={briefingPath(entry.date)}>{dayName(entry.date)}</a>
                <Part fallback=" · its topics cannot be shown at the moment"><Contents entry={entry} /></Part>
              </li>
            ))}
          </ul>
        )}
    </RecordPage>
  );
}

function Contents({ entry }: { entry: Listed }) {
  if (entry.withdrawn) return " · withdrawn";
  return (
    <>
      {" · "}{entry.items === 1 ? "1 item" : `${known(entry.items)} items`}
      {entry.topics.length > 0 && ` · ${entry.topics.map(topicName).join(", ")}`}
      {entry.corrected && " · corrected"}
    </>
  );
}
