// The Compare forecasters chart: one line per forecaster through what it expected the year's average to be, a point at
// each day it published. A dotted line at 1 January and a light shade over the year part forecasts made before it from
// those made while part of it was known. Each line is named at its end, with its marker, and the lines differ in dash and
// marker shape as well as colour. The points are one keyboard stop: arrow keys move between them, Enter picks one.
import { useEffect, useId, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { localPoint } from "@visx/event";
import { Group } from "@visx/group";
import { scaleLinear, scaleUtc } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { useWidth } from "../chart/ForecastChart";
import { dayName } from "../chart/model";
import { finite } from "../known";
import { pointLabel, pointId, type Line, type LinePoint } from "./compare";
import type { Look } from "./forecasters";

interface Props {
  lines: Line[];
  year: string;
  /** Names the price and its unit, for screen readers. */
  unit: string;
  format: (value: number) => string;
  axis: (value: number) => string;
  selected: string | null;
  onSelect: (id: string) => void;
}

const MARGIN = { top: 28, bottom: 34, left: 48 };
// 13 px semibold, as the edition label: about this wide a character.
const CHAR = 7.6;
// A line that ends this near the plot's right edge is named in the margin beside it, clear of the other lines' ends.
const EDGE = 150;

const time = (day: string) => Date.parse(`${day}T12:00:00Z`);

/** The marker of a look, centred on 0,0: a circle, square, triangle, diamond or cross, so shape alone tells them apart. */
export function Marker({ look, size }: { look: Look; size: number }) {
  const s = size;
  switch (look) {
    case "eia": return <circle r={s} />;
    case "world-bank": return <rect x={-s} y={-s} width={2 * s} height={2 * s} />;
    case "ecb": return <path d={`M0,${-s * 1.25}L${s * 1.15},${s * 0.85}H${-s * 1.15}Z`} />;
    case "australia": return <path d={`M0,${-s * 1.3}L${s * 1.3},0L0,${s * 1.3}L${-s * 1.3},0Z`} />;
    case "imf": return <path d={`M${-s},${-s}L${s},${s}M${s},${-s}L${-s},${s}`} />;
  }
}

/** A short sample of a line with its marker, for the list of lines and the table. */
export function LineSample({ look }: { look: Look }) {
  return (
    <svg className={`line-sample look-${look}`} width="34" height="14" aria-hidden="true">
      <line className="trace" x1="1" x2="33" y1="7" y2="7" />
      <g className="marker" transform="translate(17,7)"><Marker look={look} size={4} /></g>
    </svg>
  );
}

export function CompareChart({ lines, year, unit, format, axis, selected, onSelect }: Props) {
  const chartId = useId();
  const moved = useRef(false);
  useEffect(() => {
    if (moved.current && selected) document.getElementById(`${chartId}-${selected}`)?.focus();
    moved.current = false;
  }, [chartId, selected]);
  const [box, width] = useWidth();
  const [hovered, setHovered] = useState<string | null>(null);
  const narrow = width < 520;
  const height = narrow ? 320 : 380;

  const looks = lines.map((line) => line.look);
  const all = lines.flatMap((line, i) => line.points.map((point) => ({ point, line: i, id: pointId(line, point) })));
  // The year's first day and some of the year are always in view, so the line and the shade are there to read.
  const start = `${year}-01-01`;
  const end = `${year}-12-31`;
  const days = all.map((p) => time(p.point.day));
  const first = Math.min(time(start) - 30 * 864e5, ...days);
  const last = Math.max(time(start) + 60 * 864e5, ...days);
  const right = Math.ceil(Math.max(0, ...lines.map((l) => l.forecaster.name.length)) * CHAR + 24);
  const innerWidth = Math.max(120, width - MARGIN.left - right);
  const innerHeight = height - MARGIN.top - MARGIN.bottom;
  const x = scaleUtc({ domain: [new Date(first - 10 * 864e5), new Date(last + 10 * 864e5)], range: [0, innerWidth] });
  const values = all.map((p) => finite(p.point.value));
  const y = scaleLinear({ domain: [Math.min(...values) * 0.9, Math.max(...values) * 1.05], range: [innerHeight, 0], nice: true });
  const xOf = (day: string) => x(new Date(time(day)));
  const at = { x: (p: LinePoint) => xOf(p.day), y: (p: LinePoint) => y(p.value) };

  // Names at the lines' ends, moved apart where two would touch.
  const labels = placeLabels(lines.map((line, i) => {
    const end = line.points[line.points.length - 1];
    const from = xOf(end.day);
    return { line: i, from, x: from > innerWidth - Math.min(EDGE, innerWidth * 0.2) ? innerWidth + 14 : from + 9, y: y(end.value),
      width: line.forecaster.name.length * CHAR };
  }), innerHeight);

  const startX = xOf(start);
  const endX = Math.min(innerWidth, xOf(end));
  const yTicks = y.ticks(narrow ? 4 : 5);
  const xTicks = monthTicks(first, last, x, narrow);

  // Roving focus over the points, line by line, each line in time.
  const stop = all.some((p) => p.id === selected) ? selected : all[0]?.id;
  function keys(event: KeyboardEvent, id: string) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(id);
      return;
    }
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1, Home: -all.length, End: all.length }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const index = Math.min(all.length - 1, Math.max(0, all.findIndex((p) => p.id === id) + step));
    if (all[index].id === id) return;
    moved.current = true;
    onSelect(all[index].id);
  }

  // A tap or hover anywhere on the plot picks the nearest point, so the small markers need no 44 px targets.
  function nearest(event: MouseEvent<SVGElement>) {
    const pointer = localPoint(event);
    if (!pointer) return null;
    const px = pointer.x - MARGIN.left;
    const py = pointer.y - MARGIN.top;
    const near = all.map((p) => ({ id: p.id, distance: Math.hypot(xOf(p.point.day) - px, y(p.point.value) - py) }))
      .sort((a, b) => a.distance - b.distance)[0];
    return near && near.distance < 60 ? near.id : null;
  }

  const shownTip = hovered ?? selected;
  const tip = all.find((p) => p.id === shownTip);
  const radius = narrow ? 3 : 3.5;

  return (
    <div className={narrow ? "chart compare-chart narrow" : "chart compare-chart"} ref={box}>
      <svg
        width={width}
        height={height}
        role="group"
        aria-label={`Forecasts of the ${year} average, ${unit}`}
        onPointerMove={(e) => setHovered(nearest(e))}
        onPointerLeave={() => setHovered(null)}
      >
        <Group left={MARGIN.left} top={MARGIN.top}>
          {startX < innerWidth && (
            <rect className="target-year" x={Math.max(0, startX)} width={Math.max(0, endX - Math.max(0, startX))} y={0} height={innerHeight} />
          )}
          {yTicks.map((v) => (
            <g key={v} className="grid">
              <line x1={0} x2={innerWidth} y1={y(v)} y2={y(v)} />
              <text x={-8} y={y(v) + 4} textAnchor="end">{axis(v)}</text>
            </g>
          ))}
          {xTicks.map((tick) => (
            <text key={tick.label} className="axis-label" x={tick.x} y={innerHeight + 24} textAnchor="middle">{tick.label}</text>
          ))}
          <line className="year-start" x1={startX} x2={startX} y1={-MARGIN.top + 4} y2={innerHeight} />
          <text className="year-label" x={startX - 6} y={-10} textAnchor="end">{narrow ? "Before" : `Made before ${year}`}</text>
          <text className="year-label" x={startX + 6} y={-10} textAnchor="start">{narrow ? `During ${year}` : `Made during ${year}`}</text>
          {lines.map((line, i) => (
            <g key={line.forecaster.series_id} className={`look-${looks[i]}`}>
              <LinePath className="trace" data={line.points} {...at} />
            </g>
          ))}
          <rect
            className="hit"
            width={innerWidth}
            height={innerHeight}
            onClick={(e) => { const id = nearest(e); if (id) onSelect(id); }}
          />
          {lines.map((line, i) => (
            <g key={line.forecaster.series_id} className={`look-${looks[i]}`}>
              {line.points.map((point) => {
                const id = pointId(line, point);
                return (
                  <g
                    key={id}
                    id={`${chartId}-${id}`}
                    className={`marker mark${point.corrected ? " corrected" : ""}${id === selected ? " selected" : ""}`}
                    transform={`translate(${xOf(point.day)},${y(point.value)})`}
                    role="button"
                    tabIndex={id === stop ? 0 : -1}
                    aria-label={pointLabel(line, point, format)}
                    onKeyDown={(e) => keys(e, id)}
                    onClick={() => onSelect(id)}
                  >
                    <Marker look={looks[i]} size={id === selected ? radius * 1.8 : radius} />
                  </g>
                );
              })}
            </g>
          ))}
          <g aria-hidden="true">
            {labels.map((label) => {
              const line = lines[label.line];
              // A leader joins a name to its line's end wherever the name had to move away from it.
              const led = Math.abs(label.top - label.y) > 3 || label.x - label.from > 12;
              return (
                <g key={line.forecaster.series_id} className={`end-label look-${looks[label.line]}`}>
                  {led && <line className="leader" x1={label.from + 6} y1={label.y} x2={label.x - 3} y2={label.top} />}
                  <text x={label.x} y={label.top + 4.5}>{line.forecaster.name}</text>
                </g>
              );
            })}
          </g>
          {tip && <Tip x={xOf(tip.point.day)} y={y(tip.point.value)} width={innerWidth}
            text={`${lines[tip.line].forecaster.name}, ${dayName(tip.point.day)}: ${format(tip.point.value)}`} />}
        </Group>
      </svg>
    </div>
  );
}

function Tip({ x, y, width, text }: { x: number; y: number; width: number; text: string }) {
  const w = text.length * 7.2 + 16;
  const left = Math.max(0, Math.min(x - w / 2, width - w));
  const top = y - 44 < -20 ? y + 14 : y - 44;
  return (
    <g className="tooltip" aria-hidden="true" transform={`translate(${left},${top})`}>
      <rect width={w} height={28} rx={2} />
      <text x={8} y={19}>{text}</text>
    </g>
  );
}

/** Each label at its line's end, moved down (or up, near the foot) until no two whose spans across overlap touch. */
function placeLabels(ends: { line: number; from: number; x: number; y: number; width: number }[], height: number) {
  const GAP = 17;
  const placed: { line: number; from: number; x: number; y: number; width: number; top: number }[] = [];
  const clash = (a: { x: number; width: number; top: number }, top: number, x: number, width: number) =>
    a.x < x + width && x < a.x + a.width && Math.abs(a.top - top) < GAP;
  for (const end of [...ends].sort((a, b) => a.y - b.y)) {
    let top = Math.min(height - 6, Math.max(6, end.y));
    while (placed.some((p) => clash(p, top, end.x, end.width)) && top < height + GAP * ends.length) top += 1;
    if (top > height - 6) {
      top = Math.min(height - 6, Math.max(6, end.y));
      while (placed.some((p) => clash(p, top, end.x, end.width)) && top > -GAP * ends.length) top -= 1;
    }
    placed.push({ ...end, top });
  }
  return placed;
}

/** Month names along the axis: every quarter where they fit side by side, else every half year, else every January. */
function monthTicks(first: number, last: number, x: (d: Date) => number, narrow: boolean) {
  const begin = new Date(first);
  for (const every of narrow ? [6, 12, 24] : [3, 6, 12, 24]) {
    const ticks: { x: number; label: string }[] = [];
    for (let d = new Date(Date.UTC(begin.getUTCFullYear(), 0, 1)); d.getTime() <= last; d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + every, 1))) {
      const month = d.toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" });
      // "Jul ’25" on a phone, so that a name stands every half year.
      const label = narrow ? `${month} ’${String(d.getUTCFullYear()).slice(2)}` : `${month} ${d.getUTCFullYear()}`;
      if (d.getTime() >= first) ticks.push({ x: x(d), label });
    }
    if (ticks.every((t, i) => i === 0 || t.x - ticks[i - 1].x >= (narrow ? 50 : 64))) return ticks;
  }
  return [];
}
