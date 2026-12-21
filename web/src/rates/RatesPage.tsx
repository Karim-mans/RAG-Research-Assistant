// The Interest rates page: UK Bank Rate so far running into what independent forecasters expected. Everything comes from
// one ready-made file (scripts/economy/rates.py). The US part waits for the Federal Reserve's projections, so the page
// is about the UK alone and says so.
import { useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { Absent, BANK_REPORT, RelatedForecasts, rowsRead } from "../economy/Economy";
import { useNotices, type SeriesNotice } from "../forecast/notices";
import type { ForecastFigure, ForecastTarget } from "../inflation/types";
import { News } from "../news/News";
import { useFile, usePublication, type Load } from "../publication";
import { SectionDate } from "../SectionDate";
import { TopicLayout } from "../topic/TopicLayout";
import type { BankRate, BankRateDay, RateForecasts, RatesFile, RatesUkPart } from "./types";
import "../inflation/inflation.css";

const PAGE = {
  title: "Interest rates",
  opening: "Where the Bank of England’s policy rate stands in the UK, and what independent forecasters expected.",
};

/** Bank Rate moves in quarter points, so two decimals; an average of forecasts can fall between them. */
const percent = (value: number) => `${value.toFixed(2)}%`;
const yearOf = (target: ForecastTarget) => target.period.slice(0, 4);

export function RatesPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const { data, error } = useFile<RatesFile>(load, "rates.json");
  const notices = useNotices(load);
  const around = { topic: PAGE, news: <News topic={{ id: "interest_rates", name: "interest rates" }} />, related: <RelatedForecasts /> };
  if (error) return <TopicLayout {...around} charts={<p role="alert">The interest rate data is not available yet. Please try again later.</p>} />;
  if (!data || !notices) return <TopicLayout {...around} charts={<p className="loading">Loading the interest rate data…</p>} />;
  const uk = data.parts.find((part) => part.country === "uk") ?? { country: "uk", rate: null, forecasts: null };
  return <TopicLayout {...around} charts={<UnitedKingdom part={uk} notices={notices} />} />;
}

function UnitedKingdom({ part: { rate, forecasts }, notices }: { part: RatesUkPart; notices: SeriesNotice[] }) {
  const credit = (id: string) => notices.find((n) => n.id === id)?.credit;
  return (
    <section className="topic-chart country" aria-labelledby="uk">
      <h2 id="uk">United Kingdom</h2>
      <SectionDate section="rates" />
      {rate ? <UkRate rate={rate} forecasts={forecasts} credit={credit(rate.series_id)} />
        : <Absent id="IUDBEDR" notices={notices}>Bank Rate has not been collected yet.</Absent>}
      <h3>What independent forecasters expected</h3>
      {forecasts ? <UkForecasts forecasts={forecasts} credit={credit(forecasts.series_id)} />
        : <Absent id="HMT_BANK_RATE_Q4" notices={notices}>The forecasts have not been collected yet.</Absent>}
      <p>
        This site does not show the Bank of England’s own forecasts or the minutes of its decisions. Its forecasts are in
        its <a href={BANK_REPORT}>Monetary Policy Report</a>.
      </p>
    </section>
  );
}

/** The rate in force at the end of each month from the first one held to the last month that had ended when the Database
 * was last read: after that nobody here knows. */
function monthEnds(values: BankRateDay[], readOn: string) {
  const months = [];
  for (let month = values[0].day.slice(0, 7); month < readOn.slice(0, 7); month = nextMonth(month)) {
    const inForce = values.filter((v) => v.day.slice(0, 7) <= month).at(-1)!;
    months.push({ month, value: inForce.value, cell: "" });
  }
  return months;
}

const nextMonth = (month: string) => {
  const [year, number] = month.split("-").map(Number);
  return number === 12 ? `${year + 1}-01` : `${year}-${String(number + 1).padStart(2, "0")}`;
};

function UkRate({ rate, forecasts, credit }: { rate: BankRate; forecasts: RateForecasts | null; credit?: string | null }) {
  const [month, setMonth] = useState<string | null>(null);
  const latest = rate.values[rate.values.length - 1];
  const points = monthEnds(rate.values, rate.read_on);
  const last = points.at(-1)?.month;
  const targets = (forecasts?.targets ?? []).filter((t): t is ForecastTarget & { average: ForecastFigure } => t.average !== null);
  // Recent years only, from January of the year before the last month drawn, as on the other topic pages.
  const from = last && Math.max(Number(last.slice(0, 4)) - 1, Number(points[0].month.slice(0, 4)));
  const through = last && Math.max(Number(last.slice(0, 4)), ...targets.map((t) => Number(yearOf(t))));
  return (
    <>
      <p className="latest-figure">
        Bank Rate is <strong>{percent(latest.value)}</strong>
        {latest.changed
          ? <>, since it <a href={latest.url}>changed on {dayName(latest.day)}</a></>
          : <>, unchanged since at least <a href={latest.url}>{dayName(latest.day)}</a>, the first day this site holds</>}
        , as the Bank of England Database gave it on {dayName(rate.read_on)}.
      </p>
      <p>Bank Rate is the interest rate set by the Bank of England’s Monetary Policy Committee.</p>
      {last && (
        <>
          <ForecastChart
            editions={[{ id: last, name: monthName(last), lastHistory: last, points }]}
            focus={0}
            overlays={[]}
            showOutcome={false}
            name="UK Bank Rate"
            unit="Bank Rate at the end of each month, per cent"
            monthEnd
            selected={month}
            onSelect={setMonth}
            format={percent}
            axis={(v) => `${v}%`}
            range={{ from: `${from}-01`, through: `${through}-12` }}
            periods={targets.map((t) => ({
              name: `Q4 ${yearOf(t)}`, month: `${yearOf(t)}-11`,
              value: t.average.value, low: t.lowest?.value ?? null, high: t.highest?.value ?? null,
            }))}
          />
          <ChartKey marks={targets.length ? ["history", "period-forecast"] : ["history"]}
            names={{ history: "Bank Rate at the end of each month" }} />
        </>
      )}
      <Changes rate={rate} />
      <p className="credit">{credit} <a href={rate.url}>The Bank of England Database</a></p>
    </>
  );
}

function Changes({ rate }: { rate: BankRate }) {
  return (
    <details>
      <summary>Every change held, with its source</summary>
      <div className="forecast-table">
        <table>
          <caption>Bank Rate from the first day this site holds, and each day it changed</caption>
          <thead>
            <tr>{["From", "Bank Rate", "Source"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
          </thead>
          <tbody>
            {rate.values.map((v) => (
              <tr key={v.day}>
                <th scope="row">{dayName(v.day)}{!v.changed && " (first day held)"}</th>
                <td>{percent(v.value)}</td>
                <td><a href={v.url}>Bank of England Database, {v.day.slice(0, 4)}</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function UkForecasts({ forecasts, credit }: { forecasts: RateForecasts; credit?: string | null }) {
  const cell = (figure: ForecastFigure | null) => <td>{figure ? percent(figure.value) : "not given"}</td>;
  const { rule } = forecasts;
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
          <caption>Expected Bank Rate in the fourth quarter</caption>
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
      <p>
        The Treasury’s publication calls this figure “{rule.stated}”.{" "}
        {rule.outcome === null
          ? <>{rule.why_not_scored}</>
          : <>Each forecast is compared with {rule.outcome}, in {rule.error_in}.</>}
      </p>
      <p className="credit">
        {credit} The rows are those of <a href={forecasts.url}>the Treasury’s file of averages</a>.
      </p>
    </>
  );
}
