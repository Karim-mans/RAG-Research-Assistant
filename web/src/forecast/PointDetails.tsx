import { dayName, kind, monthName } from "../chart/model";
import { figure, outcomeDiffers } from "./display";
import type { ForecastSeriesFile, Scored, SeriesEdition } from "./types";
import type { Investigations } from "./investigations";
import { Investigate } from "./Investigate";
import { OBSERVATION_SCOPE } from "./observations";

type Props = {
  investigations: Investigations;
  file: ForecastSeriesFile;
  /** The series' display format, as the chart uses it; workbook cells keep their original precision. */
  format: (value: number) => string;
  month: string;
  focus: SeriesEdition;
  overlays: string[];
  revealed: boolean;
  linkedOutcome: string | null;
};

export function PointDetails({ file, format, month, focus, overlays, revealed, linkedOutcome, investigations }: Props) {
  const change = file.changes.find(c => c.period === month && c.to_edition === focus.edition);
  const previous = change && file.editions.find(e => e.edition === change.from_edition);
  const prior = previous?.values.find(v => v.period === month);
  const comparisons = file.editions.filter(e => overlays.includes(e.edition) &&
    (!e.history_through || month >= e.history_through));
  const observations = revealed ? file.latest_observations.filter(o => o.date.startsWith(month)) : [];
  const scope = OBSERVATION_SCOPE[file.series.id];
  const outcome = revealed && file.outcomes.find(o => o.period === month);
  const firstDiffers = outcome && outcomeDiffers(outcome.first_reported.value, outcome.latest.value);
  const latest = outcome && file.editions.find(e => e.edition === outcome.latest.edition);
  const latestCell = latest && latest.values.find(v => v.period === month);
  // A month that was already over in the focused edition, recorded or estimated, has no error, whose working would show it.
  const scored = file.errors.some(e => e.edition === focus.edition && e.period === month);
  return (
    <section className="point-details explorer-point" aria-label="Point details">
      {/* Only the heading is announced: the whole panel, links included, is too much to read on every selection. */}
      <h2 aria-live="polite" aria-atomic="true">{monthName(month)} · {file.series.label}</h2>
      {[focus, ...comparisons].map(edition => {
        const point = edition.values.find(v => v.period === month);
        if (!point) return null;
        const error = revealed && file.errors.find(e => e.edition === edition.edition && e.period === month);
        return (
          <div key={edition.edition} className="point-source">
            <h3>{monthName(edition.edition)} edition · {kind({ id: edition.edition, lastHistory: edition.history_through }, month)}</h3>
            <p>{format(point.value)} · released {dayName(edition.released_on)}</p>
            <Workbook edition={edition} cell={point.cell} value={point.value} />
            {edition === focus && change && previous && prior && (
              <div>
                <p>Change since {monthName(previous.edition)} · {figure(point.value)} − {figure(prior.value)} = {figure(change.size)} {file.series.unit}</p>
                <Workbook edition={previous} cell={prior.cell} value={prior.value} />
              </div>
            )}
            {error && (
              <>
                <Working label="Latest outcome" file={file} month={month} forecast={point.value} score={error.latest} />
                {firstDiffers && (
                  <Working label="First-reported outcome" file={file} month={month} forecast={point.value} score={error.first_reported} />
                )}
              </>
            )}
          </div>
        );
      })}
      {latest && latestCell && latest !== focus && !scored && (
        <div className="point-source">
          <h3>Latest outcome · {monthName(latest.edition)} edition</h3>
          <p>{format(latestCell.value)}</p>
          <Workbook edition={latest} cell={latestCell.cell} value={latestCell.value} />
        </div>
      )}
      <Investigate key={[file.series.id, month, focus.edition, revealed, ...overlays].join(":")}
        investigations={investigations} file={file} month={month} focus={focus} comparisons={comparisons} revealed={revealed} linkedOutcome={linkedOutcome} />
      {observations.length > 0 && (
        <details className="point-source">
          <summary>
            Provisional observations · {observations.length} from the EIA data API
            {scope && ` · ${scope.label}`}
          </summary>
          {scope && <p className="observation-scope">{scope.note}</p>}
          {observations.map(o => (
            <div key={o.date}>
              <p>{dayName(o.date)} · {format(o.value)}</p>
              <p>{o.request}</p>
            </div>
          ))}
        </details>
      )}
    </section>
  );
}

// The link names the cell and the value exactly as the workbook holds it.
function Workbook({ edition, cell, value }: { edition: SeriesEdition; cell: string; value: number }) {
  return (
    <a href={edition.url} target="_blank" rel="noopener noreferrer">
      {edition.file_name} · {edition.sheet}!{cell} · {figure(value)}
    </a>
  );
}

// The file checker resolves every scored error to the outcome cell from the same target month.
function Working({ label, file, month, forecast, score }: {
  label: string; file: ForecastSeriesFile; month: string; forecast: number; score: Scored;
}) {
  const edition = file.editions.find(e => e.edition === score.edition)!;
  const outcome = edition.values.find(v => v.period === month)!;
  return (
    <div>
      <p>{label} · {monthName(score.edition)} edition</p>
      <Workbook edition={edition} cell={outcome.cell} value={outcome.value} />
      <p>Forecast minus outcome · {figure(forecast)} − {figure(outcome.value)} = {figure(score.error)} {file.series.unit}</p>
    </div>
  );
}
