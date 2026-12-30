// Compare forecasters: inside the Forecast Explorer, one line per forecaster showing what it expected one year's average
// price to be, at each day it published. Everything comes from forecasters.json (docs/forecast-files.md).
import { useEffect, useState } from "react";
import { NotFoundPage } from "../NotFoundPage";
import { Part } from "../Part";
import { NotPublished, useFile, usePublication, type Load } from "../publication";
import { dayName, dollars } from "../chart/model";
import { CompareChart, LineSample } from "./CompareChart";
import { HowFarOff } from "./HowFarOff";
import { wellFormed } from "./wellFormed";
import { notShown, useNotices } from "../forecast/notices";
import { changeText, either, linesFor, missing, offered, readLate, openingYear, pointFacts, pointId, yearsOf, type Line, type LinePoint } from "./compare";
import { Summary } from "./Summary";
import { chosenDate, todayOf } from "./summaryFigures";
import { compareAddress, COMPARE_PATH, readCompareView, type CompareView } from "./compareView";
import type { ForecasterPrice, ForecastersFile } from "./types";
import type { SeriesNotice } from "../forecast/notices";
import "../chart/chart.css";
import "../forecast/explorer.css";
import "./compare.css";

export function CompareForecastersPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const { data: read, error } = useFile<ForecastersFile>(load, "forecasters.json");
  const file = wellFormed(read) ? read : undefined;
  const notices = useNotices(load);
  const [chosen, setChosen] = useState<CompareView>(readCompareView);
  const prices = file ? offered(file) : [];
  const price = prices.find((p) => p.id === chosen.price) ?? prices[0];
  const years = price ? yearsOf(price) : [];
  const year = chosen.year && years.includes(chosen.year) ? chosen.year : openingYear(years);
  const lines = price ? linesFor(price, year) : [];
  // Only the price's own forecasters go into the address.
  const hidden = chosen.hidden.filter((id) => price?.forecasters.some((f) => f.series_id === id));
  const shown = lines.filter((line) => !hidden.includes(line.forecaster.series_id));
  const [selected, setSelected] = useState<string | null>(null);
  const picked = shown.flatMap((line) => line.points.map((point) => ({ line, point })))
    .find(({ line, point }) => pointId(line, point) === selected);
  const date = chosenDate(chosen.date, year, todayOf()).key;
  const address = price ? compareAddress({ price: price.id, year, hidden, date: date === "latest" ? null : date }) : null;
  useEffect(() => {
    // Replacing keeps each choice out of the visitor's Back history, as the Explorer does.
    if (address && location.pathname === COMPARE_PATH && address !== location.pathname + location.search) {
      history.replaceState(history.state, "", address);
    }
  }, [address]);

  // Until two forecasters that count have figures for a price, there is no such page, as without the file.
  if (error instanceof NotPublished || (file && !prices.length)) return <NotFoundPage />;
  return (
    <main className="ledger">
      <header className="band">
        <h1>Compare forecasters</h1>
        <p>What each official forecaster expected a year’s average price to be, at each day it published.</p>
      </header>
      <div className="chart-page">
        {error || (read !== undefined && !file) ? (
          <p role="alert">The forecasters’ figures are not available at the moment. Please try again later.</p>
        ) : !price || !notices ? (
          <p>Loading the forecasters’ figures…</p>
        ) : (
          <>
            {chosen.price && chosen.price !== price.id && (
              <p role="status" className="price-unavailable">
                {file?.prices.find((p) => p.id === chosen.price)?.label ?? "The price in this address"} can’t be compared at
                the moment, so this shows {price.label} instead.
              </p>
            )}
            {chosen.year && chosen.year !== year && (chosen.price ?? price.id) === price.id && (
              <p role="status" className="year-unavailable">
                Fewer than two forecasters that count have a figure for {chosen.year}, so this shows {year} instead.
              </p>
            )}
            <div className="chart-controls explorer-controls">
              <label className="field">
                Price
                <select value={price.id} onChange={(e) => setChosen({ ...chosen, price: e.target.value, year })}>
                  {prices.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                </select>
              </label>
              <label className="field">
                Year
                <select value={year} onChange={(e) => setChosen({ ...chosen, price: price.id, year: e.target.value })}>
                  {years.map((y) => <option key={y}>{y}</option>)}
                </select>
              </label>
            </div>
            <Part name="The summary"><Summary price={price} year={year} date={date}
              onDate={(key) => setChosen({ ...chosen, price: price.id, year, hidden, date: key })} /></Part>
            <p className="compare-intro">
              Each point stands on the day an edition was published. The forecasters publish on different days, so a later
              point may know of news an earlier one could not.
            </p>
            {shown.length ? (
              <Part name="The chart">
                <CompareChart lines={shown} year={year} unit={`${price.label}, ${price.unit}`} format={dollars}
                  axis={(v) => `$${v}`} selected={picked ? selected : null} onSelect={setSelected} />
              </Part>
            ) : <p role="status" className="no-lines">Every line is hidden. Choose one below to draw it.</p>}
            <LinesShown lines={lines} hidden={hidden}
              onChange={(ids) => setChosen({ ...chosen, price: price.id, year, hidden: ids })} />
            <Part name="How far off the forecasts were"><HowFarOff price={price} year={year} /></Part>
            <Part name="The notes on the forecasters">
              <div className="compare-notes">
                <Missing {...missing(price, lines, notices)} year={year} price={price.label} />
                <LastRead price={price} />
                <Notes price={price} />
              </div>
            </Part>
            {picked && <Part name="The details of this figure"><PointDetails {...picked} unit={price.unit} /></Part>}
            <Part name="The table of figures"><FiguresTable lines={shown} price={price} year={year} /></Part>
            <Part name="The credits"><Sources price={price} notices={notices} /></Part>
          </>
        )}
      </div>
    </main>
  );
}

/** The chart's key, which also turns each line off and on. */
function LinesShown({ lines, hidden, onChange }: { lines: Line[]; hidden: string[]; onChange: (hidden: string[]) => void }) {
  return (
    <fieldset className="lines-shown">
      <legend>Lines shown</legend>
      {lines.map(({ forecaster, look }) => {
        const id = forecaster.series_id;
        return (
          <label key={id} className="toggle">
            <input type="checkbox" checked={!hidden.includes(id)}
              onChange={(e) => onChange(e.target.checked ? hidden.filter((h) => h !== id) : [...hidden, id])} />
            <LineSample look={look} />
            <span>
              <strong>{forecaster.name}</strong> {forecaster.publication}
              {!forecaster.counted && <span className="not-counted">, not counted</span>}
            </span>
          </label>
        );
      })}
    </fieldset>
  );
}

/** What a visitor must know to read a forecaster's figure, and which ones are not counted. */
function Notes({ price }: { price: ForecasterPrice }) {
  const noted = price.forecasters.filter((f) => f.note || !f.counted);
  if (!noted.length) return null;
  return (
    <ul className="forecaster-notes" aria-label="About the forecasters">
      {noted.map((f) => (
        <li key={f.series_id}>
          <strong>{f.name}{f.counted ? "" : ", not counted"}:</strong>{" "}
          {f.note ?? "Shown, but left out of the lowest, the highest and the scores."}
        </li>
      ))}
    </ul>
  );
}

/** For a forecaster whose last reading failed or is late, when it was last read. */
function LastRead({ price }: { price: ForecasterPrice }) {
  const late = price.forecasters.filter((f) => readLate(f));
  if (!late.length) return null;
  return (
    <div className="last-read">
      {late.map((f) => (
        <p key={f.series_id}>
          {f.read_on ? `${f.name} was last read on ${dayName(f.read_on)}` : `When ${f.name} was last read is not known`}, so a
          newer edition may be missing.
        </p>
      ))}
    </div>
  );
}

function Missing({ noYear, noPrice, off, year, price }: ReturnType<typeof missing> & { year: string; price: string }) {
  return (
    <div className="missing">
      {noYear.length > 0 && <p>No figure for {year} from {either(noYear)}.</p>}
      {noPrice.length > 0 && <p>No figure for {price} from {either(noPrice)}.</p>}
      {off.map((notice) => <p key={notice.id} role="status">{notShown(notice.label)}</p>)}
    </div>
  );
}

/** The chart's figures for keyboard and screen reader use, line by line. Closed at first, as the replay's list of steps
 * is, so that a phone does not scroll through every figure to reach the credits. */
function FiguresTable({ lines, price, year }: { lines: Line[]; price: ForecasterPrice; year: string }) {
  const count = lines.reduce((sum, line) => sum + line.points.length, 0);
  return (
    <details className="compare-table">
      <summary>Every figure in a table ({count} {count === 1 ? "forecast" : "forecasts"})</summary>
      <table className="compare-figures">
        <caption>{price.label}: each forecast of the {year} average, {price.unit}</caption>
        <thead>
          <tr><th scope="col">Forecaster</th><th scope="col">Edition</th><th scope="col">Day</th><th scope="col">Figure</th>
            <th scope="col">Change from the edition before</th><th scope="col">Notes</th><th scope="col">Source</th></tr>
        </thead>
        <tbody>
          {lines.flatMap((line) => line.points.map((point) => {
            const notes = [...(point.edition.reissued ? ["re-issued"] : []), ...(point.corrected ? ["corrected copy"] : []),
              ...pointFacts(point, year)];
            return (
              <tr key={pointId(line, point)}>
                <th scope="row">{line.forecaster.name}</th>
                <td data-label="Edition">{point.edition.name}</td>
                <td data-label="Day">{point.corrected ? `Corrected ${dayName(point.day)}` : dayName(point.day)}</td>
                <td data-label="Figure">{dollars(point.value)}</td>
                <td data-label="Change">{sentence(changeText(point, year, dollars))}</td>
                <td data-label="Notes">{notes.length ? sentence(notes.join(", ")) : ""}</td>
                <td data-label="Source"><a href={point.edition.url}>Report</a></td>
              </tr>
            );
          }))}
        </tbody>
      </table>
    </details>
  );
}

/** Each publisher's credit, from the series notices; with no notices, its name and publication. */
function Sources({ price, notices }: { price: ForecasterPrice; notices: SeriesNotice[] }) {
  return (
    <section className="compare-sources" aria-labelledby="compare-sources">
      <h2 id="compare-sources">Where the figures come from</h2>
      <ul>
        {price.forecasters.map((forecaster) => {
          const credit = notices.find((n) => n.id === forecaster.series_id)?.credit;
          const newest = forecaster.editions[forecaster.editions.length - 1];
          return (
            <li key={forecaster.series_id}>
              <strong>{forecaster.name}</strong>, {forecaster.publication}.{credit && ` ${credit.replace(/\.$/, "")}.`}{" "}
              {newest && <a href={newest.url}>Its newest edition, {newest.name}</a>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function PointDetails({ line: { forecaster }, point, unit }: { line: Line; point: LinePoint; unit: string }) {
  const { edition } = point;
  const title = `${forecaster.name}, ${edition.name} edition`;
  const facts = [
    ...(edition.reissued ? ["The edition was re-issued: its first figures are not held"] : []),
    ...pointFacts(point, point.year).map(sentence),
  ];
  return (
    <section className="point-details compare-point" aria-label={title}>
      <h2>{title}</h2>
      <dl>
        <dt>Figure</dt><dd>{dollars(point.value)} {perUnit(unit)} on average in {point.year}</dd>
        <dt>Day</dt><dd>{point.corrected ? `Corrected ${dayName(point.day)}` : `Published ${dayName(point.day)}`}</dd>
        <dt>Change</dt><dd>{sentence(changeText(point, point.year, dollars))}</dd>
        {facts.length > 0 && <><dt>Note</dt><dd>{facts.join(". ")}.</dd></>}
      </dl>
      <a href={edition.url}>{forecaster.publication}, {edition.name}: the publisher’s report</a>
    </section>
  );
}

const sentence = (text: string) => text[0].toUpperCase() + text.slice(1);
/** "per barrel" from "dollars per barrel". */
const perUnit = (unit: string) => unit.replace(/^dollars /, "");
