// The Inflation page: one part per country, with the official figures so far running into what others forecast. Everything
// comes from one ready-made file (scripts/economy/inflation.py). Each chart holds one country's one measure.
import { useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { notShown, useNotices, type SeriesNotice } from "../forecast/notices";
import { useFile, usePublication, type Load } from "../publication";
import { SectionDate } from "../SectionDate";
import { TopicLayout } from "../topic/TopicLayout";
import type { ForecastFigure, ForecastTarget, InflationFigures, InflationFile, InflationForecasts, InflationPart } from "./types";
import "./inflation.css";

const PAGE = {
  title: "Inflation",
  opening: "How fast consumer prices are rising in the UK, and what independent forecasters expected.",
};
const BANK_REPORT = "https://www.bankofengland.co.uk/monetary-policy-report/monetary-policy-report";

const percent = (value: number) => `${value < 0 ? "−" : ""}${Math.abs(value).toFixed(1)}%`;

/** The year of a target such as "2026-Q4". */
const yearOf = (target: ForecastTarget) => target.period.slice(0, 4);

export function InflationPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const { data, error } = useFile<InflationFile>(load, "inflation.json");
  const notices = useNotices(load);
  const uk = data?.parts.find((part) => part.country === "uk");
  if (error || (data && !uk)) return (
    <TopicLayout topic={PAGE} charts={<p role="alert">The inflation data is not available yet. Please try again later.</p>} />
  );
  if (!uk || !notices) return <TopicLayout topic={PAGE} charts={<p className="loading">Loading the inflation data…</p>} />;
  return <TopicLayout topic={PAGE} charts={<UnitedKingdom part={uk} notices={notices} />} />;
}

function UnitedKingdom({ part: { figures, forecasts }, notices }: { part: InflationPart; notices: SeriesNotice[] }) {
  const notice = (id: string) => notices.find((n) => n.id === id);
  const off = (id: string) => notice(id)?.shown === false && <p role="status">{notShown(notice(id)!.label)}</p>;
  return (
    <section className="topic-chart country" aria-labelledby="uk">
      <h2 id="uk">United Kingdom</h2>
      <SectionDate section="inflation" />
      {figures ? <UkFigures figures={figures} forecasts={forecasts} credit={notice(figures.series_id)?.credit} /> : off("D7G7")}
      <h3>What independent forecasters expected</h3>
      {forecasts ? <UkForecasts forecasts={forecasts} credit={notice(forecasts.series_id)?.credit} />
        : off("HMT_CPI_Q4") || <p>The forecasts have not been collected yet.</p>}
      <p>
        This site does not show the Bank of England’s forecasts. They are in its <a href={BANK_REPORT}>Monetary Policy Report</a>.
      </p>
    </section>
  );
}

function UkFigures({ figures, forecasts, credit }: { figures: InflationFigures; forecasts: InflationForecasts | null; credit?: string | null }) {
  const [month, setMonth] = useState<string | null>(null);
  const latest = figures.values[figures.values.length - 1];
  const targets = (forecasts?.targets ?? []).filter((t): t is ForecastTarget & { average: ForecastFigure } => t.average !== null);
  const lastYear = Math.max(Number(latest.period.slice(0, 4)), ...targets.map((t) => Number(yearOf(t))));
  return (
    <>
      <p className="latest-figure">
        UK consumer prices {latest.value < 0 ? "fell" : "rose"} <strong>{Math.abs(latest.value).toFixed(1)}%</strong> in the
        year to {monthName(latest.period)}
        {latest.released_on && latest.url && <>, <a href={latest.url}>released on {dayName(latest.released_on)}</a></>}.
      </p>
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
    </>
  );
}

/** "rows 12, 14, 10": the average's, the lowest's and the highest's, in the table's order. */
function rowsRead({ average, lowest, highest }: ForecastTarget) {
  const rows = [average, lowest, highest].flatMap((figure) => figure ? [figure.read_from.replace("row ", "")] : []);
  return `row${rows.length === 1 ? "" : "s"} ${rows.join(", ")}`;
}
