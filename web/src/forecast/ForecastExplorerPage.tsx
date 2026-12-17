// The Forecast Explorer: one of the six STEO series as the newest edition gives it, history and forecast, with other
// editions' forecasts drawn behind it on request. Everything comes from the ready-made forecast files
// (docs/forecast-files.md); nothing here calls a model.
import { useEffect, useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { ForecastChart } from "../chart/ForecastChart";
import { monthName } from "../chart/model";
import type { Edition } from "../chart/types";
import type { ForecastIndex, ForecastSeriesFile, SeriesEdition } from "./types";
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
  const [seriesId, setSeriesId] = useState<string | null>(null);
  const [file, setFile] = useState<ForecastSeriesFile | null>(null);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  // Overlaid editions by their month, so a choice survives a change of series that has the same editions.
  const [overlays, setOverlays] = useState<string[]>([]);
  // The years chosen for the time range; null is the first or last year the series has.
  const [years, setYears] = useState<{ from: string | null; to: string | null }>({ from: null, to: null });

  useEffect(() => {
    load("index.json")
      .then((data) => {
        const loaded = data as ForecastIndex;
        setIndex(loaded);
        setSeriesId(loaded.series[0]?.id ?? null);
      })
      .catch(() => setFailed(true));
  }, [load]);

  const entry = index?.series.find((s) => s.id === seriesId);
  useEffect(() => {
    if (!entry) return;
    let current = true;
    setFile(null);
    setSelected(null);
    load(entry.file)
      .then((data) => current && setFile(data as ForecastSeriesFile))
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [entry, load]);

  const editions = file ? file.editions.map(asChartEdition) : [];
  const focus = file ? file.editions.findIndex((e) => e.edition === file.updated.edition) : -1;
  const units = file ? unitFormat(file.series.unit) : null;
  const available = file ? [...new Set(file.editions.flatMap((e) => e.values.map((v) => v.period.slice(0, 4))))].sort() : [];
  const pick = (year: string | null, fallback: string) => (year && available.includes(year) ? year : fallback);
  const from = pick(years.from, available[0]);
  const to = pick(years.to, available[available.length - 1]);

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
            <div className="chart-controls">
              <label className="field">
                Series
                <select value={seriesId ?? ""} onChange={(e) => setSeriesId(e.target.value)}>
                  {index.series.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
              {file && (
                <>
                  <YearPicker label="From" value={from} years={available.filter((y) => y <= to)} onChange={(y) => setYears({ ...years, from: y })} />
                  <YearPicker label="To" value={to} years={available.filter((y) => y >= from)} onChange={(y) => setYears({ ...years, to: y })} />
                </>
              )}
            </div>
            {file && units && focus >= 0 ? (
              <>
                <ForecastChart
                  editions={editions}
                  focus={focus}
                  overlays={editions.flatMap((e, i) => (overlays.includes(e.id) ? [i] : []))}
                  showOutcome={false}
                  unit={`${file.series.label}, ${file.series.unit}`}
                  selected={selected}
                  onSelect={setSelected}
                  format={units.format}
                  axis={units.axis}
                  range={{ from: `${from}-01`, through: `${to}-12` }}
                />
                <ChartKey marks={overlays.length > 0 ? ["history", "forecast", "earlier", "edition-marker"] : ["history", "forecast", "edition-marker"]} />
                <Overlays
                  editions={editions.filter((_, i) => i !== focus)}
                  chosen={overlays}
                  onChange={setOverlays}
                />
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
        <legend>Draw these editions’ forecasts behind the newest</legend>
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

// Prices in dollars and cents; quantities with one decimal and a short unit, so a tooltip fits on a phone.
const SHORT_UNITS: Record<string, string> = { "billion kilowatthours": "billion kWh", "billion cubic feet": "Bcf" };

function unitFormat(unit: string) {
  if (unit.startsWith("dollars")) {
    return { format: (v: number) => `$${v.toFixed(2)}`, axis: (v: number) => `$${v}` };
  }
  const number = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  return { format: (v: number) => `${number(v)} ${SHORT_UNITS[unit] ?? unit}`, axis: number };
}

function longDate(day: string) {
  return new Date(`${day.slice(0, 10)}T12:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
  });
}

function DataStamp({ index, file }: { index: ForecastIndex; file: ForecastSeriesFile }) {
  const newest = index.editions.find((e) => e.edition === file.updated.edition);
  const edition = file.updated.edition ? ` from the ${monthName(file.updated.edition)} edition` : "";
  const released = newest ? ` (released ${longDate(newest.released_on)})` : "";
  return (
    <p className="data-stamp">
      {`Data built ${longDate(index.built_at)}, ${index.built_at.slice(11, 16)} UTC,${edition}${released}.`}
    </p>
  );
}
