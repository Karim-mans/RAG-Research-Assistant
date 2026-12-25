// One month's forecast as each edition gave it, over the days the editions came out, in the site's chart style
// (docs/design-system.md). It is given only the steps reached and the events the view shows, so neither its axes nor its
// labels nor its markers can tell of a later one. The line and the axes glide from step to step; every ring, figure and
// label is a real edition's, and stands at its own value from the start.
import { useRef, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { localPoint } from "@visx/event";
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { ChartKey } from "../chart/ChartKey";
import { useWidth } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { LEVEL_NAMES, LEVELS, type Importance, type ShownEvent } from "../datedEvents";
import { useGlide } from "./glide";
import type { ReplayStep } from "./replay";

const MARGIN = { top: 24, right: 16, bottom: 34, left: 44 };
// Events have rows of their own above the plot, so that ones close in time do not cover each other or the line. The
// rows are always there: one that came with an event would move the chart as the replay plays.
const ROW = 20;
const PLOT = { wide: 282, narrow: 190 };
const DAY = 24 * 60 * 60 * 1000;

const time = (day: string) => Date.parse(`${day}T00:00:00Z`);
const monthStart = (month: string) => time(`${month}-01`);
function following(month: string) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number, 1)).toISOString().slice(0, 7);
}

/** An event's marker: its level shows by size and shape as well as colour, so colour is never the only sign. One not
 * known at the step is drawn hollow. */
export function EventMark({ importance, x, y, later = false }: { importance: Importance; x: number; y: number; later?: boolean }) {
  const className = `event-mark ${importance}${later ? " later" : ""}`;
  if (importance === "major") {
    return <polygon className={className} points={`${x},${y - 8} ${x + 8},${y} ${x},${y + 8} ${x - 8},${y}`} />;
  }
  if (importance === "significant") return <rect className={className} x={x - 5} y={y - 5} width={10} height={10} />;
  return <circle className={className} cx={x} cy={y} r={3.5} />;
}

/** Each event's row: the first with room beside the one before it, else the one with most. */
function rowsOf(lefts: number[], rows: number) {
  const ends = Array<number>(rows).fill(-Infinity);
  return lefts.map(left => {
    const free = ends.findIndex(end => left - end >= ROW);
    const row = free >= 0 ? free : ends.indexOf(Math.min(...ends));
    ends[row] = left;
    return row;
  });
}

export function ReplayChart({ reached, events, picked, onPick, month, outcome, travel, label, format, axis, children }: {
  reached: ReplayStep[];
  /** The events the view shows at this step. */
  events: ShownEvent[];
  /** The ID of the event whose marker was chosen. */
  picked: string | null;
  onPick: (id: string) => void;
  month: string;
  /** What happened, once the visitor has asked for it. */
  outcome: number | null;
  /** How long the line takes to the next step while the replay plays, in milliseconds; null when it does not. */
  travel: number | null;
  /** Names the series and its unit, for screen readers. */
  label: string;
  format: (value: number) => string;
  axis: (value: number) => string;
  /** What stands between the chart and its key. */
  children?: ReactNode;
}) {
  const markers = useRef<SVGGElement>(null);
  const [box, width] = useWidth();
  const narrow = width < 520;
  const innerWidth = width - MARGIN.left - MARGIN.right;
  const innerHeight = narrow ? PLOT.narrow : PLOT.wide;
  const rows = narrow ? 3 : 2;
  const top = rows * ROW + MARGIN.top;
  const height = top + innerHeight + MARGIN.bottom;
  const points = reached.map(({ edition, value }) => ({
    id: edition.edition, at: time(edition.released_on), value: value.value, name: `${monthName(edition.edition)} edition` }));
  const current = points[points.length - 1];
  // The target month's end is known from the first step. Only a step reached can carry the axis further.
  const end = Math.max(monthStart(following(month)) - DAY, current.at);
  const values = [...points.map(p => p.value), ...(outcome === null ? [] : [outcome])];
  const settled = scaleLinear({ domain: [Math.min(0, ...values), Math.max(...values)], range: [innerHeight, 0], nice: true });
  const { line, tip, axes: [start, until, low, high] } = useGlide(points, [points[0].at, end, ...settled.domain()], travel);
  const x = scaleLinear({ domain: [start, until], range: [0, innerWidth] });
  const y = scaleLinear({ domain: [low, high], range: [innerHeight, 0] });
  // On its way to a wider range, the axis has no room yet for its new end.
  const ticks = settled.ticks(narrow ? 4 : 5).filter(v => y(v) > -1 && y(v) < innerHeight + 1);

  const months: string[] = [];
  for (let m = following(reached[0].edition.released_on.slice(0, 7)); monthStart(m) <= end; m = following(m)) months.push(m);
  const every = Math.ceil(months.length / (narrow ? 3 : 8));
  const target = monthStart(month) >= points[0].at ? x(monthStart(month)) : null;
  // The figure keeps clear of the line that comes from the step before: above it, or below one that falls.
  const labelLeft = x(current.at) > innerWidth / 2;
  const falling = (reached[reached.length - 1].move ?? 0) < 0;
  // An event before the first step's release, or after the axis's end, has no place on it: the list still gives it.
  const placed = events.filter(({ event }) => time(event.day) >= points[0].at && time(event.day) <= end)
    .sort((a, b) => a.event.day.localeCompare(b.event.day));
  const row = rowsOf(placed.map(({ event }) => x(time(event.day))), rows);
  const marked = placed.map((each, i) => ({ ...each, left: x(time(each.event.day)), up: row[i] * ROW - top + ROW / 2 + 4 }));
  // One marker is in the tab order; arrow keys move between them, as between the points of the site's other charts.
  const stop = marked.find(({ event }) => event.id === picked)?.event.id ?? marked[0]?.event.id;

  function keys(press: KeyboardEvent, i: number) {
    if (press.key === "Enter" || press.key === " ") {
      press.preventDefault();
      return onPick(marked[i].event.id);
    }
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: marked.length - 1 }[press.key];
    if (to === undefined) return;
    press.preventDefault();
    if (!marked[to]) return;
    onPick(marked[to].event.id);
    (markers.current?.children[to] as SVGGElement | undefined)?.focus();
  }

  // A press anywhere in the events' rows takes the nearest one, so a small marker needs no exact aim.
  function nearest(press: MouseEvent<SVGElement>) {
    const at = localPoint(press);
    if (!at || !marked.length) return;
    const far = ({ left, up }: { left: number; up: number }) => Math.hypot(left - (at.x - MARGIN.left), up - (at.y - top));
    onPick(marked.reduce((best, each) => far(each) < far(best) ? each : best).event.id);
  }

  return (
    <>
      <div className={narrow ? "chart replay-chart narrow" : "chart replay-chart"} ref={box}>
        <svg width={width} height={height} role="group" aria-label={`${label}, as each edition so far forecast ${monthName(month)}`}>
          <Group left={MARGIN.left} top={top}>
            {ticks.map(v => (
              <g key={v} className="grid">
                <line x1={0} x2={innerWidth} y1={y(v)} y2={y(v)} />
                <text x={-8} y={y(v) + 4} textAnchor="end">{axis(v)}</text>
              </g>
            ))}
            {months.filter((_, i) => i % every === 0).map(m => {
              const left = x(monthStart(m));
              // A label at either edge is set inwards, where it is not cut off.
              return (
                <text key={m} className="axis-label" x={left} y={innerHeight + 24}
                  textAnchor={left > innerWidth - 24 ? "end" : "middle"}>{monthName(m, "short")}</text>
              );
            })}
            {target !== null && (
              <>
                <line className="edition-marker" x1={target} x2={target} y1={0} y2={innerHeight} />
                <text className="edition-label" x={target - 6} y={innerHeight - 8} textAnchor="end">{monthName(month)}</text>
              </>
            )}
            {outcome !== null && (
              <line className="outcome" x1={0} x2={innerWidth} y1={y(outcome)} y2={y(outcome)} role="img"
                aria-label={`What happened: ${format(outcome)}`} />
            )}
            {marked.map(({ event, left, up }) => (
              <line key={event.id} className={`event-rule${event.id === picked ? " picked" : ""}`} x1={left} x2={left} y1={up} y2={innerHeight} />
            ))}
            {marked.length > 0 && (
              <rect className="event-rows" x={-MARGIN.left} y={-top} width={width} height={rows * ROW + 8} onClick={nearest} />
            )}
            <g ref={markers}>
              {marked.map(({ event, knownThen, left, up }, i) => (
                <g key={event.id} role="button" aria-pressed={event.id === picked}
                  tabIndex={event.id === stop ? 0 : -1} onKeyDown={press => keys(press, i)} onClick={() => onPick(event.id)}
                  className="event-marker" aria-label={`${LEVEL_NAMES[event.importance]} event, ${dayName(event.day)}: ${event.label}${knownThen ? "" : ", not known at this step"}`}>
                  <circle className="event-ring" cx={left} cy={up} r={11} />
                  <EventMark importance={event.importance} x={left} y={up} later={!knownThen} />
                </g>
              ))}
            </g>
            <LinePath className="forecast" data={line} x={p => x(p.at)} y={p => y(p.value)} />
            {tip && <circle className="replay-tip" cx={x(tip.at)} cy={y(tip.value)} r={4} />}
            {points.map(p => (
              <circle key={p.id} className={`point forecast${p === current ? " current" : ""}`} cx={x(p.at)} cy={y(p.value)} r={p === current ? 6 : 3} role="img"
                aria-label={`${p.name}: ${format(p.value)}, forecast`} />
            ))}
            <text key={current.id} className="edition-label current" aria-hidden="true" x={x(current.at) + (labelLeft ? -10 : 10)} y={y(current.value) + (labelLeft && falling ? 22 : -10)}
              textAnchor={labelLeft ? "end" : "start"}>{format(current.value)}</text>
          </Group>
        </svg>
      </div>
      {children}
      <ChartKey
        marks={["forecast", ...(target !== null ? ["edition-marker" as const] : []), ...(outcome !== null ? ["outcome" as const] : [])]}
        names={{ forecast: "Forecast, on the day each edition came out", "edition-marker": `Start of ${monthName(month)}` }}
      />
      {marked.length > 0 && <EventKey levels={LEVELS.filter(level => marked.some(({ event }) => event.importance === level))} />}
    </>
  );
}

/** The levels drawn, by marker: size and shape say it as well as colour. */
function EventKey({ levels }: { levels: Importance[] }) {
  return (
    <ul className="event-key" aria-label="Event markers">
      {levels.map(level => (
        <li key={level}>
          <svg width={20} height={20} aria-hidden="true"><EventMark importance={level} x={10} y={10} /></svg>{LEVEL_NAMES[level]} event
        </li>
      ))}
      <li>Choose a marker to read about it.</li>
    </ul>
  );
}
