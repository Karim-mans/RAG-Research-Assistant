// Federal Reserve officials' projections, as both Economy pages show them: a table of each meeting's medians, one column
// per year, and the range and where each figure was read for those who want it. Never a chart line: the medians of
// different meetings are separate views, and PCE inflation must stay apart from the consumer price chart.
import { dayName } from "../chart/model";
import type { FedProjections, FedTarget, ForecastFigure } from "../inflation/types";
import { finite, known } from "../known";

/** The figures as Table 1 prints them, to one decimal. */
export const tenths = (value: number) => `${finite(value).toFixed(1)}%`;

/** A rule's sentence as part of another: "Published PCE inflation" becomes "published PCE inflation". */
export const inSentence = (text: string | null) => text ? text[0].toLowerCase() + text.slice(1) : "";

/** A row under the meetings with what followed, for the years it is known. */
export interface Outcome { name: string; values: Record<string, string> }

export function FedProjectionsTable({ projections, caption, column, outcome }: {
  projections: FedProjections;
  caption: string;
  /** The column's heading for a target, as "End of 2026" or "Q4 2026". */
  column: (target: string) => string;
  outcome?: Outcome;
}) {
  const targets = [...new Set(projections.meetings.flatMap((m) => m.targets.map((t) => known(t.period))))].sort();
  const median = (targets: FedTarget[], period: string) => targets.find((t) => t.period === period)?.median;
  return (
    <>
      <div className="forecast-table">
        <table>
          <caption>{caption}</caption>
          <thead>
            <tr>
              <th scope="col">Meeting</th>
              {targets.map((t) => <th key={t} scope="col">{column(t)}</th>)}
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {projections.meetings.map((m) => (
              <tr key={m.edition}>
                <th scope="row">{dayName(m.meeting)}</th>
                {targets.map((t) => <td key={t}>{figure(median(m.targets, t))}</td>)}
                <td><a href={m.url}>Table 1, {dayName(m.meeting)}</a></td>
              </tr>
            ))}
            {outcome && (
              <tr>
                <th scope="row">{outcome.name}</th>
                {targets.map((t) => <td key={t}>{outcome.values[t] ?? "not known yet"}</td>)}
                <td />
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <details>
        <summary>Every projection with its range and where it was read</summary>
        <div className="forecast-table">
          <table>
            <caption>{caption}: the median, and the lowest and highest projection</caption>
            <thead>
              <tr>{["Meeting", "For", "Median", "Range", "Read from"].map((name) => <th key={name} scope="col">{name}</th>)}</tr>
            </thead>
            <tbody>
              {projections.meetings.flatMap((m) => m.targets.map((t) => (
                <tr key={`${m.edition} ${t.period}`}>
                  <th scope="row">{dayName(m.meeting)}</th>
                  <td>{column(t.period)}</td>
                  <td>{figure(t.median)}</td>
                  <td>{t.lowest && t.highest ? `${tenths(t.lowest.value)} to ${tenths(t.highest.value)}` : "not given"}</td>
                  <td>{t.median?.read_from ?? "not given"}</td>
                </tr>
              )))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
}

const figure = (f: ForecastFigure | null | undefined) => f ? tenths(f.value) : "not given";
