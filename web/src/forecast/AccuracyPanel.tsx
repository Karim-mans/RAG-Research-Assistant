import { useId } from "react";
import { monthName } from "../chart/model";
import { Part } from "../Part";
import type { AccuracyBand, ForecastSeriesFile } from "./types";
import { finite, known } from "../known";

type Format = (value: number) => string;

type Props = { file: ForecastSeriesFile; title?: string; format: Format; first: boolean; onChange: (first: boolean) => void };

export function AccuracyPanel(props: Props) {
  return <Part name="The accuracy of past forecasts"><Panel {...props} /></Part>;
}

function Panel({ file, title = "Forecast accuracy", format, first, onChange }: Props) {
  const bands = first ? file.accuracy.first_reported : file.accuracy.latest;
  const id = useId(); // a topic page shows several panels
  const limited = bands.find(band => band.thin);
  return (
    <section className="accuracy" aria-labelledby={`${id}-heading`}>
      <div className="accuracy-heading">
        <h2 id={`${id}-heading`}>{title}</h2>
        <div className="field">
          <label htmlFor={`${id}-basis`}>Score accuracy against</label>
          <select id={`${id}-basis`} value={first ? "first" : "latest"} onChange={e => onChange(e.target.value === "first")}>
            <option value="latest">Latest outcome</option>
            <option value="first">First-reported outcome</option>
          </select>
        </div>
      </div>
      <p>All scored forecasts for {file.series.label} across the archive, whatever the chart shows.</p>
      {bands.some(band => band.periods_differ_between_bands) && (
        <p><strong>Compare with care.</strong> The groups cover different target months.</p>
      )}
      <div className="accuracy-bands">
        {bands.map(band => <Band key={band.band} data={band} format={format} />)}
      </div>
      {limited && (
        <p>Limited coverage means fewer than {limited.min_target_periods} distinct months.
          Several editions can forecast the same month, so a few months can dominate the result.</p>
      )}
      <p>Mean error shows the average direction of the miss. High and low forecasts can cancel out.
        The percentage measures the size of each miss regardless of direction, then averages those sizes.</p>
    </section>
  );
}

function count(n: number, noun: string) {
  return `${known(n)} ${noun}${n === 1 ? "" : "s"}`;
}

function percentageText(value: number | null) {
  if (value === null) return "Unavailable";
  return value > 0 && value < 0.1 ? "Less than 0.1%" : `${finite(value).toFixed(1)}%`;
}

function Band({ data, format }: { data: AccuracyBand; format: Format }) {
  const { evaluation_period: period, mean_error: error, mean_absolute_percentage_error: percentage } = data;
  return (
    <div className="accuracy-band">
      <h3>{data.band.replace("-", "–")} months ahead</h3>
      {period && error !== null ? (
        <>
          <dl>
            <dt>Mean error</dt>
            <dd>{format(Math.abs(finite(error)))}{error > 0 ? " too high" : error < 0 ? " too low" : " on average"}</dd>
            <dt>Mean absolute percentage error</dt>
            <dd>{percentageText(percentage)}</dd>
          </dl>
          {data.percentage_count < data.count && (
            <p>Percentage based on {data.percentage_count} of {count(data.count, "forecast")}. Zero outcomes are excluded.</p>
          )}
          <p>{count(data.count, "forecast")} from {count(data.editions, "edition")}</p>
          <p>{count(data.target_periods, "distinct month")}</p>
          <p>{monthName(period.from, "short")}{period.from !== period.through && ` to ${monthName(period.through, "short")}`}</p>
        </>
      ) : <p>No forecasts scored yet</p>}
      {data.thin && <strong>Limited coverage</strong>}
    </div>
  );
}
