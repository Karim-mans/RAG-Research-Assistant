import { monthName } from "./chart/model";
import { RecordPage } from "./RecordPage";
import { useEffect, useState } from "react";
import { fetchSources } from "./api";
import { LoadProblem } from "./LoadProblem";
import { Part } from "./Part";
import type { Source, SourcesResponse } from "./types";

const SEARCH: Record<NonNullable<Source["search"]>, string> = {
  yes: "can search its documents",
  paused: "cannot search its documents at the moment",
  no: "does not search it",
};

export function SourcesPage() {
  const [report, setReport] = useState<SourcesResponse | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    fetchSources().then(setReport, setError);
  }, []);

  return (
    <RecordPage title="Sources" intro="This independent project is free to use and not endorsed by any publisher listed here. Check the original release before relying on a figure.">
      {error !== null && <LoadProblem error={error} otherwise="The list of sources could not be loaded. Please try again later." />}
      {!report && error === null && <p role="status">Loading sources…</p>}
      {report && <Part name="How the last nightly update went"><Update run={report.last_run} /></Part>}
      {report && <Part name="The dates of the forecast data"><ForecastDates report={report} /></Part>}
      {report && <Part name="The list of sources"><SourceList sources={report.sources} /></Part>}
    </RecordPage>
  );
}

function SourceList({ sources }: { sources: Source[] }) {
  return (
    <ul className="sources">
      {sources.map((source) => (
        <li key={source.id} aria-label={source.publisher}>
          <h2>{source.publisher}</h2>
          <Part name="The details of this source"><Facts source={source} /></Part>
        </li>
      ))}
    </ul>
  );
}

function Facts({ source }: { source: Source }) {
  return (
    <>
      {source.not_shown && source.not_shown.length > 0 &&
        <p><strong>Not shown at the moment: {source.not_shown.join("; ")}</strong></p>}
      {source.shown && source.shown.length > 0 && <p>On the pages: {source.shown.join(" and ")}</p>}
      {source.search && <p>Research Assistant: {SEARCH[source.search]}</p>}
      {/* Both dates are of documents in the archive, which a source of figures or headlines alone has none of. */}
      {source.search !== "no" && <>
        <p>Latest release: {source.latest_release ? longDate(source.latest_release) : "none yet"}</p>
        <p>Checked through: {source.collected_through ? longDate(source.collected_through) : "none yet"}</p>
      </>}
      <p>Licence: {source.licence ?? "not recorded"}</p>
      {source.credit && <p className="credit">{source.credit}</p>}
      {source.terms_url && (
        <a href={source.terms_url} target="_blank" rel="noopener noreferrer">
          Terms of reuse
        </a>
      )}
    </>
  );
}

// "2026-12-11" as "11 December 2026", read as a calendar date so no time zone shifts it.
function longDate(date: string) {
  return new Date(`${date.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

// The run's status in plain words; the API's names (blocked, capped) are the daily run's own terms.
const RUN_STATUS: Record<string, string> = {
  succeeded: "Nightly update finished",
  partial: "Nightly update finished, but some sources could not be updated",
  failed: "Nightly update failed",
  capped: "Nightly update stopped at its spending limit",
  blocked: "Nightly update did not run",
  interrupted: "Nightly update was interrupted",
};

function Update({ run }: { run: SourcesResponse["last_run"] }) {
  if (!run) return <p role="status">No nightly update recorded yet.</p>;
  const finish = new Date(run.finished_at ?? "");
  const clock = finish.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
  return (
    <section role="status" className="source-update">
      <strong>{RUN_STATUS[run.status] ?? "Nightly update status unknown"}</strong>
      {Number.isNaN(finish.getTime()) ? <span>Finish time unavailable</span> :
        <time dateTime={run.finished_at ?? undefined}>{longDate(finish.toISOString())} at {clock} UTC</time>}
      <p>“Checked through” shows how far collection reached on a successful update. A publisher may have no newer releases.</p>
    </section>
  );
}

const observations = [
  ["NGHHUUS", "Henry Hub natural gas", "Daily"],
  ["BREPUUS", "Brent crude oil", "Daily"],
  ["WTIPUUS", "WTI crude oil", "Daily"],
  ["NGWGPUS", "Working gas in storage", "Weekly"],
] as const;

function ForecastDates({ report }: { report: SourcesResponse }) {
  const { newest_edition: edition, observed_through: dates } = report;
  // Older servers have no forecast metadata. A null edition is an explicit absence.
  if (edition === undefined) return null;
  return (
    <section className="source-forecasts" aria-labelledby="forecast-data-heading">
      <h2 id="forecast-data-heading">Forecast data</h2>
      {!edition ? <p>Forecast data is unavailable for this release.</p> : <>
        <p className="outlook-edition">Latest EIA Short-Term Energy Outlook <strong><time dateTime={edition}>{monthName(edition)}</time></strong></p>
        <h3>Latest observed</h3>
        <dl>
          {observations.map(([code, label, frequency]) => {
            const day = dates?.[code];
            return (
              <div key={code}>
                <dt>{label} <span>· {frequency}</span></dt>
                <dd>{day ? <time dateTime={day}>{longDate(day)}</time>
                  : report.not_shown?.includes(code) ? "Not shown on this site at present" : "None yet"}</dd>
              </div>
            );
          })}
        </dl>
        <p className="credit">EIA data API · U.S. Energy Information Administration (EIA) · Public domain (US government work)</p>
      </>}
    </section>
  );
}
