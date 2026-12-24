import { monthName } from "../chart/model";
import { asChartOutcome } from "./display";
import type { ForecastError, ForecastSeriesFile, Scored } from "./types";
import { finite } from "../known";

// Each forecast of the editions drawn that has an outcome, with its error as the file gives it: against the latest
// outcome, and against the first-reported one where that differs. Latest observations are never scored.
export function ForecastErrors({ file, editions, range, format }: {
  file: ForecastSeriesFile;
  editions: string[];
  range: { from: string; through: string };
  format: (value: number) => string;
}) {
  const rows = file.errors.filter(
    (e) => editions.includes(e.edition) && e.period >= range.from && e.period <= range.through,
  );
  if (rows.length === 0) {
    return <p className="no-errors">No forecast drawn has an outcome yet. Compare with earlier editions to see how far off they were.</p>;
  }
  // The check behind the files guarantees every error's forecast value and outcome are present.
  const valueOf = (edition: string, period: string) =>
    file.editions.find((e) => e.edition === edition)!.values.find((v) => v.period === period)!.value;
  return (
    // Focusable so a keyboard can scroll it should it ever be wider than the page.
    <div className="error-table" tabIndex={0} role="region" aria-label="Forecast errors">
      <table className="forecast-errors">
        <caption>How far off the forecasts were</caption>
        <thead>
          <tr>
            <th scope="col">Edition</th>
            <th scope="col">Target month</th>
            <th scope="col">Months ahead</th>
            <th scope="col">Forecast</th>
            <th scope="col">What happened</th>
            <th scope="col">Error (forecast minus outcome)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const outcome = asChartOutcome(file.outcomes.find((o) => o.period === row.period)!);
            const first = outcome.firstReported;
            return (
              <tr key={`${row.edition} ${row.period}`}>
                <th scope="row">{`${monthName(row.edition)} edition`}</th>
                <td data-label="Target month">{monthName(row.period)}</td>
                <td data-label="Months ahead">{row.horizon}</td>
                <td data-label="Forecast">{format(valueOf(row.edition, row.period))}</td>
                <td data-label="What happened">
                  {`${format(outcome.value)}, ${monthName(outcome.edition)} edition`}
                  {first && `; first reported ${format(first.value)}, ${monthName(first.edition)} edition`}
                </td>
                <td data-label="Error">{errorText(row, file, format)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The error against the latest outcome, and against the first-reported one where that outcome differs. */
export function errorText(error: ForecastError, file: ForecastSeriesFile, format: (value: number) => string) {
  const outcome = asChartOutcome(file.outcomes.find((o) => o.period === error.period)!);
  const latest = signedError(error.latest, format);
  return outcome.firstReported ? `${latest}; against first reported ${signedError(error.first_reported, format)}` : latest;
}

/** "+$0.13 (+3.4%)": forecast minus outcome, positive when the forecast was too high. */
function signedError(scored: Scored, format: (value: number) => string) {
  const sign = scored.error > 0 ? "+" : scored.error < 0 ? "−" : "";
  const share = scored.percentage_error === null ? "" : ` (${sign}${Math.abs(finite(scored.percentage_error)).toFixed(1)}%)`;
  return `${sign}${format(Math.abs(finite(scored.error)))}${share}`;
}
