// The site's forecast chart, drawn as docs/design-system.md sets out: history, forecast, earlier editions, outcome
// and latest observation each with their own mark, and a dotted marker at the edition's last historical month. A topic
// page's chart adds the daily or weekly values as a thin line of their own and puts the marker on the day of publication.
// The points of the edition in focus are one keyboard stop: arrow keys move between them, Enter picks one.
import { useId, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { localPoint } from "@visx/event";
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { Part } from "../Part";
import { dayName, dollars, kind, lines, monthName, monthsBetween, outcomes } from "./model";
import type { Edition, Observation, Outcome, PeriodForecast } from "./types";
import { finite } from "../known";

interface Props {
  height?: number;
  editions: Edition[];
  /** Index of the edition in focus. */
  focus: number;
  changedMonths?: string[];
  /** Indexes of the other editions whose forecasts are drawn behind it. */
  overlays: number[];
  showOutcome: boolean;
  /** What happened; by default the newest edition's history. */
  outcomes?: Outcome[];
  /** A forecast's error against its outcome, written out, or null where it has none; shown once revealed. */
  error?: (edition: string, month: string) => string | null;
  /** Provisional values after the newest edition's history; none in the prototype's sample. */
  observations?: Observation[];
  /** Forecasts for whole periods, each drawn as one mark with its range: no line joins them, since none was forecast. */
  periods?: PeriodForecast[];
  /** Months that have no value: they keep their place on the axis, and the line breaks there. */
  missing?: string[];
  /** What the line is, when it is no edition of an outlook: it then has no edition marker. */
  name?: string;
  /** Daily or weekly values over the whole range: a line apart from the monthly ones, named for screen readers. */
  recent?: { label: string; values: Observation[] };
  /** The day the edition in focus was published (YYYY-MM-DD): the marker stands there, not at its last historical month. */
  published?: string;
  /** The monthly figures are for the month's last day, as storage is, and not for the whole month. */
  monthEnd?: boolean;
  /** Names the series and its unit, for screen readers. */
  unit: string;
  selected: string | null;
  onSelect: (month: string) => void;
  /** A value with its unit, and a value axis label; dollars by default. */
  format?: (value: number) => string;
  axis?: (value: number) => string;
  /** The first and last month shown, as YYYY-MM; every month when left out. */
  range?: { from: string; through: string };
}

// The pointer's nearest point: a month of the edition in focus or of an overlaid edition.
interface Hover {
  index: number;
  month: string;
}


const MARGIN = { top: 16, right: 16, bottom: 34, left: 44 };

// Fills its container's width; jsdom has no ResizeObserver, so tests draw at the fallback width.
export function useWidth(fallback = 720) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  // Measured before the first paint, so a phone never shows a frame of the wider fallback chart.
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box || typeof ResizeObserver === "undefined") return;
    setWidth(box.clientWidth || fallback);
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width || fallback));
    observer.observe(box);
    return () => observer.disconnect();
  }, [fallback]);
  return [ref, width] as const;
}

// "Jan 2026" at the axis's 13 px and a gap, so that two names never run into one.
const AXIS_NAME = 62;

// The months named on the axis: every January and July (January alone on a phone) where the names fit side by side, else
// every January, else that of every second year, third year and so on.
function axisMonths(months: string[], xOf: (month: string) => number, every: number): string[] {
  const named = months.filter((m) => (Number(m.slice(0, 4)) * 12 + Number(m.slice(5)) - 1) % every === 0);
  const fits = named.every((m, i) => i === 0 || xOf(m) - xOf(named[i - 1]) >= AXIS_NAME);
  return fits ? named : axisMonths(months, xOf, every === 6 ? 12 : every + 12);
}

export function ForecastChart(props: Props) {
  return <Part name="This chart"><Chart {...props} /></Part>;
}

function Chart({
  editions, focus, changedMonths = [], overlays, showOutcome, outcomes: given, error, observations = [], recent, published,
  monthEnd = false, periods = [], missing = [], name, unit, selected, onSelect, height = 380, format = dollars,
  axis = (v) => `$${v}`, range,
}: Props) {
  const chartId = useId();
  const moved = useRef(false);
  useEffect(() => {
    if (moved.current) document.getElementById(`${chartId}-point-${selected}`)?.focus();
    moved.current = false;
  }, [chartId, selected]);

  const [box, width] = useWidth();
  const [hovered, setHovered] = useState<Hover | null>(null);
  const edition = editions[focus];
  const newest = editions[editions.length - 1];
  const shown = (month: string) => !range || (month >= range.from && month <= range.through);
  const within = <T extends { month: string }>(list: T[]) => list.filter((p) => shown(p.month));
  const known = [...new Set([...editions.flatMap((e) => e.points.map((p) => p.month)), ...missing])].filter(shown).sort();
  // Forecasts for whole periods lie months apart, so the axis runs through every month up to the end of the range.
  const months = periods.length && range && known.length ? monthsBetween(known[0], range.through) : known;
  const narrow = width < 520;
  const innerWidth = width - MARGIN.left - MARGIN.right;
  const innerHeight = height - MARGIN.top - MARGIN.bottom;
  const overlaid = overlays.filter((i) => i !== focus && editions[i]);
  const drawn = [edition, ...overlaid.map((i) => editions[i])];
  const observed = observations.filter((o) => shown(o.date.slice(0, 7)));
  const daily = (recent?.values ?? []).filter((o) => months.includes(o.date.slice(0, 7)));
  const outcomePoints = within(given ?? outcomes(newest).map((p) => ({ month: p.month, value: p.value, edition: newest.id })));
  const revealed = showOutcome ? outcomePoints : [];
  if (!drawn.some(e => e.points.some(p => shown(p.month))) && !revealed.length && !observed.length) {
    return <div ref={box}><p role="status">No values in these years. Choose another year range or edition.</p></div>;
  }
  const top = Math.ceil(Math.max(
    ...drawn.flatMap((e) => within(e.points).map((p) => p.value)), ...revealed.map((p) => p.value), ...observed.map((o) => o.value),
    ...periods.map((p) => p.high ?? p.value), ...daily.map((o) => o.value),
  ));
  // Rates can fall below zero; the axis starts at zero otherwise.
  const bottom = Math.min(
    0, ...drawn.flatMap((e) => within(e.points).map((p) => p.value)), ...revealed.map((p) => p.value), ...observed.map((o) => o.value),
    ...periods.map((p) => p.low ?? p.value), ...daily.map((o) => o.value),
  );
  // The day a month's point stands level with: its middle, or its end for an end-of-month figure.
  const level = monthEnd ? 30 : 15;
  // On a topic page the first and last month have room for all their days, with or without the daily line.
  const room = published ? [level / 30, (31 - level) / 30] : [0, 0];
  const x = scaleLinear({ domain: [-room[0], months.length - 1 + room[1]], range: [0, innerWidth] });
  const y = scaleLinear({ domain: [bottom, top], range: [innerHeight, 0], nice: true });
  const xOf = (month: string) => x(months.indexOf(month));
  // A daily observation sits at its day within the month, so it is not mistaken for a monthly value.
  const xOfDay = (date: string) => x(months.indexOf(date.slice(0, 7)) + (Number(date.slice(8, 10)) - level) / 30);
  // visx breaks a line at a point that is not defined, so a missing month goes in as one.
  const broken = (points: Edition["points"]) => missing.length === 0 ? points
    : [...points, ...missing.filter(shown).map((month) => ({ month, value: NaN, cell: "" }))].sort((a, b) => a.month.localeCompare(b.month));
  const defined = (p: { value: number }) => !Number.isNaN(p.value);
  const at = { x: (p: { month: string }) => xOf(p.month), y: (p: { value: number }) => y(finite(p.value)) };
  const history = within(lines(edition).history);
  const estimate = within(lines(edition).estimate);
  const forecast = within(lines(edition).ahead);
  // One keyboard target per month. The focused edition wins overlaps, but a gap in it
  // must not make a visible comparison point unreachable.
  const targets = new Map<string, Edition["points"][number] & { index: number }>();
  for (const index of [focus, ...overlaid]) {
    const visible = index === focus ? edition.points : lines(editions[index]).forecast;
    for (const point of within(visible)) {
      if (!targets.has(point.month)) targets.set(point.month, { ...point, index });
    }
  }
  const points = [...targets.values()].sort((a, b) => a.month.localeCompare(b.month));
  const current: Hover | null = selected ? { index: targets.get(selected)?.index ?? focus, month: selected } : hovered;

  // Roving focus: one point is in the tab order; arrow keys pick and focus its neighbours.
  const stop = points.some((p) => p.month === selected) ? selected : points[0]?.month;
  const clamp = (i: number, length: number) => Math.min(length - 1, Math.max(0, i));

  function keys(event: KeyboardEvent, month: string) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(month);
      return;
    }
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: -points.length, End: points.length }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const next = points[clamp(points.findIndex((p) => p.month === month) + step, points.length)].month;
    if (next === month) return;
    moved.current = true;
    onSelect(next);
  }

  // A tap or hover anywhere over the plot picks the nearest month, so points need no 44 px targets; where overlaid
  // editions share the month, the line nearest the pointer.
  function nearest(event: MouseEvent<SVGElement>): Hover | null {
    const pointer = localPoint(event);
    if (!pointer) return null;
    const month = months[clamp(Math.round(x.invert(pointer.x - MARGIN.left)), months.length)];
    const lineAt = (index: number) =>
      (index === focus ? edition.points : lines(editions[index]).forecast).find((p) => p.month === month);
    const near = [focus, ...overlaid]
      .filter((index) => lineAt(index))
      .map((index) => ({ index, month, distance: Math.abs(y(lineAt(index)!.value) - (pointer.y - MARGIN.top)) }))
      .sort((a, b) => a.distance - b.distance)[0];
    return near ? { index: near.index, month } : null;
  }

  const tipEdition = current && editions[current.index];
  const tip = current && tipEdition && within(tipEdition.points).find((p) => p.month === current.month);
  const yTicks = y.ticks(narrow ? 4 : 5);
  const peak = outcomePoints.reduce((a, b) => (b.value > a.value ? b : a), outcomePoints[0]);
  // In the newest edition the outcome is its own history: drawing both would hide the outcome under the history line.
  const latest = focus === editions.length - 1;
  const outcomeLine = showOutcome && (
    <g className="outcome-line">
      <LinePath className="outcome" data={outcomePoints} {...at} />
      {outcomePoints.map((p) => (
        <circle
          key={p.month}
          className="outcome-dot"
          cx={xOf(p.month)}
          cy={y(p.value)}
          r={narrow ? 1.75 : 2.5}
          role="img"
          aria-label={outcomeLabel(p, format)}
        />
      ))}
    </g>
  );
  // Phone-width dots stay smaller than the gap between months, so a run of them reads as points, not a bar.
  const radius = narrow ? 2 : 3;
  const calloutText = peak ? `${format(peak.value)} in ${monthName(peak.month)}` : "";
  const callout = peak ? calloutBox(xOf(peak.month), y(peak.value), innerWidth, calloutText) : null;
  const tipError = tip && tipEdition && showOutcome ? error?.(tipEdition.id, tip.month) ?? null : null;
  const tipLines = tip && tipEdition ? tooltipLines(
    `${monthName(tip.month, "short")}: ${format(tip.value)}`,
    name ?? `${kind(tipEdition, tip.month)} in ${monthName(tipEdition.id, "short")} edition`,
    tipError && `error ${tipError}`,
    innerWidth,
  ) : null;
  // The month's point in every edition drawn, which the tooltip leaves in view to compare.
  const monthPoints = tip ? [edition.points, ...overlaid.map((i) => lines(editions[i]).forecast)].flatMap(within)
    .filter((p) => p.month === tip.month)
    .map((p) => ({ left: xOf(p.month) - 4, right: xOf(p.month) + 4, top: y(p.value) - 4, bottom: y(p.value) + 4 })) : [];
  const tipBox = tip && tipLines ? placeTooltip(xOf(tip.month), y(tip.value), innerWidth, innerHeight, tipLines,
    showOutcome ? callout : null, monthPoints) : null;
  const marked = published?.slice(0, 7) ?? edition.lastHistory;
  const marker = published
    ? { x: xOfDay(published), name: `Published ${dayName(published)}` }
    : { x: xOf(marked ?? ""), name: narrow ? edition.name.replace(/ (\d\d)(\d\d)$/, " ’$2") : `${edition.name} edition` };
  const markerX = !name && marked && months.includes(marked) ? marker.x : null;
  // The name stands right of its marker, or left of it where the chart's edge would cut it off (13 px semibold).
  const nameFits = markerX !== null && markerX + 6 + marker.name.length * 7.6 <= innerWidth + MARGIN.right;
  const axisNames = axisMonths(months, xOf, narrow ? 12 : 6);

  return (
    <div className={narrow ? "chart narrow" : "chart"} ref={box}>
      <svg
        width={width}
        height={height}
        role="group"
        aria-label={`${name ?? `${edition.name} edition`}, ${unit}`}
        // Hover is read over the whole plot, the points included, so moving onto a dot keeps its tooltip.
        onPointerMove={(e) => setHovered(nearest(e))}
        onPointerLeave={() => setHovered(null)}
      >
        <Group left={MARGIN.left} top={MARGIN.top}>
          {yTicks.map((v) => (
            <g key={v} className="grid">
              <line x1={0} x2={innerWidth} y1={y(v)} y2={y(v)} />
              <text x={-8} y={y(v) + 4} textAnchor="end">{axis(v)}</text>
            </g>
          ))}
          {axisNames.map((m) => (
            <text key={m} className="axis-label" x={xOf(m)} y={innerHeight + 24} textAnchor="middle">
              {monthName(m, "short")}
            </text>
          ))}
          {overlaid.map((i) => (
            <LinePath
              key={editions[i].id}
              className="earlier"
              data={within(lines(editions[i]).forecast)}
              {...at}
              role="img"
              aria-label={`Forecast of the ${editions[i].name} edition`}
            />
          ))}
          {outcomeLine}
          {recent && daily.length > 0 && (
            <LinePath className="daily" data={daily} x={(o) => xOfDay(o.date)} y={(o) => y(o.value)} role="img"
              aria-label={`${recent.label}, ${dayName(daily[0].date)} to ${dayName(daily[daily.length - 1].date)}`} />
          )}
          {!(latest && showOutcome) && <LinePath className="history" data={broken(history)} defined={defined} {...at} />}
          {estimate.length > 0 && <LinePath className="estimate" data={broken(estimate)} defined={defined} {...at} />}
          <LinePath className="forecast" data={broken(forecast)} defined={defined} {...at} />
          {observed.map((o) => (
            <path
              key={o.date}
              className="observed"
              d={`M${xOfDay(o.date)},${y(o.value) - 5}l5,5l-5,5l-5,-5z`}
              aria-label={`Latest observation, ${dayName(o.date)}: ${format(o.value)}, provisional`}
              role="img"
            />
          ))}
          {periods.map((p) => <PeriodMark key={p.name} forecast={p} x={xOf(p.month)} y={y} right={innerWidth} format={format} />)}
          {markerX !== null && (
            <>
              <line className="edition-marker" x1={markerX} x2={markerX} y1={0} y2={innerHeight} />
              <text className="edition-label" y={innerHeight - 8} x={markerX + (nameFits ? 6 : -6)}
                textAnchor={nameFits ? "start" : "end"}>{marker.name}</text>
            </>
          )}
          <rect
            className="hit"
            width={innerWidth}
            height={innerHeight}
            onClick={(e) => {
              const near = nearest(e);
              if (near && targets.has(near.month)) onSelect(near.month);
            }}
          />
          <g aria-hidden="true" pointerEvents="none">
            {points.filter(p => p.index === focus && changedMonths.includes(p.month)).map(p => (
              <circle key={p.month} cx={xOf(p.month)} cy={y(p.value)} r={narrow ? 4 : 6}
                fill="none" stroke="var(--ink)" strokeWidth={1} />
            ))}
          </g>
          <g>
            {points.map((p) => (
              <circle
                key={p.month}
                id={`${chartId}-point-${p.month}`}
                role="button"
                tabIndex={p.month === stop ? 0 : -1}
                onKeyDown={(e) => keys(e, p.month)}
                aria-label={`${monthName(p.month)}: ${format(p.value)}, ${kind(editions[p.index], p.month)}${p.index === focus ? "" : " in " + editions[p.index].name}`}
                className={`point ${p.index === focus ? kind(edition, p.month) : "earlier"}${p.month === selected ? " selected" : ""}`}
                cx={xOf(p.month)}
                cy={y(p.value)}
                r={p.month === selected ? radius * 2 : radius}
                onClick={() => onSelect(p.month)}
              />
            ))}
          </g>
          {showOutcome && peak && callout && !(tipBox && overlaps(tipBox, callout)) && (
            <g className="callout" aria-hidden="true">
              <line x1={xOf(peak.month) + 5} y1={y(peak.value)} x2={callout.left - 4} y2={y(peak.value) + 14} />
              <text x={callout.left} y={callout.bottom - 4}>{calloutText}</text>
            </g>
          )}
          {tipBox && tipLines && (
            <g className="tooltip" aria-hidden="true" transform={`translate(${tipBox.left},${tipBox.top})`}>
              <rect width={tipBox.right - tipBox.left} height={tipBox.bottom - tipBox.top} rx={2} />
              {tipLines.map((line, i) => (
                <text key={line} x={8} y={19 + i * TIP_LINE}>{line}</text>
              ))}
            </g>
          )}
        </Group>
      </svg>
    </div>
  );
}

function PeriodMark({ forecast: { name, value, low, high }, x, y, right, format }: {
  forecast: PeriodForecast; x: number; y: (value: number) => number; right: number; format: (value: number) => string;
}) {
  const range = low !== null && high !== null ? { low, high } : null;
  const label = `Forecast for ${name}: average ${format(value)}` + (range ? `, lowest ${format(range.low)}, highest ${format(range.high)}` : "");
  return (
    <g className="period-forecast" role="img" aria-label={label}>
      {range && <path d={`M${x - 5},${y(range.high)}h10m-5,0V${y(range.low)}m-5,0h10`} />}
      <circle cx={x} cy={y(value)} r={4.5} />
      {/* Beside the mark, on the side with room for it. */}
      <text x={x + 60 > right ? x - 10 : x + 10} y={y(value) + 4} textAnchor={x + 60 > right ? "end" : "start"}>{format(value)}</text>
    </g>
  );
}

function outcomeLabel(outcome: Outcome, format: (value: number) => string) {
  const first = outcome.firstReported;
  const earlier = first ? `; first reported as ${format(first.value)} in the ${monthName(first.edition)} edition` : "";
  return `Outcome for ${monthName(outcome.month)}: ${format(outcome.value)}, as the ${monthName(outcome.edition)} edition records it${earlier}`;
}

export interface Box { left: number; top: number; right: number; bottom: number }

const TIP_HEIGHT = 28;
export const TIP_LINE = 18;
export const TIP_CHAR = 7.2;

// "Mar 2027: $4.52, forecast in Apr 2026 edition" (and its error, once revealed) on one line where it fits, else a
// line for each part.
function tooltipLines(value: string, mark: string, error: string | null, width: number) {
  const parts = [value, mark, ...(error ? [error] : [])];
  const one = parts.join(", ");
  return one.length * TIP_CHAR + 16 <= width ? [one] : parts.map((part) => part[0].toUpperCase() + part.slice(1));
}

export function overlaps(a: Box, b: Box) {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

// One callout per chart: a leader line from the highest outcome to its label in clear space to the right. Widths are
// estimated from the font sizes in chart.css (15 px semibold here, 13 px in the tooltip).
function calloutBox(x: number, y: number, width: number, text: string): Box {
  const left = Math.min(x + 24, width - 170);
  return { left, top: y + 5, right: left + text.length * 9, bottom: y + 24 };
}

// Above the point, so a finger on a phone does not cover it. Where that covers the callout or one of the month's points,
// it goes below, else to the top or bottom of the plot, else beside the point; the place that covers least wins. If
// every place covers the callout, the chart drops the callout while the tooltip shows.
export function placeTooltip(x: number, y: number, width: number, height: number, lines: string[], callout: Box | null,
  points: Box[]): Box {
  const w = Math.max(...lines.map((line) => line.length)) * TIP_CHAR + 16;
  const h = TIP_HEIGHT + (lines.length - 1) * TIP_LINE;
  const at = (left: number, top: number): Box => {
    const inside = { left: Math.max(0, Math.min(left, width - w)), top: Math.max(0, Math.min(top, height - h)) };
    return { ...inside, right: inside.left + w, bottom: inside.top + h };
  };
  const centred = x - w / 2;
  const places = [at(centred, y - h - 16), at(centred, y + 16), at(centred, 0), at(centred, height - h),
    at(x + 16, y - h / 2), at(x - w - 16, y - h / 2)];
  // The callout's words matter more than any one point.
  const covered = (box: Box) => (callout && overlaps(box, callout) ? points.length + 1 : 0) +
    points.filter((point) => overlaps(box, point)).length;
  return places.reduce((best, place) => (covered(place) < covered(best) ? place : best));
}
