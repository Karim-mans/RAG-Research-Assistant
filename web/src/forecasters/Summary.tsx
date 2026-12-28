// The summary above the Compare forecasters chart: at a date the visitor chooses, the lowest and the highest forecast, the
// gap between them and how it moved, and each forecaster's figure with its edition, age and latest change. It is worked
// out from the whole file (summaryFigures.ts), so hiding a line on the chart leaves it as it was.
import { dayName, dollars } from "../chart/model";
import { changeText } from "./compare";
import { ageText, chosenDate, dateOptions, gapChange, spreadOf, standingsAt, threeMonthsBefore, todayOf, type DateKey } from "./summaryFigures";
import type { ForecasterPrice } from "./types";
import type { GapChange } from "./summaryFigures";
import "./summary.css";

export function Summary({ price, year, date, onDate }:
  { price: ForecasterPrice; year: string; date: DateKey; onDate: (date: DateKey) => void }) {
  const today = todayOf();
  const options = dateOptions(year, today);
  const { day } = chosenDate(date, year, today);
  const { standings, leftOut } = standingsAt(price, year, day);
  const spread = spreadOf(standings);
  const change = spread && gapChange(price, year, day, standings);
  const title = `The forecasts on ${dayName(day)}`;
  const counted = standings.filter((s) => s.forecaster.counted).map((s) => s.forecaster.name);
  return (
    <section className="compare-summary" aria-label={title}>
      <h2>{title}</h2>
      <p className="summary-of">{price.label}: forecasts of the {year} average, {price.unit}</p>
      <fieldset className="summary-dates" role="radiogroup" aria-labelledby="summary-dates">
        <legend id="summary-dates">Compare at</legend>
        {options.map((option) => (
          <label key={option.key}>
            <input type="radio" name="summary-date" checked={option.key === date} disabled={option.toCome}
              onChange={() => onDate(option.key)} />
            <span><strong>{option.label}</strong> <span>{dayName(option.day)}{option.toCome && ", still to come"}</span></span>
          </label>
        ))}
      </fieldset>
      <p className="summary-count">
        {counted.length ? `${counted.length} ${counted.length === 1 ? "forecaster" : "forecasters"} counted: ${listed(counted)}.`
          : "No forecaster counted."}
        {!spread && " With fewer than two there is no lowest, highest or gap."}
      </p>
      {spread && (
        <dl className="summary-stats">
          <div><dt>Lowest</dt> <dd>{dollars(spread.lowest.point.value)}</dd> <dd>{spread.lowest.forecaster.name}</dd></div>
          <div><dt>Highest</dt> <dd>{dollars(spread.highest.point.value)}</dd> <dd>{spread.highest.forecaster.name}</dd></div>
          <div><dt>Gap</dt> <dd>{dollars(spread.gap)}</dd> <dd>{change ? changeSentence(change)
            : `No change in the gap can be given: fewer than two of them had a figure on ${dayName(threeMonthsBefore(day))}.`}</dd></div>
        </dl>
      )}
      {standings.length > 0 && <table className="summary-forecasters">
        <caption>Each forecaster’s figure for {year} on {dayName(day)}</caption>
        <thead>
          <tr><th scope="col">Forecaster</th><th scope="col">Figure</th><th scope="col">Edition</th><th scope="col">Published</th>
            <th scope="col">Age</th><th scope="col">Latest change</th></tr>
        </thead>
        <tbody>
          {standings.map(({ forecaster, point }) => (
            <tr key={forecaster.series_id}>
              <th scope="row">{forecaster.name}</th>
              <td data-label="Figure">
                <span>{dollars(point.value)}{!forecaster.counted && <span className="not-counted"> Not counted</span>}</span>
              </td>
              <td data-label="Edition">{point.edition.name}</td>
              <td data-label="Published">
                <span>{dayName(point.edition.published_on)}{point.corrected && `, corrected ${dayName(point.day)}`}</span>
              </td>
              <td data-label="Age">{ageText(point.edition.published_on, day)}</td>
              <td data-label="Latest change">{sentence(changeText(point, year, dollars))}</td>
            </tr>
          ))}
        </tbody>
      </table>}
      {leftOut.length > 0 && (
        <ul className="summary-left-out">
          {leftOut.map(({ forecaster, newest }) => (
            <li key={forecaster.series_id}>
              {forecaster.name} is left out: {newest
                ? `its newest edition by ${dayName(day)}, ${newest.name}, has no figure for ${year}.`
                : `it had published nothing by ${dayName(day)}.`}
            </li>
          ))}
        </ul>
      )}
      <p className="summary-note">
        Each figure is from the forecaster’s newest edition published by {dayName(day)}, as it was known that day; the age
        is how long before then it came out. Hiding a line on the chart doesn’t change this summary.
      </p>
    </section>
  );
}

const sentence = (text: string) => text[0].toUpperCase() + text.slice(1);

/** "Down $2.00 since 27 September 2026, over the same 3 forecasters." */
function changeSentence({ since, over, all, by }: GapChange) {
  const moved = by === 0 ? "unchanged" : `${by > 0 ? "up" : "down"} ${dollars(Math.abs(by))}`;
  return all ? `${sentence(moved)} since ${dayName(since)}, over the same ${over.length} forecasters.`
    : `Over ${listed(over.map((f) => f.name))}, the ${over.length} with a figure on both days: ${moved} since ${dayName(since)}.`;
}

/** "EIA, World Bank and Australia". */
const listed = (names: string[]) => names.length < 2 ? names.join("")
  : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
