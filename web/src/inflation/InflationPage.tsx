// The Inflation page: one part per country, with the official figures so far running into what others forecast. Everything
// comes from one ready-made file (scripts/economy/inflation.py). Each chart holds one country's one measure: the Fed's
// projections of PCE inflation, another measure than the consumer prices charted, are a table of their own.
import { useState, type ReactNode } from "react";
import { ChartKey, type Mark } from "../chart/ChartKey";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { Absent, BANK_REPORT, RelatedForecasts, rowsRead } from "../economy/Economy";
import { Accuracy } from "../economy/Accuracy";
import { FedProjectionsTable, inSentence } from "../economy/FedProjections";
import { useNotices, type SeriesNotice } from "../forecast/notices";
import { News } from "../news/News";
import { Part } from "../Part";
import { useFile, usePublication, type Load } from "../publication";
import { SectionDate } from "../SectionDate";
import { TopicLayout } from "../topic/TopicLayout";
import type {
  FedProjections, ForecastFigure, ForecastTarget, IndexCell, InflationFigures, InflationFile, InflationForecasts, Seen, UkPart, UsFigures,
  UsMonth, UsOutlook, UsPart, UsPce,
} from "./types";
import { finite, known } from "../known";
import "./inflation.css";

const PAGE = {
  title: "Inflation",
  opening: "How fast consumer prices are rising in the UK and the US, and what forecasters expected.",
};
// The notice BEA's API terms require of every service that uses it, shown beside its figures.
const BEA_NOTICE = "This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified by BEA.";

const percent = (value: number) => `${value < 0 ? "−" : ""}${Math.abs(finite(value)).toFixed(1)}%`;

/** The year of a target such as "2026-Q4". */
const yearOf = (target: ForecastTarget) => target.period.slice(0, 4);

export function InflationPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const { data, error } = useFile<InflationFile>(load, "inflation.json");
  const notices = useNotices(load);
  const around = { topic: PAGE, news: <News topic={{ id: "inflation", name: "inflation" }} />, related: <RelatedForecasts /> };
  if (error) return (
    <TopicLayout {...around} charts={<p role="alert">The inflation data is not available yet. Please try again later.</p>} />
  );
  if (!data || !notices) return <TopicLayout {...around} charts={<p className="loading">Loading the inflation data…</p>} />;
  return <TopicLayout {...around} charts={<Part name="The inflation figures"><Countries data={data} notices={notices} /></Part>} />;
}

function Countries({ data, notices }: { data: InflationFile; notices: SeriesNotice[] }) {
  // A country the archive holds nothing for is absent from the file; its section says so.
  const uk = data.parts.find((part) => part.country === "uk") ?? { country: "uk", figures: null, forecasts: null };
  const us = data.parts.find((part) => part.country === "us") ?? { country: "us", figures: null, outlook: null };
  return (
    <>
      <Part name="The UK figures"><UnitedKingdom part={uk} notices={notices} /></Part>
      <Part name="The US figures"><UnitedStates part={us} notices={notices} /></Part>
    </>
  );
}

function UnitedKingdom({ part: { figures, forecasts }, notices }: { part: UkPart; notices: SeriesNotice[] }) {
  const credit = (id: string) => notices.find((n) => n.id === id)?.credit;
  return (
    <section className="topic-chart country" aria-labelledby="uk">
      <h2 id="uk">United Kingdom</h2>
      <SectionDate section="inflation" />
      {figures ? <Part name="The official UK figures"><UkFigures figures={figures} forecasts={forecasts} credit={credit(figures.series_id)} /></Part>
        : <Absent id="D7G7" notices={notices}>The official UK figures have not been collected yet.</Absent>}
      <h3>What independent forecasters expected</h3>
      {forecasts ? <Part name="The table of forecasts"><UkForecasts forecasts={forecasts} credit={credit(forecasts.series_id)} /></Part>
        : <Absent id="HMT_CPI_Q4" notices={notices}>The forecasts have not been collected yet.</Absent>}
      <p>
        This site does not show the Bank of England’s forecasts. They are in its <a href={BANK_REPORT}>Monetary Policy Report</a>.
      </p>
    </section>
  );
}

function LatestFigure({ country, latest }: {
  country: string; latest: { period: string; value: number; released_on: string | null; url: string | null };
}) {
  return (
    <p className="latest-figure">
      {country} consumer prices {latest.value < 0 ? "fell" : "rose"} <strong>{Math.abs(finite(latest.value)).toFixed(1)}%</strong> in the
      year to {monthName(latest.period)}
      {latest.released_on && latest.url && <>, <a href={latest.url}>released on {dayName(latest.released_on)}</a></>}.
    </p>
  );
}

function UkFigures({ figures, forecasts, credit }: { figures: InflationFigures; forecasts: InflationForecasts | null; credit?: string | null }) {
  const [month, setMonth] = useState<string | null>(null);
  const latest = figures.values[figures.values.length - 1];
  const targets = (forecasts?.targets ?? []).filter((t): t is ForecastTarget & { average: ForecastFigure } => t.average !== null);
  const lastYear = Math.max(Number(latest.period.slice(0, 4)), ...targets.map((t) => Number(yearOf(t))));
  return (
    <>
      <LatestFigure country="UK" latest={latest} />
      <p>This is the Consumer Prices Index (CPI): each month’s prices compared with the same month a year earlier.</p>
      <ForecastChart
        editions={[{
          id: latest.period, name: monthName(latest.period), lastHistory: latest.period,
          points: figures.values.map((v) => ({ month: v.period, value: v.value, cell: "" })),
        }]}
        focus={0}
        overlays={[]}
        showOutcome={false}
        name="UK inflation"
        unit="yearly change in consumer prices, per cent"
        selected={month}
        onSelect={setMonth}
        format={percent}
        axis={(v) => `${v}%`}
        // Recent months only, from January of the year before the latest, as on the energy pages.
        range={{ from: `${Number(latest.period.slice(0, 4)) - 1}-01`, through: `${lastYear}-12` }}
        periods={targets.map((t) => ({
          name: `Q4 ${yearOf(t)}`, month: `${yearOf(t)}-11`,
          value: t.average.value, low: t.lowest?.value ?? null, high: t.highest?.value ?? null,
        }))}
      />
      <ChartKey marks={targets.length ? ["history", "period-forecast"] : ["history"]} />
      <p className="credit">{credit} <a href={figures.url}>The ONS series</a></p>
    </>
  );
}

function UkForecasts({ forecasts, credit }: { forecasts: InflationForecasts; credit?: string | null }) {
  const cell = (figure: ForecastFigure | null) => <td>{figure ? percent(figure.value) : "not given"}</td>;
  return (
    <>
      <p>
        These are forecasts by banks, research groups and other organisations, collected by HM Treasury in
        its {monthName(forecasts.edition)} edition. They are not the government’s own forecasts. The average, lowest and highest
        cover the forecasts made in the three months up to the edition. The group of forecasters changes over time, so two
        editions’ averages may rest on different organisations.
      </p>
      <div className="forecast-table">
        <table>
          <caption>Expected rise in consumer prices in the fourth quarter, compared with the fourth quarter a year earlier</caption>
          <thead>
            <tr>{["Forecast for", "Average", "Lowest", "Highest", "Read from"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
          </thead>
          <tbody>
            {forecasts.targets.map((target) => (
              <tr key={target.period}>
                <th scope="row">October to December {yearOf(target)}</th>
                {cell(target.average)}{cell(target.lowest)}{cell(target.highest)}
                <td>{rowsRead(target)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="credit">
        {credit} The rows are those of <a href={forecasts.url}>the Treasury’s file of averages</a>.
      </p>
      {forecasts.accuracy && <Accuracy accuracy={forecasts.accuracy} name="independent forecasts of UK inflation" />}
    </>
  );
}

type Rated = { value: number };
const hasRate = <T extends UsMonth>(month: T): month is T & Rated => month.value !== null;

function UnitedStates({ part: { figures, outlook, pce, pce_core, projections }, notices }: { part: UsPart; notices: SeriesNotice[] }) {
  const credit = (id: string) => notices.find((n) => n.id === id)?.credit;
  return (
    <section className="topic-chart country" aria-labelledby="us">
      <h2 id="us">United States</h2>
      <SectionDate section="inflation" />
      <Part name="The newest official US figure"><UsLatest figures={figures} notices={notices} /></Part>
      <p>
        This is the Consumer Price Index (CPI) for all urban consumers: each month’s prices compared with the same month a year
        earlier. It is not the PCE measure that the Federal Reserve’s 2% target refers to.
      </p>
      {figures && (
        <p className="credit">
          The yearly change is worked out from the official index. {credit(figures.series_id)} <a href={figures.url}>The BLS series</a>
        </p>
      )}
      {outlook && <Part name="EIA’s forecast"><UsForecast outlook={outlook} credit={credit(outlook.series_id)} /></Part>}
      {!outlook && figures && <Part name="The chart of the official figures"><UsOfficialChart figures={figures} /></Part>}
      {!outlook && <Absent id="CICPIUS" notices={notices}>EIA’s forecast has not been collected yet.</Absent>}
      <h3>PCE inflation, the Federal Reserve’s measure</h3>
      {pce ? <Part name="The PCE figures"><UsPceFigures pce={pce} measure={PCE.all} credit={credit(pce.series_id)} /></Part>
        : <Absent id={PCE.all.id} notices={notices}>{PCE.all.absent}</Absent>}
      <h3>Fed officials’ projections of PCE inflation</h3>
      {projections ? <Part name="The Fed’s projections"><PceProjections projections={projections} credit={credit(projections.series_id)} /></Part>
        : <Absent id="FED_PCE_Q4" notices={notices}>The Fed’s projections have not been collected yet.</Absent>}
      <h3>PCE inflation excluding food and energy</h3>
      {pce_core ? <Part name="The PCE figures excluding food and energy"><UsPceFigures pce={pce_core} measure={PCE.core} credit={credit(pce_core.series_id)} /></Part>
        : <Absent id={PCE.core.id} notices={notices}>{PCE.core.absent}</Absent>}
    </section>
  );
}

function UsLatest({ figures, notices }: { figures: UsFigures | null; notices: SeriesNotice[] }) {
  const official = figures?.values.filter(hasRate) ?? [];
  return official.length > 0 ? <LatestFigure country="US" latest={official[official.length - 1]} />
    : <Absent id="CUUR0000SA0" notices={notices}>The official US figures have not been collected yet.</Absent>;
}

/** One source's US rates in one line, from January of the year before `from`. It breaks at a month without a rate. */
function UsChart({ edition, values, from, name, marks, unit = "yearly change in US consumer prices, per cent" }: {
  edition: { id: string; lastHistory: string | null }; values: UsMonth[]; from: string; name?: string; marks: Mark[]; unit?: string;
}) {
  const [month, setMonth] = useState<string | null>(null);
  const points = values.filter(hasRate).map((v) => ({ month: v.period, value: v.value, cell: "" }));
  return (
    <>
      <ForecastChart
        editions={[{ ...edition, name: monthName(edition.id), points }]}
        focus={0}
        overlays={[]}
        showOutcome={false}
        name={name}
        unit={unit}
        selected={month}
        onSelect={setMonth}
        format={percent}
        axis={(v) => `${v}%`}
        range={{ from: firstShown(from), through: values[values.length - 1].period }}
        missing={values.filter((v) => !hasRate(v)).map((v) => v.period)}
      />
      <ChartKey marks={marks} />
    </>
  );
}

const firstShown = (from: string) => `${Number(from.slice(0, 4)) - 1}-01`;

function UsOfficialChart({ figures }: { figures: UsFigures }) {
  const last = figures.values[figures.values.length - 1].period;
  return (
    <>
      <UsChart edition={{ id: last, lastHistory: last }} values={figures.values} from={last} name="US inflation" marks={["history"]} />
      {figures.values.filter((v) => !hasRate(v) && v.period >= firstShown(last)).map((v) => <NoRate key={v.period} month={v} />)}
    </>
  );
}

function NoRate({ month, children }: { month: UsMonth; children?: ReactNode }) {
  return <p>No rate is shown for {monthName(month.period)}: {known(month.missing!)}.{children}</p>;
}

function UsForecast({ outlook, credit }: { outlook: UsOutlook; credit?: string | null }) {
  const history = outlook.values.filter((v) => v.kind === "history");
  const shown = outlook.values.filter((v) => v.period >= firstShown(outlook.edition));
  return (
    <>
      <h3>EIA’s forecast</h3>
      <p>
        The chart shows one forecast, by the U.S. Energy Information Administration (EIA) in its Short-Term Energy Outlook
        released on {dayName(outlook.released_on)}. Its past months are as that edition gives them, and may have been revised
        since they were first published, so they are not always what was known at the time. EIA uses seasonally adjusted prices,
        so its rates can differ slightly from the official one.
      </p>
      <UsChart
        edition={{ id: outlook.edition, lastHistory: history.length ? history[history.length - 1].period : null }}
        values={outlook.values}
        from={outlook.edition}
        marks={["history", "forecast", "edition-marker"]}
      />
      {shown.filter((v) => v.kind === "estimate" && hasRate(v)).map((v) => (
        <p key={v.period}>
          The rate for {monthName(v.period)} rests on EIA’s own estimate, since this edition has no official figure for it yet. It
          is drawn as a forecast.
        </p>
      ))}
      {shown.filter((v) => !hasRate(v)).map((v) => (
        <NoRate key={v.period} month={v}>
          {v.kind === "estimate" && v.index && (
            <> The edition has EIA’s own estimate of the index for {monthName(v.period)}, {cellText(v.index)}, which is not a published figure.</>
          )}
        </NoRate>
      ))}
      <UsCells months={shown} />
      <p className="credit">
        {credit && `${credit}. `}The cells are in sheet {outlook.sheet} of <a href={outlook.url}>{outlook.file_name}</a>.
      </p>
      {outlook.accuracy && <Accuracy accuracy={outlook.accuracy} name="EIA forecasts of US consumer price inflation" />}
    </>
  );
}

/** Never drawn on the consumer price chart: PCE is another measure, so its projections are a table of their own. */
function PceProjections({ projections, credit }: { projections: FedProjections; credit?: string | null }) {
  return (
    <>
      <p>
        At four meetings a year, Federal Reserve officials project inflation as measured by the price index for personal
        consumption expenditures (PCE), from the fourth quarter of one year to the fourth quarter of the next. PCE is a
        different measure from the consumer price index (CPI) above, so the two are never drawn together. The table gives the
        median, the middle projection, as each meeting’s Table 1 prints it.
      </p>
      <p>
        The projections page defines the figure as “{projections.rule.stated}”. Each projection is to be compared
        with {inSentence(projections.rule.outcome)}, in {projections.rule.error_in}.
      </p>
      <FedProjectionsTable
        projections={projections}
        caption="Median projection of PCE inflation, fourth quarter on fourth quarter"
        column={(period) => `Q4 ${period.slice(0, 4)}`}
      />
      <p className="credit">{credit} <a href={projections.url}>The newest projections page</a></p>
      {projections.accuracy && <Accuracy accuracy={projections.accuracy} name="Fed PCE inflation projections" />}
    </>
  );
}

const KINDS = { history: "published figure", estimate: "EIA’s estimate", forecast: "forecast", none: "no figure" };

/** "3.289 (AB6)" */
const cellText = ({ value, cell }: IndexCell) => `${known(value)} (${known(cell)})`;

function UsCells({ months }: { months: UsOutlook["values"] }) {
  return (
    <details>
      <summary>Every month’s rate and the cells it comes from</summary>
      <div className="forecast-table">
        <table>
          <caption>Yearly change in US consumer prices: each month’s index against the same edition’s index a year earlier</caption>
          <thead>
            <tr>{["Month", "Yearly change", "In this edition", "Index (cell)", "A year earlier (cell)"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
          </thead>
          <tbody>
            {months.map((v) => (
              <tr key={v.period}>
                <th scope="row">{monthName(v.period)}</th>
                <td>{v.value === null ? "none" : percent(v.value)}</td>
                <td>{KINDS[v.kind ?? "none"]}</td>
                <td>{v.index ? cellText(v.index) : "none"}</td>
                <td>{v.year_before ? cellText(v.year_before) : "none"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/** "2.7% (held since 27 March 2026)" */
const seenText = ({ value, seen_on }: Seen, format: (v: number) => string) => `${format(finite(value))} (held since ${dayName(seen_on)})`;

/** BEA's two PCE measures. Each has a chart of its own: the chart draws one line, and each is switched off alone. */
const PCE = {
  all: {
    id: "DPCERG", prices: "PCE prices", name: "US PCE inflation", absent: "The PCE figures have not been collected yet.",
    about: "This is the price index for personal consumption expenditures (PCE) from the Bureau of Economic Analysis (BEA), seasonally "
      + "adjusted: each month’s prices compared with the same month a year earlier. It is the measure that the Federal Reserve’s 2% "
      + "target and its projections refer to, and it is drawn apart from the consumer prices above. BEA revises earlier months, so the "
      + "figures are the latest this site holds, not always what was known at the time.",
  },
  core: {
    id: "DPCCRG", prices: "PCE prices excluding food and energy", name: "US PCE inflation excluding food and energy",
    absent: "The PCE figures excluding food and energy have not been collected yet.",
    about: "The same BEA index without food and energy, whose prices swing most from month to month. The Federal Reserve projects "
      + "it too. Its figures are also the latest this site holds.",
  },
};
type PceMeasure = (typeof PCE)["all"];

/** PCE prices in a chart of their own, never on the consumer price chart, with each year's fourth-quarter rate. Every
 * rate rests on the latest figures held; what the site held first is shown beside a figure BEA has revised since. */
function UsPceFigures({ pce, measure, credit }: { pce: UsPce; measure: PceMeasure; credit?: string | null }) {
  const rated = pce.values.filter(hasRate);
  const latest = rated.length ? rated[rated.length - 1] : null;
  const last = pce.values[pce.values.length - 1].period;
  const revised = pce.values.filter((v) => v.first && v.index);
  return (
    <>
      {latest && (
        <p className="latest-figure">
          {measure.prices} {latest.value < 0 ? "fell" : "rose"} <strong>{Math.abs(finite(latest.value)).toFixed(1)}%</strong> in
          the year to {monthName(latest.period)}.
        </p>
      )}
      <p>{measure.about}</p>
      <UsChart
        edition={{ id: last, lastHistory: last }} values={pce.values} from={last} name={measure.name} marks={["history"]}
        unit={`yearly change in US ${measure.prices}, per cent`}
      />
      {/* BEA's terms want the notice prominent, so it sits right under the chart. */}
      <p className="credit">
        {credit?.includes(BEA_NOTICE) ? credit : [credit, BEA_NOTICE].filter(Boolean).join(" ")} <a href={pce.url}>BEA’s PCE price index</a>
      </p>
      {pce.values.filter((v) => !hasRate(v) && v.period >= firstShown(last)).map((v) => <NoRate key={v.period} month={v} />)}
      <div className="forecast-table">
        <table>
          <caption>Rise in {measure.prices} in the fourth quarter, compared with the fourth quarter a year earlier, as the Fed’s projections measure it</caption>
          <thead>
            <tr>{["Year", "Latest", "First held by this site"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
          </thead>
          <tbody>
            {pce.years.map((year) => (
              <tr key={year.year}>
                <th scope="row">October to December {year.year}</th>
                <td>{year.value === null || year.seen_on === null ? ["none", year.missing].filter(Boolean).join(": ") : seenText({ value: year.value, seen_on: year.seen_on }, percent)}</td>
                <td>{year.first ? seenText(year.first, percent) : "the same"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {revised.length > 0 && (
        <details>
          <summary>Months BEA revised after this site first held them{measure === PCE.core ? ", excluding food and energy" : ""}</summary>
          <div className="forecast-table">
            <table>
              <caption>{measure.prices.replace("prices", "price index")} (2017 = 100): the figure first held and the latest</caption>
              <thead>
                <tr>{["Month", "First held", "Latest"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
              </thead>
              <tbody>
                {revised.map((v) => (
                  <tr key={v.period}>
                    <th scope="row">{monthName(v.period)}</th>
                    <td>{seenText(v.first!, String)}</td>
                    <td>{seenText(v.index!, String)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}
