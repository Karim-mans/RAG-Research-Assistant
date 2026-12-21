// One month's forecast as each edition gave it, over the days the editions came out, in the site's chart style
// (docs/design-system.md). It is given only the steps reached and the events the view shows, so neither its axes nor its
// labels nor its markers can tell of a later one.
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { ChartKey } from "../chart/ChartKey";
import { useWidth } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import type { Importance, ShownEvent } from "../datedEvents";
import type { ReplayStep } from "./replay";

const MARGIN = { top: 24, right: 16, bottom: 34, left: 44 };
const HEIGHT = 340;
const DAY = 24 * 60 * 60 * 1000;

const time = (day: string) => Date.parse(`${day}T00:00:00Z`);
const monthStart = (month: string) => time(`${month}-01`);
function following(month: string) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number, 1)).toISOString().slice(0, 7);
}

export const LEVEL_NAMES: Record<Importance, string> = { major: "Major", significant: "Significant", context: "Context" };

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

export function ReplayChart({ reached, events, month, outcome, label, format, axis }: {
  reached: ReplayStep[];
  /** The events the view shows at this step. */
  events: ShownEvent[];
  month: string;
  /** What happened, once the visitor has asked for it. */
  outcome: number | null;
  /** Names the series and its unit, for screen readers. */
  label: string;
  format: (value: number) => string;
  axis: (value: number) => string;
}) {
  const [box, width] = useWidth();
  const narrow = width < 520;
  const innerWidth = width - MARGIN.left - MARGIN.right;
  const innerHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
  const points = reached.map(({ edition, value }) => ({
    id: edition.edition, at: time(edition.released_on), value: value.value, name: `${monthName(edition.edition)} edition` }));
  const current = points[points.length - 1];
  // The target month's end is known from the first step. Only a step reached can carry the axis further.
  const end = Math.max(monthStart(following(month)) - DAY, current.at);
  const x = scaleLinear({ domain: [points[0].at, end], range: [0, innerWidth] });
  const values = [...points.map(p => p.value), ...(outcome === null ? [] : [outcome])];
  const y = scaleLinear({ domain: [Math.min(0, ...values), Math.max(...values)], range: [innerHeight, 0], nice: true });

  const months: string[] = [];
  for (let m = following(reached[0].edition.released_on.slice(0, 7)); monthStart(m) <= end; m = following(m)) months.push(m);
  const every = Math.ceil(months.length / (narrow ? 3 : 8));
  const target = monthStart(month) >= points[0].at ? x(monthStart(month)) : null;
  const labelLeft = x(current.at) > innerWidth / 2;
  // An event before the first step's release, or after the axis's end, has no place on it: the list still gives it.
  const marked = events.filter(({ event }) => time(event.day) >= points[0].at && time(event.day) <= end);

  return (
    <>
      <div className={narrow ? "chart narrow" : "chart"} ref={box}>
        <svg width={width} height={HEIGHT} role="group" aria-label={`${label}, as each edition so far forecast ${monthName(month)}`}>
          <Group left={MARGIN.left} top={MARGIN.top}>
            {y.ticks(narrow ? 4 : 5).map(v => (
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
            {marked.map(({ event, knownThen }) => (
              <g key={event.id} role="img" aria-label={`${LEVEL_NAMES[event.importance]} event, ${dayName(event.day)}: ${event.label}${knownThen ? "" : ", not known at this step"}`}>
                <line className="event-rule" x1={x(time(event.day))} x2={x(time(event.day))} y1={8} y2={innerHeight} />
                <EventMark importance={event.importance} x={x(time(event.day))} y={0} later={!knownThen} />
              </g>
            ))}
            <LinePath className="forecast" data={points} x={p => x(p.at)} y={p => y(p.value)} />
            {points.map(p => (
              <circle key={p.id} className="point forecast" cx={x(p.at)} cy={y(p.value)} r={p === current ? 6 : 3} role="img"
                aria-label={`${p.name}: ${format(p.value)}, forecast`} />
            ))}
            <text className="edition-label" aria-hidden="true" x={x(current.at) + (labelLeft ? -10 : 10)} y={y(current.value) - 10}
              textAnchor={labelLeft ? "end" : "start"}>{format(current.value)}</text>
          </Group>
        </svg>
      </div>
      <ChartKey
        marks={["forecast", ...(target !== null ? ["edition-marker" as const] : []), ...(outcome !== null ? ["outcome" as const] : [])]}
        names={{ forecast: "Forecast, on the day each edition came out", "edition-marker": `Start of ${monthName(month)}` }}
      />
    </>
  );
}
