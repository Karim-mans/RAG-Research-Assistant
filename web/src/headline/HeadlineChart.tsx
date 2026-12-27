// The chart beside the title on Home and the topic pages: what happened, the newest forecast, and every earlier edition's
// forecast behind them. It is a picture with its words in a label; the page's own charts below have the points.
import { scaleLinear } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { useWidth } from "../chart/ForecastChart";
import { dayName, lines, monthName, monthsBetween } from "../chart/model";
import type { Point } from "../chart/types";
import { asChartEdition, unitFormat } from "../forecast/display";
import { OBSERVATION_SCOPE } from "../forecast/observations";
import { finite, known } from "../known";
import { Part } from "../Part";
import type { Outlook, Recent } from "../topic/series";
import "./headline.css";

type Props = Outlook & {
  /** The newest daily or weekly value, shown with its credit. */
  recent?: Recent | null;
  /** The latest value and the yearly figures under the chart, as on the topic pages; a caption without them. */
  figures?: boolean;
};

/** Holds the chart's place while its file loads, so that nothing under the band moves when it comes. */
export function HeadlineSpace() {
  return <div className="headline" />;
}

export function HeadlineChart(props: Props) {
  return <Part name="The chart of past and present forecasts"><Chart {...props} /></Part>;
}

// What a yearly figure is, by the series' yearly rule (topic/summary.ts has the same in a sentence).
const YEARLY = {
  mean: (year: number) => `${year} average`, sum: (year: number) => `${year} total`, december: (year: number) => `End of ${year}`,
};

function Chart({ file, edition, recent, figures = false }: Props) {
  const [box, width] = useWidth(600);
  const { unit, label, yearly_rule: rule } = file.series;
  const { format, axis, priceUnit } = unitFormat(unit);
  const year = Number(edition.edition.slice(0, 4));

  // As on a topic page's own chart: from the January of the year before the edition to the end of its forecast.
  const months = monthsBetween(`${year - 1}-01`, edition.values[edition.values.length - 1].period);
  const within = (points: Point[]) => points.filter((p) => months.includes(p.month));
  const newest = lines(asChartEdition(edition));
  const [history, forecast] = [within(newest.history), within(newest.forecast)];
  const earlier = file.editions.filter((e) => e.edition < edition.edition)
    .map((e) => ({ edition: e.edition, points: within(lines(asChartEdition(e)).forecast) }))
    .filter((e) => e.points.length > 1);
  const now = history.at(-1);
  const end = forecast.at(-1);
  if (!end) return null;

  const narrow = width < 480;
  const height = narrow ? 190 : 270;
  const margin = { top: 22, right: narrow ? 66 : 92, bottom: 26, left: 44 };
  const values = [...history, ...forecast, ...earlier.flatMap((e) => e.points)].map((p) => finite(p.value));
  const [low, high] = [Math.min(...values), Math.max(...values)];
  const spare = (high - low || Math.abs(high) || 1) * 0.06;
  const x = scaleLinear({ domain: [0, months.length - 1], range: [margin.left, width - margin.right] });
  const y = scaleLinear({ domain: [low - spare, high + spare], range: [height - margin.bottom, margin.top] });
  const xOf = (month: string) => x(months.indexOf(month));
  const line = { x: (p: Point) => xOf(p.month), y: (p: Point) => y(p.value) };
  // The large label has room for a whole number, or for the cents of a small price.
  const short = (value: number) => priceUnit && Math.abs(value) < 20 ? format(value) : axis(Math.round(value));
  const drawnFrom = earlier[0]?.edition;

  return (
    <div className="headline" ref={box}>
      <svg width={width} height={height} role="img" aria-label={`${known(label)}, ${known(unit)}: `
        + `${now ? `${format(now.value)} in ${monthName(now.month)}, and ` : ""}${format(end.value)} forecast for ${monthName(end.month)}.`
        + (drawnFrom ? ` The forecasts since ${monthName(drawnFrom)} are drawn behind.` : "")}>
        {y.ticks(3).map((v) => (
          <g key={v} className="headline-grid">
            <line x1={margin.left} x2={width - margin.right} y1={y(v)} y2={y(v)} />
            <text x={margin.left - 8} y={y(v) + 4} textAnchor="end">{axis(v)}</text>
          </g>
        ))}
        {months.filter((m) => m.endsWith("-01")).map((m) => (
          <g key={m} className="headline-grid">
            <line x1={xOf(m)} x2={xOf(m)} y1={margin.top} y2={height - margin.bottom} />
            <text x={xOf(m) + 6} y={height - 8}>{m.slice(0, 4)}</text>
          </g>
        ))}
        {earlier.map((e, i) => (
          <LinePath key={e.edition} data={e.points} {...line} className="headline-earlier" pathLength={1}
            style={{ animationDelay: `${i * 30}ms` }} />
        ))}
        <LinePath data={history} {...line} className="headline-history" />
        <LinePath data={forecast} {...line} className="headline-forecast" />
        {now && <circle className="headline-now" cx={xOf(now.month)} cy={y(now.value)} r={5} />}
        <text className="headline-end" x={xOf(end.month) + 8} y={y(end.value) + 1}>{short(end.value)}</text>
        <text x={xOf(end.month) + 8} y={y(end.value) + 18}>{monthName(end.month, "short")}</text>
      </svg>
      <ul className="headline-key">
        <li>{unit[0].toUpperCase() + unit.slice(1)}</li>
        {now && <li><i className="history-line" />What happened</li>}
        {drawnFrom && <li><i className="earlier-line" />Earlier forecasts</li>}
        <li><i className="forecast-line" />Newest forecast</li>
      </ul>
      {figures ? <Figures file={file} edition={edition} recent={recent} year={year} yearly={YEARLY[rule]} /> : (
        <p>{label}, as the EIA forecast it in {drawnFrom ? `its outlooks from ${monthName(drawnFrom)} to ` : "its outlook of "}
          {monthName(edition.edition)}.</p>
      )}
    </div>
  );
}

function Figures({ file, edition, recent, year, yearly }: Outlook & {
  recent?: Recent | null; year: number; yearly: (year: number) => string;
}) {
  const { format, priceUnit } = unitFormat(file.series.unit);
  const of = (which: number) => file.yearly.find((y) => y.edition === edition.edition && y.year === String(which))?.value ?? null;
  const [now, next] = [of(year), of(year + 1)];
  const latest = recent?.file.values.at(-1);
  const scope = recent && OBSERVATION_SCOPE[file.series.id];
  return (
    <>
      <dl>
        {recent && latest && (
          <div>
            <dt>Latest {recent.file.series.frequency} {priceUnit ? "price" : "figure"}{scope && `, ${scope.label}`}, {dayName(latest.date).replace(/ \d+$/, "")}</dt>
            <dd>{format(latest.value)}</dd>
          </div>
        )}
        {now !== null && <div><dt>{yearly(year)}</dt><dd>{format(now)}</dd></div>}
        {next !== null && <div className="next-year"><dt>{yearly(year + 1)}, forecast</dt><dd>{format(next)}</dd></div>}
      </dl>
      <p>
        {recent && latest ? `${recent.credit}, and EIA’s ${monthName(edition.edition)} outlook`
          : `Source: EIA, Short-Term Energy Outlook, ${monthName(edition.edition)} edition`}. Yearly figures are worked out from the outlook’s months.
      </p>
    </>
  );
}
