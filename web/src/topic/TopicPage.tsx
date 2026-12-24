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
import { isOff, notShown, readNotices, type SeriesNotice } from "../forecast/notices";
import { OBSERVATION_SCOPE } from "../forecast/observations";
import type { ForecastIndex, ForecastSeriesFile, ObservationFile, SeriesEdition } from "../forecast/types";
import { LatestBriefing } from "../briefing/LatestBriefing";
import { News } from "../news/News";
import { Part } from "../Part";
import { usePublication, type Load } from "../publication";
import { replayLink } from "../replay/replay";
import { SectionDate } from "../SectionDate";
import { Headlines } from "./Headlines";
import { NewsMeter } from "./NewsMeter";
import type { Topic } from "./topics";
import { TopicLayout } from "./TopicLayout";
import { summary } from "./summary";
import { known } from "../known";

/** Daily or weekly values with the credit they are shown under. */
type Recent = { file: ObservationFile; credit: string };

/** A series with the newest edition that holds it, its daily or weekly values if there are any, and otherwise why a chart
 * that should have them does not. */
type Shown = { file: ForecastSeriesFile; edition: SeriesEdition; recent: Recent | null; withoutRecent?: string };

/** What the page shows, the names of its series that were taken off the site, and the day the files were built. */
type Read = { shown: Shown[]; off: string[]; built: string | null };

/** Whether a file has what the chart reads, so that a damaged one costs the page its daily line and nothing else. */
function isDrawable(file: ObservationFile | null): file is ObservationFile {
  return Boolean(file?.series?.frequency) && Array.isArray(file?.values) && file.values.length > 0
    && file.values.every((v) => typeof v?.date === "string" && typeof v.value === "number");
}

/** None without a credit: the values are never shown uncredited. */
async function readRecent(notice: SeriesNotice | undefined, load: Load): Promise<Recent | null> {
  if (!notice?.shown || !notice.credit) return null;
  const file = await load(`${notice.id}.json`).catch(() => null) as ObservationFile | null;
  return isDrawable(file) ? { file, credit: notice.credit } : null;
}

/** Why a chart that should have daily or weekly values has none: a line that is missing without a word looks like a fault. */
function missingRecent({ label, shown, credit }: SeriesNotice) {
  if (!shown) return notShown(label);
  return `${label}: ${credit ? "not available at the moment" : "not collected yet"}, so this chart has monthly values only.`;
}

/** The topic's series, in its order. One whose file is missing is left out; without the index there are none. */
async function readSeries(topic: Topic, load: Load): Promise<Read> {
  const [index, notices] = await Promise.all([load("index.json") as Promise<ForecastIndex>, readNotices(load)]);
  const readOne = async (id: string) => {
    const entry = index.series.find((s) => s.id === id);
    if (!entry || isOff(notices, id)) return [];
    const notice = notices.find((n) => n.explorer_series === id);
    const [file, recent] = await Promise.all([
      load(entry.file).catch(() => null) as Promise<ForecastSeriesFile | null>, readRecent(notice, load)]);
    const edition = file?.series.id === id ? file.editions.find((e) => e.edition === file.updated.edition) : undefined;
    if (file) known(file.series.label);
    return file && edition ? [{ file, edition, recent, withoutRecent: notice && !recent ? missingRecent(notice) : undefined }] : [];
  };
  // A damaged file costs the page its own series, like one that is missing.
  const read = await Promise.all(topic.series.map((id) => readOne(id).catch(() => [])));
  return { shown: read.flat(), off: notices.filter((n) => topic.series.includes(n.id) && !n.shown).map((n) => n.label),
    built: index.built_at };
}

export function TopicPage({ topic, load: given }: { topic: Topic; load?: Load }) {
  // Every file from one published version; a page whose version is gone reads them all again (publication.ts).
  const published = usePublication();
  const load = given ?? published.load;
  const [read, setRead] = useState<Read | null>(null);
  useEffect(() => {
    let current = true;
    setRead(null);
    readSeries(topic, load).catch(() => ({ shown: [], off: [], built: null })).then((series) => current && setRead(series));
    return () => { current = false; };
  }, [topic, load]);

  if (!read) return <TopicLayout topic={topic} briefing={<LatestBriefing topic={topic.news} />} news={<News topic={topic.news} />} charts={<p className="loading">Loading the forecast data…</p>} />;
  const { shown, off, built } = read;
  if (!shown.length && !off.length) return (
    <TopicLayout topic={topic} briefing={<LatestBriefing topic={topic.news} />} news={<News topic={topic.news} />} charts={<p role="alert">The forecast data is not available yet. Please try again later.</p>}
      headlines={<Headlines />} />
  );
  return (
    <TopicLayout
      topic={topic}
      charts={<>
        <SectionDate section="explorer" built={built} />
        {shown.map((series) => (
          <Part key={series.file.series.id} name={series.file.series.label}><SeriesChart {...series} /></Part>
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

function SeriesChart({ file, edition, recent, withoutRecent }: Shown) {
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
  const line = summary(file, edition, recent?.file ?? null);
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
