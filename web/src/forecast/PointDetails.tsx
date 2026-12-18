import { dayName, monthName } from "../chart/model";
import type { ForecastSeriesFile, Scored, SeriesEdition } from "./types";
import { Investigate } from "./Investigate";

type Props = {
  canInvestigate?: boolean;
  file: ForecastSeriesFile;
  month: string;
  focus: SeriesEdition;
  overlays: string[];
  revealed: boolean;
};

export function PointDetails({ file, month, focus, overlays, revealed, canInvestigate }: Props) {
  const change = file.changes.find(c => c.period === month && c.to_edition === focus.edition);
  const previous = change && file.editions.find(e => e.edition === change.from_edition);
  const prior = previous?.values.find(v => v.period === month);
  const comparisons = file.editions.filter(e => overlays.includes(e.edition) &&
    (!e.history_through || month >= e.history_through));
  const observations = revealed ? file.latest_observations.filter(o => o.date.startsWith(month)) : [];
  const outcome = revealed && file.outcomes.find(o => o.period === month);
  const latest = outcome && file.editions.find(e => e.edition === outcome.latest.edition);
  const latestCell = latest && latest.values.find(v => v.period === month);
  return (
    <section className="point-details explorer-point" aria-label="Point details" aria-live="polite">
      <h2>{monthName(month)} · {file.series.label}</h2>
      {[focus, ...comparisons].map(edition => {
        const point = edition.values.find(v => v.period === month);
        if (!point) return null;
        const history = edition.history_through && month <= edition.history_through;
        const error = revealed && file.errors.find(e => e.edition === edition.edition && e.period === month);
        return (
          <div key={edition.edition} className="point-source">
            <h3>{monthName(edition.edition)} edition · {history ? "history" : "forecast"}</h3>
            <p>{point.value} {file.series.unit} · released {dayName(edition.released_on)}</p>
            <Workbook edition={edition} cell={point.cell} />
            {edition === focus && change && previous && prior && (
              <div>
                <p>Change since {monthName(previous.edition)} · {point.value} − {prior.value} = {change.size} {file.series.unit}</p>
                <Workbook edition={previous} cell={prior.cell} />
              </div>
            )}
            {error && (
              <>
                <Working label="Latest outcome" file={file} month={month} forecast={point.value} score={error.latest} />
                {error.first_reported.edition !== error.latest.edition && (
                  <Working label="First-reported outcome" file={file} month={month} forecast={point.value} score={error.first_reported} />
                )}
              </>
            )}
          </div>
        );
      })}
      {latest && latestCell && latest !== focus && focus.history_through && month <= focus.history_through && (
        <div className="point-source">
          <h3>Latest outcome · {monthName(latest.edition)} edition</h3>
          <p>{latestCell.value} {file.series.unit}</p>
          <Workbook edition={latest} cell={latestCell.cell} />
        </div>
      )}
      {canInvestigate && <Investigate key={[file.series.id, month, focus.edition, revealed, ...overlays].join(":")}
        file={file} month={month} focus={focus} comparisons={comparisons} revealed={revealed} />}
      {observations.length > 0 && (
        <details className="point-source">
          <summary>Provisional observations · {observations.length} from the EIA data API</summary>
          {observations.map(o => (
            <div key={o.date}>
              <p>{dayName(o.date)} · {o.value} {file.series.unit}</p>
              <p>{o.request}</p>
            </div>
          ))}
        </details>
      )}
    </section>
  );
}

function Workbook({ edition, cell }: { edition: SeriesEdition; cell: string }) {
  return (
    <a href={edition.url} target="_blank" rel="noopener noreferrer">
      {edition.file_name} · {edition.sheet}!{cell}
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
      <Workbook edition={edition} cell={outcome.cell} />
      <p>Forecast minus outcome · {forecast} − {outcome.value} = {score.error} {file.series.unit}</p>
    </div>
  );
}
