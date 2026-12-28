// A topic page (Oil, Gas, Electricity, Renewables): its series in EIA's newest outlook, history running into the official
// forecast, and how accurate past forecasts were. The monthly figures come from the Forecast Explorer's ready-made files;
// daily prices and weekly storage have files of their own, and the page works without them.
import { useEffect, useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { EstimateNote } from "../chart/EstimateNote";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, estimates, monthName } from "../chart/model";
import { AccuracyPanel } from "../forecast/AccuracyPanel";
import { asChartEdition, unitFormat } from "../forecast/display";
import { editionPath } from "../forecast/explorerView";
import { notShown } from "../forecast/notices";
import { OBSERVATION_SCOPE } from "../forecast/observations";
import type { ForecastSeriesFile } from "../forecast/types";
import { HeadlineChart, HeadlineSpace } from "../headline/HeadlineChart";
import { LatestBriefing } from "../briefing/LatestBriefing";
import { News } from "../news/News";
import { Part } from "../Part";
import { CompareLink } from "../forecasters/CompareLink";
import type { ForecastersFile } from "../forecasters/types";
import { useFile, usePublication, type Load } from "../publication";
import { replayLink } from "../replay/replay";
import { SectionDate } from "../SectionDate";
import { Headlines } from "./Headlines";
import { NewsMeter } from "./NewsMeter";
import { readSeries, type Read, type Shown } from "./series";
import type { Topic } from "./topics";
import { TopicLayout } from "./TopicLayout";
import { summary } from "./summary";

/** The EIA series whose price the forecasters are compared on (forecasters.json), by the price's id there. */
const COMPARED: Record<string, string> = { BREPUUS: "brent", NGHHUUS: "us_gas" };

export function TopicPage({ topic, load: given }: { topic: Topic; load?: Load }) {
  // Every file from one published version; a page whose version is gone reads them all again (publication.ts).
  const published = usePublication();
  const load = given ?? published.load;
  const [read, setRead] = useState<Read | null>(null);
  // Read only on a page with a price the forecasters are compared on; one that is missing or unread gives no link.
  const { data: forecasters } = useFile<ForecastersFile>(load, topic.series.some((id) => COMPARED[id]) ? "forecasters.json" : undefined);
  useEffect(() => {
    let current = true;
    setRead(null);
    readSeries(topic.series, load).catch(() => ({ shown: [], off: [], built: null })).then((series) => current && setRead(series));
    return () => { current = false; };
  }, [topic, load]);

  if (!read) return <TopicLayout topic={topic} headline={<HeadlineSpace />} briefing={<LatestBriefing topic={topic.news} />} news={<News topic={topic.news} />} charts={<p className="loading">Loading the forecast data…</p>} />;
  const { shown, off, built } = read;
  if (!shown.length && !off.length) return (
    <TopicLayout topic={topic} briefing={<LatestBriefing topic={topic.news} />} news={<News topic={topic.news} />} charts={<p role="alert">The forecast data is not available yet. Please try again later.</p>}
      headlines={<Headlines />} />
  );
  return (
    <TopicLayout
      topic={topic}
      headline={shown[0] && <HeadlineChart {...shown[0]} figures />}
      charts={<>
        <SectionDate section="explorer" built={built} />
        {shown.map((series, i) => (
          <Part key={series.file.series.id} name={series.file.series.label}><SeriesChart {...series} told={i === 0} forecasters={forecasters} /></Part>
        ))}
        {off.map((label) => <p key={label} role="status">{notShown(label)}</p>)}
        {shown.length + off.length < topic.series.length && <p role="status">Some of this page’s figures are not available at the moment.</p>}
        <NewsMeter series={topic.series} />
      </>}
      briefing={<LatestBriefing topic={topic.news} />}
      news={<News topic={topic.news} />}
      accuracy={shown.map(({ file }) => (
        <Part key={file.series.id} name={`The accuracy of past forecasts: ${file.series.label}`}><SeriesAccuracy file={file} /></Part>
      ))}
      headlines={<Headlines />}
    />
  );
}

/** `told`: the headline gives the series' newest value and yearly figures already. `forecasters`: forecasters.json, if read. */
function SeriesChart({ file, edition, recent, withoutRecent, told, forecasters }: Shown & { told: boolean; forecasters?: ForecastersFile }) {
  const [point, setPoint] = useState<string | null>(null);
  const [monthlyOnly, setMonthlyOnly] = useState(false);
  const { id, label, unit } = file.series;
  const { format, axis } = unitFormat(unit);
  // Recent months only: from the January of the year before the edition. The Explorer has every year.
  const from = String(Number(edition.edition.slice(0, 4)) - 1);
  const to = edition.values[edition.values.length - 1].period.slice(0, 4);
  const heading = `chart-${id}`;
  const replay = replayLink(file);
  const drawn = asChartEdition(edition);
  const range = { from: `${from}-01`, through: `${to}-12` };
  const estimated = estimates(drawn).some((p) => p.month >= range.from);
  const daily = monthlyOnly ? null : recent;
  const scope = daily ? OBSERVATION_SCOPE[id] : undefined;
  const covering = scope ? `, ${scope.label}` : "";
  const frequency = daily?.file.series.frequency;
  const dailyName = `${frequency === "weekly" ? "Weekly" : "Daily"} values${covering}`;
  const newest = daily?.file.values.at(-1);
  const line = told ? "" : summary(file, edition, recent?.file ?? null);
  return (
    <section className="topic-chart" aria-labelledby={heading}>
      <h2 id={heading}>{label}</h2>
      {line && <p className="chart-summary">{line}</p>}
      {withoutRecent && <p className="chart-without" role="status">{withoutRecent}</p>}
      {recent && (
        <label className="toggle">
          <input type="checkbox" checked={monthlyOnly} onChange={(e) => setMonthlyOnly(e.target.checked)} />
          Monthly values only
        </label>
      )}
      <ForecastChart
        editions={[drawn]}
        focus={0}
        overlays={[]}
        showOutcome={false}
        recent={daily ? { label: dailyName, values: daily.file.values } : undefined}
        published={edition.released_on}
        monthEnd={file.series.yearly_rule === "december"}
        unit={`${label}, ${unit}`}
        selected={point}
        onSelect={setPoint}
        format={format}
        axis={axis}
        range={range}
      />
      <ChartKey marks={[...(daily ? ["daily" as const] : []), "history", ...(estimated ? ["estimate" as const] : []), "forecast", "edition-marker"]} names={{
        daily: dailyName, history: `Completed months${scope ? ", US total" : ""}`,
        forecast: `EIA’s monthly forecast${scope ? ", US total" : ""}`, "edition-marker": "Forecast published",
      }} />
      <EstimateNote edition={drawn} range={range} />
      {daily && newest && (
        <p className="credit">
          Newest {frequency} value{covering}: {format(newest.value)} for {dayName(newest.date)}
          {daily.file.published_by && `, published by EIA on or before ${dayName(daily.file.published_by)}`}.{" "}
          {scope && `${scope.note} `}{daily.credit}.
        </p>
      )}
      <p className="credit">
        Source: EIA, Short-Term Energy Outlook, <a href={edition.url}>{monthName(edition.edition)} edition</a>, released{" "}
        {dayName(edition.released_on)}. Monthly figures, {unit}.
      </p>
      <a className="open-explorer" href={editionPath({ series: id, edition: edition.edition, from, to, point })}>
        Open {label} in the Forecast Explorer
      </a>
      {replay && <a className="open-explorer" href={replay.href}>Replay how its forecast moved</a>}
      {/* Its own part: a damaged forecasters.json takes away the link only, not the chart. */}
      {COMPARED[id] && <Part fallback=""><CompareLink file={forecasters} price={COMPARED[id]} className="open-explorer" /></Part>}
    </section>
  );
}

function SeriesAccuracy({ file }: { file: ForecastSeriesFile }) {
  const [first, setFirst] = useState(false);
  return (
    <AccuracyPanel file={file} title={`Forecast accuracy: ${file.series.label}`} format={unitFormat(file.series.unit).mean}
      first={first} onChange={setFirst} />
  );
}
