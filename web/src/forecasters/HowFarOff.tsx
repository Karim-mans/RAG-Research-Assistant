// How far off each forecaster was for a finished year: the real average, and each counted forecaster's last forecast
// before the year began, with the day it was published beside it (score.ts). Never a ranking: one year shows no one to be
// the more accurate forecaster.
import { dayName, dollars, monthName } from "../chart/model";
import { scoresFor, type Score } from "./score";
import type { ForecasterPrice } from "./types";
import "./HowFarOff.css";

export function HowFarOff({ price, year }: { price: ForecasterPrice; year: string }) {
  const scoring = scoresFor(price, year);
  return (
    <section className="compare-scores" aria-labelledby="compare-scores">
      <h2 id="compare-scores">How far off the forecasts were</h2>
      {scoring.kind === "no-real" && (
        <p>
          The real price comes from EIA’s figures for {price.label}, which are not shown on this site at present, so there
          is no real average for {year} and no forecaster is scored.
        </p>
      )}
      {scoring.kind === "unfinished" && (
        <p>
          {Number(year) >= new Date().getFullYear() ? `${year} is not over yet`
            : `EIA has not recorded all twelve months of ${year} yet`}, so there is no real average for it and no forecaster
          is scored.
        </p>
      )}
      {scoring.kind === "scored" && (
        <>
          <p>
            The real average for {year} was {dollars(scoring.real.value)} {perUnit(price.unit)}: the average of the twelve
            months EIA recorded, from <a href={scoring.real.url}>EIA’s {monthName(scoring.real.edition)} edition</a>.
          </p>
          {scoring.scores.length > 0 && (
            // The phone layout of the table of every figure: on a phone each score becomes a block of labelled lines.
            <div className="compare-scores-table"><table className="compare-figures">
              <caption>{price.label}: each forecaster’s last forecast before {year} against the real average, {price.unit}</caption>
              <thead>
                <tr><th scope="col">Forecaster</th><th scope="col">Edition</th><th scope="col">Published</th><th scope="col">Forecast</th>
                  <th scope="col">Real average</th><th scope="col">How far off</th><th scope="col">Source</th></tr>
              </thead>
              <tbody>
                {scoring.scores.map((score) => (
                  <tr key={score.forecaster.series_id}>
                    <th scope="row">{score.forecaster.name}</th>
                    <td data-label="Edition">{score.edition.name}</td>
                    <td data-label="Published">{score.corrected ? `Corrected ${dayName(score.day)}` : dayName(score.day)}</td>
                    <td data-label="Forecast">{dollars(score.value)}</td>
                    <td data-label="Real average">{dollars(scoring.real.value)}</td>
                    <td data-label="How far off">{offBy(score)}</td>
                    <td data-label="Source"><a href={score.edition.url}>Report</a></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
          <ul className="compare-score-notes">
            <li>
              Each forecaster is scored on its last forecast published before 1 January {year}. One made during the year is
              never used.
            </li>
            {scoring.scores.length > 0 && (
              <li>
                The forecasts were published on different days, and an earlier one knew less, so each stands beside its day.
                One year is not enough to call any forecaster more accurate than another.
              </li>
            )}
            {scoring.scores.some((s) => s.forecaster.series_id === WORLD_BANK_BRENT) && (
              <li>
                The World Bank says, since its October 2026 edition, that its Brent forecast is of front-month futures
                prices, while the real price here is EIA’s Brent spot price, so the two are not quite the same price.
              </li>
            )}
            {scoring.notBefore.length > 0 && (
              <li>
                {all(scoring.notBefore.map((f) => f.name))} published nothing for {year} before it began, so{" "}
                {scoring.notBefore.length === 1 ? "it is" : "they are"} not scored.
              </li>
            )}
            {scoring.leftOut.map((f) => (
              <li key={f.series_id}>{f.name} is not counted, so it is not scored.{f.note && ` ${f.note}`}</li>
            ))}
          </ul>
        </>
      )}
      <p className="compare-score-first">
        Only 2026 can be scored at first: the forecasts here start with the editions of 2025, so 2026 is the first year
        forecast before it began. It is scored once EIA has recorded all twelve of its months.
      </p>
    </section>
  );
}

/** "Too low by $39.29 (41.6%)": the forecast against the real average. */
function offBy({ difference, percent }: Score) {
  if (difference === 0) return "No difference";
  return `Too ${difference > 0 ? "high" : "low"} by ${dollars(Math.abs(difference))} (${Math.abs(percent).toFixed(1)}%)`;
}

/** The World Bank's Brent series: since October 2026 it says it forecasts front-month futures, not the spot price. */
const WORLD_BANK_BRENT = "WB_BRENT";

/** "EIA, World Bank and Australia". */
const all = (names: string[]) => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;

/** "per barrel" from "dollars per barrel". */
const perUnit = (unit: string) => unit.replace(/^dollars /, "");
