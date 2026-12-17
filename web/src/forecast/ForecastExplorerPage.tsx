import { YearlyFigures } from "./YearlyFigures";
import { EditionReport } from "./EditionReport";
// The Forecast Explorer: one of the six STEO series as the selected edition gives it, history and forecast, with other
// editions' forecasts drawn behind it on request. Everything comes from the ready-made forecast files
// (docs/forecast-files.md); nothing here calls a model.
import { useEffect, useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { EditionTimeline, EditionChanges } from "./EditionTimeline";
import { AccuracyPanel } from "./AccuracyPanel";
import { readView, resolveView, viewAddress } from "./explorerView";
import { PointDetails } from "./PointDetails";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import type { Edition, Outcome as ChartOutcome } from "../chart/types";
import type { ForecastError, ForecastIndex, ForecastSeriesFile, Outcome, Scored, SeriesEdition } from "./types";
import "../chart/chart.css";
import "./explorer.css";

/** Reads one forecast file by name; the site serves them under /api/forecasts/. */
export type Load = (name: string) => Promise<unknown>;

export async function fetchForecastFile(name: string) {
  const response = await fetch(`/api/forecasts/${name}`);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  return response.json();
}

export function ForecastExplorerPage({ load = fetchForecastFile }: { load?: Load }) {
  const [index, setIndex] = useState<ForecastIndex | null>(null);
  const [requested, setView] = useState(readView);
  const [file, setFile] = useState<ForecastSeriesFile | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    load("index.json")
      .then(data => current && setIndex(data as ForecastIndex))
      .catch(() => current && setFailed(true));
    return () => { current = false; };
  }, [load]);

  const entry = index?.series.find(s => s.id === requested.series) ?? index?.series[0];
  useEffect(() => {
    if (!entry) return;
    let current = true;
    setFile(null);
    load(entry.file)
      .then((data) => current && setFile(data as ForecastSeriesFile))
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [entry, load]);

  const resolved = file && index && entry?.id === file.series.id ? resolveView(requested, file, index.editions) : null;
  const available = resolved?.years ?? [];
  const view = resolved?.view;
  const address = view && viewAddress(view);
  useEffect(() => {
    // Replacing keeps every arrow-key movement out of the visitor's Back history.
    if (address && location.pathname === "/forecasts" && address !== location.href) {
      history.replaceState(history.state, "", address);
    }
  }, [address]);

  const editions = file ? file.editions.map(asChartEdition) : [];
  const stop = index?.editions.findIndex(e => e.edition === view?.edition) ?? -1;
  const previous = index?.editions[stop - 1]?.edition;
  const focus = editions.findIndex(e => e.id === view?.edition);
  const units = file ? unitFormat(file.series.unit) : null;
  const { from, to, overlays, revealed, point: selected } = view ?? requested;
  const range = { from: `${from}-01`, through: `${to}-12` };
  function move(edition: string) {
    if (view) setView({ ...view, edition, revealed: false, first: false, overlays: [] });
  }
  const changes = file?.changes.filter(c => c.to_edition === view?.edition && c.from_edition === previous &&
    c.period >= range.from && c.period <= range.through) ?? [];
  const outcomes = file && revealed ? file.outcomes.map(asChartOutcome).filter((o) => o.month >= range.from && o.month <= range.through) : [];

  return (
    <div className="ledger">
      <header className="band">
        <h1>Forecast Explorer</h1>
        <p>
          How the EIA’s Short-Term Energy Outlook saw six energy series, edition by edition: what each edition recorded
          as history, what it forecast, and how its forecasts compare with earlier ones.
        </p>
      </header>
      <main className="chart-page">
        {failed ? (
          <p role="alert">The forecast data is not available yet. Please try again later.</p>
        ) : !index ? (
          <p>Loading the forecast data…</p>
        ) : (
          <>
            <div className="chart-controls explorer-controls">
              <label className="field">
                Series
                <select value={entry?.id ?? ""} onChange={e => setView({ ...(view ?? requested), series: e.target.value, point: null })}>
                  {index.series.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
              {view && file && (
                <>
                  <label className="field">
                    Edition
                    <select value={view.edition ?? ""} onChange={e => move(e.target.value)}>
                      {index.editions.map(e => <option key={e.edition} value={e.edition}>{monthName(e.edition)}</option>)}
                    </select>
                  </label>
                  <YearPicker label="From" value={view.from} years={available.filter(y => y <= view.to)}
                    onChange={from => setView({ ...view, from })} />
                  <YearPicker label="To" value={view.to} years={available.filter(y => y >= view.from)}
                    onChange={to => setView({ ...view, to })} />
                </>
              )}
            </div>
            {view && stop >= 0 && <EditionTimeline editions={index.editions} current={stop} onChange={move} />}
            {view && stop >= 0 && focus < 0 ? (
              <p role="status">This edition does not include {entry?.label}. Choose a different edition.</p>
            ) : view && file && units && focus >= 0 ? (
              <>
                <ForecastChart
                  key={"chart-" + file.series.id + view.edition}
                  editions={editions}
                  changedMonths={changes.map(c => c.period)}
                  focus={focus}
                  overlays={editions.flatMap((e, i) => (overlays.includes(e.id) ? [i] : []))}
                  showOutcome={revealed}
                  outcomes={outcomes}
                  observations={revealed ? file.latest_observations : []}
                  error={(edition, month) => {
                    const scored = file.errors.find((e) => e.edition === edition && e.period === month);
                    return scored ? errorText(scored, file, units.format) : null;
                  }}
                  unit={`${file.series.label}, ${file.series.unit}`}
                  selected={selected}
                  onSelect={point => setView({ ...view, point })}
                  format={units.format}
                  axis={units.axis}
                  range={range}
                />
                <ChartKey
                  marks={[
                    "history", "forecast", ...(overlays.length > 0 ? ["earlier" as const] : []),
                    ...(revealed ? ["outcome" as const] : []),
                    ...(revealed && file.latest_observations.length > 0 ? ["observed" as const] : []), "edition-marker",
                  ]}
                />
                {address && <ViewLink key={address} address={address} />}
                <label className="toggle">
                  <input type="checkbox" checked={revealed} onChange={e => setView({ ...view, revealed: e.target.checked, first: false })} />
                  Reveal what happened
                </label>
                {revealed && <RevealNote outcomes={outcomes} observed={file.latest_observations.length > 0} />}
                {previous && (file.editions.some(e => e.edition === previous) ? (
                  <EditionChanges previous={previous} changes={changes} unit={file.series.unit}
                    selected={selected} onSelect={point => setView({ ...view, point })} />
                ) : <p>No comparison available. The previous edition lacks this series.</p>)}
                {selected && (
                  <PointDetails file={file} month={selected} focus={file.editions[focus]} overlays={overlays} revealed={revealed} />
                )}
                <YearlyFigures file={file} edition={file.editions[focus]} range={range} format={units.mean} />
                <EditionReport key={file.series.id + view.edition} edition={file.editions[focus]} load={load} />
                {focus > 0 && <Overlays
                  editions={editions.slice(0, focus)}
                  chosen={overlays}
                  onChange={overlays => setView({ ...view, overlays })}
                />}
                {revealed && (
                  <ForecastErrors
                    file={file}
                    editions={[editions[focus].id, ...overlays]}
                    range={range}
                    format={units.format}
                  />
                )}
                {revealed && <AccuracyPanel file={file} format={units.mean} first={view.first} onChange={first => setView({ ...view, first })} />}
                <DataStamp index={index} file={file} />
              </>
            ) : (
              <p>Loading {entry?.label}…</p>
            )}
          </>
        )}
      </main>
    </div>
  );
}

function YearPicker({ label, value, years, onChange }: { label: string; value: string; years: string[]; onChange: (year: string) => void }) {
  return (
    <label className="field">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {years.map((year) => (
          <option key={year}>{year}</option>
        ))}
      </select>
    </label>
  );
}

// Collapsed by default: two dozen editions would push the rest of the page far down on a phone.
function Overlays({ editions, chosen, onChange }: { editions: Edition[]; chosen: string[]; onChange: (ids: string[]) => void }) {
  const count = editions.filter((e) => chosen.includes(e.id)).length;
  return (
    <details className="overlays">
      <summary>
        Compare with other editions{count > 0 && <span className="count">{` (${count} shown)`}</span>}
      </summary>
      <fieldset>
        <legend>Draw these editions’ forecasts behind the selected edition</legend>
        {[...editions].reverse().map((e) => (
          <label key={e.id} className="toggle">
            <input
              type="checkbox"
              checked={chosen.includes(e.id)}
              onChange={(event) =>
                onChange(event.target.checked ? [...chosen, e.id] : chosen.filter((id) => id !== e.id))
              }
            />
            {e.name}
          </label>
        ))}
      </fieldset>
    </details>
  );
}

function asChartEdition(edition: SeriesEdition): Edition {
  return {
    id: edition.edition,
    name: monthName(edition.edition),
    lastHistory: edition.history_through,
    points: edition.values.map((v) => ({ month: v.period, value: v.value, cell: v.cell })),
  };
}

// Each forecast of the editions drawn that has an outcome, with its error as the file gives it: against the latest
// outcome, and against the first-reported one where that differs. Latest observations are never scored.
function ForecastErrors({ file, editions, range, format }: {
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
function errorText(error: ForecastError, file: ForecastSeriesFile, format: (value: number) => string) {
  const outcome = asChartOutcome(file.outcomes.find((o) => o.period === error.period)!);
  const latest = signedError(error.latest, format);
  return outcome.firstReported ? `${latest}; against first reported ${signedError(error.first_reported, format)}` : latest;
}

// Says in words which edition each shown outcome comes from, so the red line is labelled without hovering.
function RevealNote({ outcomes, observed }: { outcomes: ChartOutcome[]; observed: boolean }) {
  const editions = [...new Set(outcomes.map((o) => o.edition))].sort().map((e) => monthName(e));
  const recorded = editions.length === 1
    ? `the ${editions[0]} edition records it`
    : `the newest edition to record it gives it (${editions[0]} to ${editions[editions.length - 1]})`;
  const corrected = outcomes.filter((o) => o.firstReported).length;
  return (
    <p className="reveal-note">
      {editions.length > 0 && `What happened is each month as ${recorded}.`}
      {corrected > 0 && ` ${corrected === 1 ? "One month was" : `${corrected} months were`} first reported with another value; a forecast of such a month is scored against both.`}
      {observed && " Latest observations from EIA’s data API are provisional and are not scored."}
    </p>
  );
}

/** "+$0.13 (+3.4%)": forecast minus outcome, positive when the forecast was too high. */
function signedError(scored: Scored, format: (value: number) => string) {
  const sign = scored.error > 0 ? "+" : scored.error < 0 ? "−" : "";
  const share = scored.percentage_error === null ? "" : ` (${sign}${Math.abs(scored.percentage_error).toFixed(1)}%)`;
  return `${sign}${format(Math.abs(scored.error))}${share}`;
}

// The latest outcome, with the first-reported one where it differs by more than a rewrite of the same value's last
// digits (the files' own tolerance for an unchanged value, docs/forecast-files.md).
function asChartOutcome(outcome: Outcome): ChartOutcome {
  const { latest, first_reported: first } = outcome;
  const differs = Math.abs(first.value - latest.value) > 1e-7 * Math.abs(latest.value);
  return {
    month: outcome.period,
    value: latest.value,
    edition: latest.edition,
    ...(differs ? { firstReported: { value: first.value, edition: first.edition } } : {}),
  };
}

// Prices in dollars and cents; quantities with one decimal and a short unit, so a tooltip fits on a phone.
const SHORT_UNITS: Record<string, string> = { "billion kilowatthours": "billion kWh", "billion cubic feet": "Bcf" };

export function unitFormat(unit: string) {
  // An average can be smaller than the chart's smallest displayed unit.
  function withMean(format: (v: number) => string, axis: (v: number) => string, step: number) {
    const mean = (v: number) => v > 0 && v < step ? `Less than ${format(step)}` : format(v);
    return { format, axis, mean };
  }
  if (unit.startsWith("dollars")) {
    return withMean(v => `$${v.toFixed(2)}`, v => `$${v}`, 0.01);
  }
  const number = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  return withMean(v => `${number(v)} ${SHORT_UNITS[unit] ?? unit}`, number, 0.1);
}

function DataStamp({ index, file }: { index: ForecastIndex; file: ForecastSeriesFile }) {
  const newest = index.editions.find((e) => e.edition === file.updated.edition);
  const edition = file.updated.edition ? ` from the ${monthName(file.updated.edition)} edition` : "";
  const released = newest ? ` (released ${dayName(newest.released_on)})` : "";
  return (
    <p className="data-stamp">
      {`Data built ${dayName(index.built_at.slice(0, 10))}, ${index.built_at.slice(11, 16)} UTC,${edition}${released}.`}
    </p>
  );
}

function ViewLink({ address }: { address: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <div className="view-link">
      <button type="button" onClick={copy}>Copy view link</button>
      {copied !== null && (
        <span role="status">
          {copied ? "Link copied." : <>Copy manually using <a href={address}>Link to this view</a>.</>}
        </span>
      )}
    </div>
  );
}
