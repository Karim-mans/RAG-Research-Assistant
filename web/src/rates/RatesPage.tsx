// The Interest rates page: UK Bank Rate running into what independent forecasters expected, and the US target range with
// what Federal Reserve officials projected. Everything comes from one ready-made file (scripts/economy/rates.py). The two
// countries never share a chart.
import { useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { Absent, BANK_REPORT, RelatedForecasts, rowsRead } from "../economy/Economy";
import { Accuracy } from "../economy/Accuracy";
import { FedProjectionsTable, inSentence } from "../economy/FedProjections";
import { useNotices, type SeriesNotice } from "../forecast/notices";
import type { FedProjections, ForecastFigure, ForecastTarget } from "../inflation/types";
import { News } from "../news/News";
import { Part } from "../Part";
import { useFile, usePublication, type Load } from "../publication";
import { SectionDate } from "../SectionDate";
import { TopicLayout } from "../topic/TopicLayout";
import type { BankRate, FedRate, RateForecasts, RatesFile, RatesUkPart, RatesUsPart } from "./types";
import { finite } from "../known";
import "../inflation/inflation.css";

const PAGE = {
  title: "Interest rates",
  opening: "Where the policy rates of the Bank of England and the Federal Reserve stand, and what forecasters and Fed officials expected.",
};

/** Bank Rate moves in quarter points, so two decimals; an average of forecasts can fall between them. */
const percent = (value: number) => `${finite(value).toFixed(2)}%`;
const yearOf = (target: ForecastTarget) => target.period.slice(0, 4);

export function RatesPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const { data, error } = useFile<RatesFile>(load, "rates.json");
  const notices = useNotices(load);
  const around = { topic: PAGE, news: <News topic={{ id: "interest_rates", name: "interest rates" }} />, related: <RelatedForecasts /> };
  if (error) return <TopicLayout {...around} charts={<p role="alert">The interest rate data is not available yet. Please try again later.</p>} />;
  if (!data || !notices) return <TopicLayout {...around} charts={<p className="loading">Loading the interest rate data…</p>} />;
  return <TopicLayout {...around} charts={<Part name="The interest rates"><Countries data={data} notices={notices} /></Part>} />;
}

function Countries({ data, notices }: { data: RatesFile; notices: SeriesNotice[] }) {
  // A country the archive holds nothing for is absent from the file; its section says so.
  const uk = data.parts.find((part): part is RatesUkPart => part.country === "uk") ?? { country: "uk", rate: null, forecasts: null };
  const us = data.parts.find((part): part is RatesUsPart => part.country === "us") ?? { country: "us", rate: null, projections: null };
  return (
    <>
      <Part name="The UK figures"><UnitedKingdom part={uk} notices={notices} /></Part>
      <Part name="The US figures"><UnitedStates part={us} notices={notices} /></Part>
    </>
  );
}

function UnitedKingdom({ part: { rate, forecasts }, notices }: { part: RatesUkPart; notices: SeriesNotice[] }) {
  const credit = (id: string) => notices.find((n) => n.id === id)?.credit;
  return (
    <section className="topic-chart country" aria-labelledby="uk">
      <h2 id="uk">United Kingdom</h2>
      <SectionDate section="rates" />
      {rate ? <Part name="Bank Rate"><UkRate rate={rate} forecasts={forecasts} credit={credit(rate.series_id)} /></Part>
        : <Absent id="IUDBEDR" notices={notices}>Bank Rate has not been collected yet.</Absent>}
      <h3>What independent forecasters expected</h3>
      {forecasts ? <Part name="The table of forecasts"><UkForecasts forecasts={forecasts} credit={credit(forecasts.series_id)} /></Part>
        : <Absent id="HMT_BANK_RATE_Q4" notices={notices}>The forecasts have not been collected yet.</Absent>}
      <p>
        This site does not show the Bank of England’s own forecasts or the minutes of its decisions. Its forecasts are in
        its <a href={BANK_REPORT}>Monetary Policy Report</a>.
      </p>
    </section>
  );
}

/** The rate in force at the end of each month from the first one held to the last month that had ended when the rate was
 * last known (the Database last read, the newest statement held): after that nobody here knows. */
function monthEnds(values: { day: string; value: number }[], readOn: string) {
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
      {forecasts.accuracy && <Accuracy accuracy={forecasts.accuracy} name="independent forecasts of Bank Rate" />}
    </>
  );
}

/** The middle of a US range can fall on an eighth of a point, as 3.625%: three decimals then, else two. */
const usPercent = (value: number) => `${finite(value).toFixed(Number.isInteger(value * 100) ? 2 : 3)}%`;
const DONE = { lower: "lowered", raise: "raised", maintain: "kept" };

function UnitedStates({ part: { rate, projections }, notices }: { part: RatesUsPart; notices: SeriesNotice[] }) {
  const credit = (id: string) => notices.find((n) => n.id === id)?.credit;
  return (
    <section className="topic-chart country" aria-labelledby="us">
      <h2 id="us">United States</h2>
      <SectionDate section="rates" />
      <h3>Fed projections and the rate that followed</h3>
      {rate ? <Part name="The Federal Reserve’s target range"><UsRate rate={rate} credit={credit(rate.series_id)} /></Part>
        : <Absent id="FED_TARGET_RANGE" notices={notices}>The Federal Reserve’s statements have not been collected yet.</Absent>}
      {projections
        ? <Part name="The Fed’s projections"><FedRateProjections projections={projections} rate={rate} credit={credit(projections.series_id)} /></Part>
        : <Absent id="FED_RATE_YEAR_END" notices={notices}>The Fed’s projections have not been collected yet.</Absent>}
    </section>
  );
}

function FedRateProjections({ projections, rate, credit }: { projections: FedProjections; rate: FedRate | null; credit?: string | null }) {
  return (
    <>
      <p>
        At four meetings a year, the members of the Federal Reserve Board and the presidents of the Reserve Banks each
        write down the federal funds rate they think appropriate at the end of each year. These are what Fed officials
        thought appropriate policy, not a promise or a prediction of what the Fed would do. The table gives the median,
        the middle projection, as each meeting’s Table 1 prints it.
      </p>
      <FedProjectionsTable
        projections={projections}
        caption="Median projection of the appropriate federal funds rate at the end of each year"
        column={(year) => `End of ${year}`}
        outcome={rate ? {
          name: "Middle of the target range at the end of the year",
          values: Object.fromEntries(rate.year_ends.map((end) => [end.year, usPercent(end.middle)])),
        } : undefined}
      />
      <p>
        The projections page defines the figure as follows: “{projections.rule.stated}”. Each projection is to be compared
        with {inSentence(projections.rule.outcome)}, in {projections.rule.error_in}.
      </p>
      <p className="credit">{credit} <a href={projections.url}>The newest projections page</a></p>
      {projections.accuracy && <Accuracy accuracy={projections.accuracy} name="Fed rate projections" />}
    </>
  );
}

function UsRate({ rate, credit }: { rate: FedRate; credit?: string | null }) {
  const [month, setMonth] = useState<string | null>(null);
  const latest = rate.values[rate.values.length - 1];
  const changed = rate.values.filter((v) => v.decision !== "maintain").at(-1);
  const points = monthEnds(rate.values.map((v) => ({ day: v.day, value: v.middle })), latest.day);
  const last = points.at(-1)?.month;
  return (
    <>
      <p className="latest-figure">
        The Federal Reserve’s target range for the federal funds rate is <strong>{usPercent(latest.low)} to {usPercent(latest.high)}</strong>,
        whose middle is <strong>{usPercent(latest.middle)}</strong>
        {changed
          ? <>, since it was <a href={changed.url}>{DONE[changed.decision]} on {dayName(changed.day)}</a></>
          : <>, unchanged since at least <a href={rate.values[0].url}>{dayName(rate.values[0].day)}</a>, the first statement this site holds</>}
        {latest !== changed && <>. The newest statement held, of <a href={latest.url}>{dayName(latest.day)}</a>, kept it</>}.
      </p>
      <p>
        The Federal Open Market Committee sets a range for the federal funds rate, not one figure, so this page follows its
        middle. The chart shows the middle in force at the end of each month, from the statements.
      </p>
      {last && (
        <>
          <ForecastChart
            editions={[{ id: last, name: monthName(last), lastHistory: last, points }]}
            focus={0}
            overlays={[]}
            showOutcome={false}
            name="US federal funds rate"
            unit="middle of the target range at the end of each month, per cent"
            monthEnd
            selected={month}
            onSelect={setMonth}
            format={usPercent}
            axis={(v) => `${v}%`}
            range={{ from: `${Math.max(Number(last.slice(0, 4)) - 1, Number(points[0].month.slice(0, 4)))}-01`, through: last }}
          />
          <ChartKey marks={["history"]} names={{ history: "Middle of the target range at the end of each month" }} />
        </>
      )}
      <details>
        <summary>Every decision held, with its statement</summary>
        <div className="forecast-table">
          <table>
            <caption>The target range for the federal funds rate as each statement set it</caption>
            <thead>
              <tr>{["Statement", "Decision", "Target range", "Middle"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
            </thead>
            <tbody>
              {rate.values.map((v) => (
                <tr key={v.day}>
                  <th scope="row"><a href={v.url}>{dayName(v.day)}</a></th>
                  <td>{DONE[v.decision]}</td>
                  <td>{usPercent(v.low)} to {usPercent(v.high)}</td>
                  <td>{usPercent(v.middle)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      <p className="credit">{credit} <a href={rate.url}>The newest statement</a></p>
    </>
  );
}
