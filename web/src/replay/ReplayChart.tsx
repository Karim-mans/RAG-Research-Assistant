// One month's forecast as each edition gave it, over the days the editions came out, in the site's chart style
// (docs/design-system.md). It is given only the steps reached and the events the view shows, so neither its axes nor its
// labels nor its markers can tell of a later one. The one exception is the step the line is on its way to, which shapes the
// line and the axes alone: its ring, figure and words come when the line arrives.
import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { localPoint } from "@visx/event";
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { ChartKey } from "../chart/ChartKey";
import { overlaps, TIP_CHAR, TIP_LINE, useWidth, type Box } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { isMajor, type ApprovedEvent, type ShownEvent } from "../datedEvents";
import { EventCard } from "./EventCard";
import { STEP_MS, useGlide } from "./glide";
import type { ReplayStep } from "./replay";

const MARGIN = { top: 24, right: 16, bottom: 34, left: 44 };
// Events have rows of their own above the plot, so that ones close in time do not cover each other or the line. The
// rows are always there: one that came with an event would move the chart as the replay plays.
const ROW = 20;
const PLOT = { wide: 282, narrow: 190 };
const CARD_TOP = 14 - MARGIN.top;  // an event's card starts here, just under the markers' rows
const DAY = 24 * 60 * 60 * 1000;

const time = (day: string) => Date.parse(`${day}T00:00:00Z`);
const monthStart = (month: string) => time(`${month}-01`);
function following(month: string) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number, 1)).toISOString().slice(0, 7);
}

/** An event's marker: a major one shows by size and shape as well as colour, so colour is never the only sign. One not
 * known at the step is drawn hollow. */
export function EventMark({ major, x, y, later = false }: { major: boolean; x: number; y: number; later?: boolean }) {
  const className = `event-mark${major ? " major" : ""}${later ? " later" : ""}`;
  if (major) {
    return <polygon className={className} points={`${x},${y - 8} ${x + 8},${y} ${x},${y + 8} ${x - 8},${y}`} />;
  }
  return <circle className={className} cx={x} cy={y} r={5} />;
}

/** Where each event's marker stands: on its day, in the first row with room beside the one before it. With no such row it
 * moves aside in the one with most, so that no marker ever covers another. */
export function placesOf(days: number[], rows: number, limit: number) {
  const ends = Array<number>(rows).fill(-Infinity);
  const places = days.map(day => {
    const free = ends.findIndex(end => day - end >= ROW);
    const row = free >= 0 ? free : ends.indexOf(Math.min(...ends));
    return { row, left: ends[row] = Math.max(day, ends[row] + ROW) };
  });
  // Those pushed past the chart's edge push back.
  const starts = Array<number>(rows).fill(limit + ROW);
  for (const place of [...places].reverse()) place.left = starts[place.row] = Math.min(place.left, starts[place.row] - ROW);
  return places;
}

/** What a small pop-up on the chart tells of: a step's point or an event's marker. */
type Subject = { kind: "point" | "event"; id: string };

export function ReplayChart({ reached, toward, events, picked, onPick, month, outcome, playing, label, format, axis, children }: {
  reached: ReplayStep[];
  /** The step the line is on its way to, if it is. */
  toward: ReplayStep | null;
  /** The events the view shows at this step. */
  events: ShownEvent[];
  /** The ID of the event whose marker was pressed: its card stays open. */
  picked: string | null;
  onPick: (id: string | null) => void;
  month: string;
  /** What happened, once the visitor has asked for it. */
  outcome: number | null;
  /** The replay plays: the line keeps one pace from step to step. */
  playing: boolean;
  /** Names the series and its unit, for screen readers. */
  label: string;
  format: (value: number) => string;
  axis: (value: number) => string;
  /** What stands between the chart and its key. */
  children?: ReactNode;
}) {
  const markers = useRef<SVGGElement>(null);
  const dots = useRef<SVGGElement>(null);
  const [box, width] = useWidth();
  const narrow = width < 520;
  const innerWidth = width - MARGIN.left - MARGIN.right;
  const innerHeight = narrow ? PLOT.narrow : PLOT.wide;
  const rows = narrow ? 4 : 3;
  const top = rows * ROW + MARGIN.top;
  const height = top + innerHeight + MARGIN.bottom;
  const spots = (toward ? [...reached, toward] : reached).map(({ edition, value }) => ({
    id: edition.edition, at: time(edition.released_on), value: value.value, name: `${monthName(edition.edition)} edition` }));
  const points = spots.slice(0, reached.length);
  const current = points[points.length - 1];
  // The target month's end is known from the first step. Only a step reached, or the line's way to one, can carry the axis further.
  const end = Math.max(monthStart(following(month)) - DAY, spots[spots.length - 1].at);
  const values = [...spots.map(p => p.value), ...(outcome === null ? [] : [outcome])];
  const settled = scaleLinear({ domain: [Math.min(0, ...values), Math.max(...values)], range: [innerHeight, 0], nice: true });
  const { line, tip, axes: [start, until, low, high] } = useGlide(spots, [points[0].at, end, ...settled.domain()], playing);
  const x = scaleLinear({ domain: [start, until], range: [0, innerWidth] });
  const y = scaleLinear({ domain: [low, high], range: [innerHeight, 0] });
  // On its way to a wider range, the axis has no room yet for its new end.
  const ticks = settled.ticks(narrow ? 4 : 5).filter(v => y(v) > -1 && y(v) < innerHeight + 1);

  const months: string[] = [];
  for (let m = following(reached[0].edition.released_on.slice(0, 7)); monthStart(m) <= end; m = following(m)) months.push(m);
  const every = Math.ceil(months.length / (narrow ? 3 : 8));
  const target = monthStart(month) >= points[0].at ? x(monthStart(month)) : null;
  // An event before the first step's release, or after the axis's end, has no place on it: the list still gives it.
  const placed = events.filter(({ event }) => time(event.day) >= points[0].at && time(event.day) <= end)
    .sort((a, b) => a.event.day.localeCompare(b.event.day));
  const days = placed.map(({ event }) => x(time(event.day)));
  const places = placesOf(days, rows, innerWidth + MARGIN.right - 12);
  // `left` is the event's day, where its dotted line stands; `at` is its marker, beside it where others are too close.
  const marked = placed.map((each, i) => ({ ...each, left: days[i], at: places[i].left, up: places[i].row * ROW - top + ROW / 2 + 4 }));

  function keys(press: KeyboardEvent, i: number) {
    if (press.key === "Escape") return hold(null);
    if (press.key === "Enter" || press.key === " ") {
      press.preventDefault();
      setByKeys(true);
      return choose(marked[i].event.id);
    }
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: marked.length - 1 }[press.key];
    if (to === undefined) return;
    press.preventDefault();
    if (!marked[to]) return;
    (markers.current?.children[to] as SVGGElement | undefined)?.focus();
  }

  // The pop-up tells of what the mouse is over, else of what was pressed or has the keyboard. The next step clears a
  // pressed one, so that none is left in the line's way.
  const [over, setOver] = useState<Subject | null>(null);
  const [held, hold] = useState<Subject | null>(null);
  useEffect(() => hold(null), [reached.length]);
  const subject = over ?? held;
  // An event's card stays open once pressed, while the pop-ups of other markers and of the points still come and go.
  const chosen = marked.find(({ event }) => event.id === picked);
  const event = (subject?.kind === "event" && marked.find(each => each.event.id === subject.id)) || chosen;
  const [byKeys, setByKeys] = useState(false);
  // One marker is in the tab order; arrow keys move between them, as between the points of the site's other charts.
  const stop = (held?.kind === "event" && marked.find(each => each.event.id === held.id) || chosen || marked[0])?.event.id;
  function close() {
    const marker = marked.findIndex(({ event }) => event.id === picked);
    onPick(null);
    hold(null);
    // Back to the marker, so that the keyboard does not lose its place with the card.
    if (byKeys) (markers.current?.children[marker] as SVGGElement | undefined)?.focus();
  }
  // As the replay plays, a major event's name shows for a moment when its marker comes, without being asked for.
  const known = useRef(new Set(marked.map(({ event }) => event.id)));
  const [named, setNamed] = useState<{ id: string; more: number } | null>(null);
  useEffect(() => {
    const fresh = marked.filter(({ event }) => !known.current.has(event.id));
    known.current = new Set(marked.map(({ event }) => event.id));
    const major = fresh.filter(({ event }) => isMajor(event));
    if (!playing || !major.length) return setNamed(null);
    setNamed({ id: major[0].event.id, more: major.length - 1 });
    const gone = setTimeout(() => setNamed(null), STEP_MS - 200);
    return () => clearTimeout(gone);
  }, [reached.length]);
  const naming = !event && marked.find(({ event }) => event.id === named?.id);
  const point = subject?.kind === "point" ? points.find(p => p.id === subject.id) : undefined;
  // The figure stands where the line, and the way it is on, runs through it least: left of its point if it can. It is
  // placed by the axes at rest, so that it does not hop about while they slide.
  const figure = format(current.value);
  const figureWidth = figure.length * TIP_CHAR + 6;
  const rest = scaleLinear({ domain: [points[0].at, end], range: [0, innerWidth] });
  const along = spots.slice(1).flatMap((to, i) => [0, 0.2, 0.4, 0.6, 0.8, 1].map(part => ({
    left: rest(spots[i].at + (to.at - spots[i].at) * part), up: settled(spots[i].value + (to.value - spots[i].value) * part) })));
  const figureBox = (left: boolean, down: number, at: number, up: number): Box => {
    const start = left ? at - 10 - figureWidth : at + 10;
    return { left: start, right: start + figureWidth, top: up + down - 13, bottom: up + down + 3 };
  };
  // How much of the line a pop-up would lie over.
  const hides = (box: Box) => along.filter(on => on.left > box.left - 4 && on.left < box.right + 4 && on.up > box.top - 4 && on.up < box.bottom + 4).length;
  const clearest = (boxes: Box[]) => boxes.reduce((best, box) => hides(box) < hides(best) ? box : best);
  const spot = [[true, -10], [true, 22], [false, -10], [false, 22]].map(([left, down]) => {
    const box = figureBox(left as boolean, down as number, rest(current.at), settled(current.value));
    const crossed = along.filter(on => on.left > box.left && on.left < box.right && on.up > box.top - 2 && on.up < box.bottom + 2).length;
    return { left: left as boolean, down: down as number, crossed: box.left < 0 || box.right > innerWidth + MARGIN.right ? Infinity : crossed };
  }).reduce((best, each) => each.crossed < best.crossed ? each : best);
  const tipLines = point && pointLines(points.indexOf(point));
  const tipBox = point && tipLines && beside(x(point.at), y(point.value), tipLines);
  const covered = tipBox && overlaps(tipBox, figureBox(spot.left, spot.down, x(current.at), y(current.value)));

  // A step's price and its change, its edition and release day, and the events since the edition before: only when they
  // happened, as the heading says, not that they moved the price.
  function pointLines(i: number) {
    const { value, move, edition } = { ...reached[i], value: reached[i].value.value };
    const shift = move === null ? "" : move === 0 ? ", unchanged" : `, ${move > 0 ? "up" : "down"} ${amount(move, format)}`;
    const before = reached[i - 1]?.edition;
    const since = before ? marked.filter(({ event, knownThen }) => knownThen && event.day > before.released_on && event.day <= edition.released_on) : [];
    const named = since.slice(0, 2).map(({ event }) => event.label);
    return [
      `${format(value)}${shift}`, points[i].name, `Released ${dayName(edition.released_on)}`,
      ...(named.length ? [`Since the ${monthName(before!.edition)} edition:`, ...named] : []),
      ...(since.length > 2 ? [`and ${since.length - 2} more`] : []),
    ];
  }
  // A point's pop-up always touches its point: above it, below, right or left, wherever it fits and hides least of the line.
  function beside(left: number, up: number, lines: string[]): Box {
    const wide = Math.max(...lines.map(line => line.length)) * TIP_CHAR + 16;
    const high = 10 + lines.length * TIP_LINE;
    const from = Math.max(0, Math.min(left - wide / 2, innerWidth - wide));
    const boxes = [[from, up - high - 12], [from, up + 12], [left + 14, up - high / 2], [left - 14 - wide, up - high / 2]]
      .map(([start, startUp]) => ({ left: start, right: start + wide, top: startUp, bottom: startUp + high }))
      .filter(box => box.left >= 0 && box.right <= innerWidth + MARGIN.right && box.top >= -top && box.bottom <= innerHeight + MARGIN.bottom);
    // Over the months' names only where there is no other room.
    const clear = boxes.filter(box => box.bottom <= innerHeight);
    return clearest(clear.length ? clear : boxes);
  }
  // An event's card hangs under the markers, on the side of its dotted line where it hides less of the forecast.
  const cardWidth = Math.min(300, innerWidth);
  const cardLeft = event && clearest([event.left + 12, event.left - 12 - cardWidth].map((start) => {
    const from = Math.max(0, Math.min(start, innerWidth - cardWidth));
    return { left: from, right: from + cardWidth, top: CARD_TOP, bottom: CARD_TOP + 240 };
  })).left;

  // What the mouse is over: in the events' rows the marker beside it; in the plot a point close by, else an event's
  // dotted line, else the point nearest in time, as on the site's other charts. A press in the rows takes the nearest
  // marker however far, so a small one needs no exact aim.
  function subjectAt(pointer: MouseEvent<SVGElement>, pressed = false): Subject | null {
    const place = localPoint(pointer);
    if (!place) return null;
    const [left, up] = [place.x - MARGIN.left, place.y - top];
    const closest = <T,>(all: T[], far: (each: T) => number) =>
      all.map(each => ({ each, far: far(each) })).sort((a, b) => a.far - b.far)[0];
    const marker = closest(marked, each => Math.hypot(each.at - left, each.up - up));
    if (up < 8 - MARGIN.top) return marker && (pressed || marker.far < 24) ? { kind: "event", id: marker.each.event.id } : null;
    const near = closest(points, p => Math.hypot(x(p.at) - left, y(p.value) - up));
    const rule = closest(marked, each => Math.abs(each.left - left));
    // With a card open, the way to its links must not open another.
    if (near.far > 14 && rule && rule.far < 6 && up < innerHeight && (pressed || !chosen)) return { kind: "event", id: rule.each.event.id };
    return { kind: "point", id: closest(points, p => Math.abs(x(p.at) - left)).each.id };
  }
  function press(pointer: MouseEvent<SVGElement>) {
    const subject = subjectAt(pointer, true);
    hold(subject);
    setByKeys(false);
    onPick(subject?.kind === "event" ? subject.id : null);
  }
  function choose(id: string) {
    hold({ kind: "event", id });
    onPick(id);
  }

  // The points are one stop in the tab order too, at the newest until the arrow keys move on from it.
  const pointStop = points.find(p => held?.kind === "point" && p.id === held.id) ?? current;
  function pointKeys(press: KeyboardEvent<SVGCircleElement>, i: number) {
    if (press.key === "Escape") return hold(null);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: points.length - 1 }[press.key];
    if (to === undefined) return;
    press.preventDefault();
    if (points[to]) (dots.current?.children[to] as SVGCircleElement | undefined)?.focus();
  }
  // The keyboard shows its own; the mouse's place is told by the pointer, not by the focus a press leaves.
  const byKeyboard = (element: Element, subject: Subject) => { if (element.matches(":focus-visible")) hold(subject); };

  return (
    <>
      <div className={narrow ? "chart replay-chart narrow" : "chart replay-chart"} ref={box}>
        <svg width={width} height={height} role="group" aria-label={`${label}, as each edition so far forecast ${monthName(month)}`}
          onPointerMove={e => setOver(subjectAt(e))} onPointerLeave={() => setOver(null)} onClick={press}>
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
            {marked.map(({ event, left, at, up }) => (
              <polyline key={event.id} className={`event-rule${event.id === picked ? " picked" : subject?.id === event.id ? " told" : ""}`}
                points={`${at},${up} ${left},${CARD_TOP} ${left},${innerHeight}`} />
            ))}
            {marked.length > 0 && (
              <rect className="event-rows" x={-MARGIN.left} y={-top} width={width} height={rows * ROW + 8} />
            )}
            <g ref={markers}>
              {marked.map(({ event, knownThen, at, up }, i) => (
                <g key={event.id} role="button" aria-pressed={event.id === picked}
                  tabIndex={event.id === stop ? 0 : -1} onKeyDown={press => keys(press, i)}
                  onClick={(press) => { press.stopPropagation(); setByKeys(false); choose(event.id); }}
                  onFocus={focus => byKeyboard(focus.currentTarget, { kind: "event", id: event.id })} onBlur={() => hold(null)}
                  className={`event-marker${subject?.kind === "event" && subject.id === event.id ? " told" : ""}`} aria-label={`${isMajor(event) ? "Major event" : "Event"}, ${dayName(event.day)}: ${event.label}${knownThen ? "" : ", not known at this step"}`}>
                  <circle className="event-ring" cx={at} cy={up} r={11} />
                  <EventMark major={isMajor(event)} x={at} y={up} later={!knownThen} />
                </g>
              ))}
            </g>
            <LinePath className="forecast" data={line} x={p => x(p.at)} y={p => y(p.value)} />
            {tip && <circle className="replay-tip" cx={x(tip.at)} cy={y(tip.value)} r={4} />}
            <g ref={dots}>
              {points.map((p, i) => (
                <circle key={p.id} className={`point forecast${p === current ? " current" : ""}`} cx={x(p.at)} cy={y(p.value)}
                  r={p === current ? 6 : p === point ? 5 : 3} role="img" aria-label={`${p.name}: ${format(p.value)}, forecast`}
                  tabIndex={p === pointStop ? 0 : -1} onKeyDown={press => pointKeys(press, i)}
                  onFocus={focus => byKeyboard(focus.currentTarget, { kind: "point", id: p.id })} onBlur={() => hold(null)} />
              ))}
            </g>
            {!covered && (
              <text key={current.id} className="edition-label current" aria-hidden="true" x={x(current.at) + (spot.left ? -10 : 10)}
                y={y(current.value) + spot.down} textAnchor={spot.left ? "end" : "start"}>{figure}</text>
            )}
            {tipBox && (
              <g className="tooltip" aria-hidden="true" transform={`translate(${tipBox.left},${tipBox.top})`}>
                <rect width={tipBox.right - tipBox.left} height={tipBox.bottom - tipBox.top} rx={2} />
                {tipLines!.map((line, i) => <text key={i} className={i === 0 ? "tip-name" : undefined} x={8} y={19 + i * TIP_LINE}>{line}</text>)}
              </g>
            )}
          </Group>
        </svg>
        {naming && (
          <p className="event-naming" aria-hidden="true" style={{ top: top + CARD_TOP, ...(naming.left > innerWidth / 2
            ? { right: width - MARGIN.left - naming.left } : { left: MARGIN.left + naming.left }) }}>
            {naming.event.label}{named!.more > 0 && ` and ${named!.more} more`}
          </p>
        )}
        {event && (
          <EventCard event={event.event} knownThen={event.knownThen} held={event === chosen} focused={byKeys} onClose={close}
            left={MARGIN.left + cardLeft!} top={top + CARD_TOP} width={cardWidth} />
        )}
      </div>
      {children}
      <ChartKey
        marks={["forecast", ...(target !== null ? ["edition-marker" as const] : []), ...(outcome !== null ? ["outcome" as const] : [])]}
        names={{ forecast: "Forecast, on the day each edition came out", "edition-marker": `Start of ${monthName(month)}` }}
      />
      {marked.length > 0 && <EventKey events={marked.map(({ event }) => event)} />}
    </>
  );
}

/** The size of a change; one smaller than the last digit shown is still a change. */
export function amount(move: number, format: (value: number) => string) {
  const shown = format(Math.abs(move));
  return shown === format(0) ? "slightly" : shown;
}

/** The markers drawn: size and shape tell a major event as well as colour. */
function EventKey({ events }: { events: ApprovedEvent[] }) {
  return (
    <ul className="event-key" aria-label="Event markers">
      {[true, false].filter(major => events.some(event => isMajor(event) === major)).map(major => (
        <li key={String(major)}>
          <svg width={20} height={20} aria-hidden="true"><EventMark major={major} x={10} y={10} /></svg>{major ? "Major event" : "Event"}
        </li>
      ))}
      <li>Point at a marker to see what happened; press it to keep it open.</li>
    </ul>
  );
}
