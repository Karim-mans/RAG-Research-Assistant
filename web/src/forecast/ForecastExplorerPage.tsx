// The Forecast Explorer: one of the tracked STEO series as the selected edition gives it, history and forecast, with other
// editions' forecasts drawn behind it on request. Everything comes from the ready-made forecast files
// (docs/forecast-files.md). Only an explicit investigation or follow-up can start research.
import { useEffect, useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { EstimateNote } from "../chart/EstimateNote";
import { ForecastChart } from "../chart/ForecastChart";
import { estimates, monthName } from "../chart/model";
import type { Edition } from "../chart/types";
import { AccuracyPanel } from "./AccuracyPanel";
import { SectionDate } from "../SectionDate";
import { useFile, usePublication, type Load } from "../publication";
import { asChartEdition, asChartOutcome, unitFormat } from "./display";
import { EditionReport } from "./EditionReport";
import { EditionChanges, EditionTimeline } from "./EditionTimeline";
import { readView, resolveView, viewAddress } from "./explorerView";
import { errorText, ForecastErrors } from "./ForecastErrors";
import { useInvestigations } from "./investigations";
import { DataStamp, RevealNote } from "./Notes";
import { isOff, notShown, useNotices } from "./notices";
import { PointDetails } from "./PointDetails";
import { ViewLink } from "./ViewLink";
import { replayLink } from "../replay/replay";
import { YearlyFigures } from "./YearlyFigures";
import type { ForecastIndex, ForecastSeriesFile } from "./types";
import "../chart/chart.css";
import "./explorer.css";

export function ForecastExplorerPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const investigations = useInvestigations();
  const [requested, setView] = useState(readView);
  const { data: index, error: failed } = useFile<ForecastIndex>(load, "index.json");
  const notices = useNotices(load);
  const entry = index && notices
    ? index.series.find(s => s.id === requested.series) ?? index.series.find(s => !isOff(notices, s.id)) ?? index.series[0]
    : undefined;
  const off = Boolean(entry && notices && isOff(notices, entry.id));
  // A series file that cannot be read affects only that series: the controls stay so another can be chosen.
  const { data: file, error: missing } = useFile<ForecastSeriesFile>(load, off ? undefined : entry?.file);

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
  const estimated = focus >= 0 && estimates(editions[focus]).some(p => p.month >= range.from && p.month <= range.through);
  // A new stop hides the outcomes again, as the time machine shows only what that edition knew. The comparison
  // editions stay chosen: resolveView draws only those earlier than the stop, and the rest return on stepping forward.
  function move(edition: string) {
    if (view) setView({ ...view, edition, revealed: false, first: false, outcome: null, overlays: requested.overlays });
  }
  function pick(point: string) {
    if (view) setView({ ...view, point, outcome: null });
  }
  const replay = file && replayLink(file, selected);
  const changes = file?.changes.filter(c => c.to_edition === view?.edition && c.from_edition === previous &&
    c.period >= range.from && c.period <= range.through) ?? [];
  const outcomes = file && revealed ? file.outcomes.map(asChartOutcome).filter((o) => o.month >= range.from && o.month <= range.through) : [];

  return (
    <main className="ledger">
      <header className="band">
        <h1>Forecast Explorer</h1>
        <p>
          How the EIA’s Short-Term Energy Outlook saw seven energy series, edition by edition: what each edition recorded
          as history, what it forecast, and how its forecasts compare with earlier ones.
        </p>
      </header>
      <div className="chart-page">
        {failed ? (
          <p role="alert">The forecast data is not available yet. Please try again later.</p>
        ) : !index || !notices ? (
          <p>Loading the forecast data…</p>
        ) : (
          <>
            <SectionDate section="explorer" built={index.built_at} />
            <div className="chart-controls explorer-controls">
              <label className="field">
                Series
                <select value={entry?.id ?? ""} onChange={e => setView({ ...(view ?? requested), series: e.target.value, point: null, outcome: null })}>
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
                  monthEnd={file.series.yearly_rule === "december"}
                  unit={`${file.series.label}, ${file.series.unit}`}
                  selected={selected}
                  onSelect={pick}
                  format={units.format}
                  axis={units.axis}
                  range={range}
                />
                <ChartKey
                  marks={[
                    "history", ...(estimated ? ["estimate" as const] : []), "forecast", ...(overlays.length > 0 ? ["earlier" as const] : []),
                    ...(revealed ? ["outcome" as const] : []),
                    ...(revealed && file.latest_observations.length > 0 ? ["observed" as const] : []), "edition-marker",
                  ]}
                />
                <EstimateNote edition={editions[focus]} range={range} />
                {address && <ViewLink address={address} />}
                {replay && (
                  <a className="open-replay" href={replay.href}>
                    Replay {replay.month ? `the forecast for ${monthName(replay.month)}` : "one month’s forecast"}, edition by edition
                  </a>
                )}
                <label className="toggle">
                  <input type="checkbox" checked={revealed} onChange={e => setView({ ...view, revealed: e.target.checked, first: false })} />
                  Reveal what happened
                </label>
                {revealed && <RevealNote outcomes={outcomes} observed={file.latest_observations.length > 0} seriesId={file.series.id}
                  daily={notices.find(n => n.explorer_series === file.series.id)} />}
                {previous && (file.editions.some(e => e.edition === previous) ? (
                  <EditionChanges previous={previous} changes={changes} unit={file.series.unit}
                    selected={selected} onSelect={pick} />
                ) : <p>No comparison available. The previous edition lacks this series.</p>)}
                {selected && (
                  <PointDetails investigations={investigations} format={units.format} file={file} month={selected} focus={file.editions[focus]} overlays={overlays} revealed={revealed} linkedOutcome={view.outcome} />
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
                <DataStamp index={index} file={file} credit={notices.find(n => n.id === file.series.id)?.credit} />
              </>
            ) : (
              off ? <p role="status">{notShown(entry!.label)} Please choose another series.</p>
                : missing ? <p role="alert">{entry?.label} is not available yet. Please try again later or choose another series.</p>
                : <p>Loading {entry?.label}…</p>
            )}
          </>
        )}
      </div>
    </main>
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
