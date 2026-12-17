// The site's forecast chart, drawn as docs/design-system.md sets out: history, forecast, earlier editions, outcome
// and latest observation each with their own mark, and a dotted marker at the edition's last historical month.
// The points of the edition in focus are one keyboard stop: arrow keys move between them, Enter picks one.
import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { localPoint } from "@visx/event";
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { LinePath } from "@visx/shape";
import { dollars, kind, lines, monthName, outcomes } from "./model";
import type { Edition, Observation } from "./types";

interface Props {
  editions: Edition[];
  /** Index of the edition in focus. */
  focus: number;
  showEarlier: boolean;
  showOutcome: boolean;
  /** Provisional values after the newest edition's history; none in the prototype's sample. */
  observations?: Observation[];
  unit: string;
  selected: string | null;
  onSelect: (month: string) => void;
}

const HEIGHT = 380;
const MARGIN = { top: 16, right: 16, bottom: 34, left: 44 };

// Fills its container's width; jsdom has no ResizeObserver, so tests draw at the fallback width.
function useWidth(fallback = 720) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const box = ref.current;
    if (!box || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width || fallback));
    observer.observe(box);
    return () => observer.disconnect();
  }, [fallback]);
  return [ref, width] as const;
}

export function ForecastChart({ editions, focus, showEarlier, showOutcome, observations = [], unit, selected, onSelect }: Props) {
  const [box, width] = useWidth();
  const [hovered, setHovered] = useState<string | null>(null);
  const edition = editions[focus];
  const newest = editions[editions.length - 1];
  const months = [...new Set(editions.flatMap((e) => e.points.map((p) => p.month)))].sort();
  const narrow = width < 520;
  const innerWidth = width - MARGIN.left - MARGIN.right;
  const innerHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
  const top = Math.ceil(Math.max(...editions.flatMap((e) => e.points.map((p) => p.value)), ...observations.map((o) => o.value)));
  const x = scaleLinear({ domain: [0, months.length - 1], range: [0, innerWidth] });
  const y = scaleLinear({ domain: [0, top], range: [innerHeight, 0], nice: true });
  const xOf = (month: string) => x(months.indexOf(month));
  // A daily observation sits at its day within the month, so it is not mistaken for a monthly value.
  const xOfDay = (date: string) => x(months.indexOf(date.slice(0, 7)) + (Number(date.slice(8, 10)) - 15) / 30);
  const at = { x: (p: { month: string }) => xOf(p.month), y: (p: { value: number }) => y(p.value) };
  const { history, forecast } = lines(edition);
  const points = edition.points;
  const current = selected ?? hovered;

  // Roving focus: one point is in the tab order; arrow keys pick and focus its neighbours.
  const stop = points.some((p) => p.month === selected) ? selected : points[0].month;
  const moved = useRef(false);
  useEffect(() => {
    if (moved.current) document.getElementById(`point-${selected}`)?.focus();
    moved.current = false;
  }, [selected]);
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

  // A tap or hover anywhere over the plot picks the nearest month, so points need no 44 px targets.
  function nearest(event: MouseEvent<SVGElement>) {
    const pointer = localPoint(event);
    if (!pointer) return null;
    const month = months[clamp(Math.round(x.invert(pointer.x - MARGIN.left)), months.length)];
    return points.some((p) => p.month === month) ? month : null;
  }

  const tip = current && points.find((p) => p.month === current);
  const yTicks = y.ticks(narrow ? 4 : 5);
  const peak = outcomes(newest).reduce((a, b) => (b.value > a.value ? b : a));
  // In the newest edition the outcome is its own history: drawing both would hide the outcome under the history line.
  const latest = focus === editions.length - 1;
  const outcomeLine = showOutcome && (
    <g className="outcome-line">
      <LinePath className="outcome" data={outcomes(newest)} {...at} />
      {outcomes(newest).map((p) => (
        <circle key={p.month} className="outcome-dot" cx={xOf(p.month)} cy={y(p.value)} r={narrow ? 1.75 : 2.5} />
      ))}
    </g>
  );
  // Phone-width dots stay smaller than the gap between months, so a run of them reads as points, not a bar.
  const radius = narrow ? 2 : 3;
  const calloutText = `${dollars(peak.value)} in ${monthName(peak.month)}`;
  const callout = calloutBox(xOf(peak.month), y(peak.value), innerWidth, calloutText);
  const tipText = tip && `${monthName(tip.month, "short")}: ${dollars(tip.value)}, ${kind(edition, tip.month)} in ${monthName(edition.id, "short")} edition`;
  const tipBox = tip && tipText ? placeTooltip(xOf(tip.month), y(tip.value), innerWidth, innerHeight, tipText, showOutcome ? callout : null) : null;
  const yearStarts = months.filter((m) => m.endsWith("-01") || (!narrow && m.endsWith("-07")));

  return (
    <div className={narrow ? "chart narrow" : "chart"} ref={box}>
      <svg
        width={width}
        height={HEIGHT}
        role="group"
        aria-label={`${edition.name} edition, ${unit}`}
        // Hover is read over the whole plot, the points included, so moving onto a dot keeps its tooltip.
        onPointerMove={(e) => setHovered(nearest(e))}
        onPointerLeave={() => setHovered(null)}
      >
        <Group left={MARGIN.left} top={MARGIN.top}>
          {yTicks.map((v) => (
            <g key={v} className="grid">
              <line x1={0} x2={innerWidth} y1={y(v)} y2={y(v)} />
              <text x={-8} y={y(v) + 4} textAnchor="end">{`$${v}`}</text>
            </g>
          ))}
          {yearStarts.map((m) => (
            <text key={m} className="axis-label" x={xOf(m)} y={innerHeight + 24} textAnchor="middle">
              {monthName(m, "short")}
            </text>
          ))}
          {editions.map((e, i) =>
            i !== focus && showEarlier && i <= focus ? (
              <LinePath key={e.id} className="earlier" data={lines(e).forecast} {...at} />
            ) : null,
          )}
          {outcomeLine}
          {!(latest && showOutcome) && <LinePath className="history" data={history} {...at} />}
          <LinePath className="forecast" data={forecast} {...at} />
          {observations.map((o) => (
            <path
              key={o.date}
              className="observed"
              d={`M${xOfDay(o.date)},${y(o.value) - 5}l5,5l-5,5l-5,-5z`}
              aria-label={`Latest observation ${o.date}: ${dollars(o.value)}`}
              role="img"
            />
          ))}
          <line className="edition-marker" x1={xOf(edition.lastHistory)} x2={xOf(edition.lastHistory)} y1={0} y2={innerHeight} />
          <text className="edition-label" x={xOf(edition.lastHistory) + 6} y={innerHeight - 8}>
            {narrow ? edition.name.replace(/ (\d\d)(\d\d)$/, " ’$2") : `${edition.name} edition`}
          </text>
          <rect
            className="hit"
            width={innerWidth}
            height={innerHeight}
            onClick={(e) => {
              const month = nearest(e);
              if (month) onSelect(month);
            }}
          />
          <g>
            {points.map((p) => (
              <circle
                key={p.month}
                id={`point-${p.month}`}
                role="button"
                tabIndex={p.month === stop ? 0 : -1}
                onKeyDown={(e) => keys(e, p.month)}
                aria-label={`${monthName(p.month)}: ${dollars(p.value)}, ${kind(edition, p.month)}`}
                className={`point ${kind(edition, p.month)}${p.month === selected ? " selected" : ""}`}
                cx={xOf(p.month)}
                cy={y(p.value)}
                r={p.month === selected ? radius * 2 : radius}
                onClick={() => onSelect(p.month)}
              />
            ))}
          </g>
          {showOutcome && !(tipBox && overlaps(tipBox, callout)) && (
            <g className="callout" aria-hidden="true">
              <line x1={xOf(peak.month) + 5} y1={y(peak.value)} x2={callout.left - 4} y2={y(peak.value) + 14} />
              <text x={callout.left} y={callout.bottom - 4}>{calloutText}</text>
            </g>
          )}
          {tipBox && (
            <g className="tooltip" aria-hidden="true" transform={`translate(${tipBox.left},${tipBox.top})`}>
              <rect width={tipBox.right - tipBox.left} height={TIP_HEIGHT} rx={2} />
              <text x={8} y={19}>{tipText}</text>
            </g>
          )}
        </Group>
      </svg>
    </div>
  );
}

interface Box { left: number; top: number; right: number; bottom: number }

const TIP_HEIGHT = 28;

function overlaps(a: Box, b: Box) {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

// One callout per chart: a leader line from the highest outcome to its label in clear space to the right. Widths are
// estimated from the font sizes in chart.css (15 px semibold here, 13 px in the tooltip).
function calloutBox(x: number, y: number, width: number, text: string): Box {
  const left = Math.min(x + 24, width - 170);
  return { left, top: y + 5, right: left + text.length * 9, bottom: y + 24 };
}

// Above the point and beside it, so a finger on a phone does not cover it. Where that covers the callout it goes below
// the point instead; if both do, the chart drops the callout while the tooltip shows.
function placeTooltip(x: number, y: number, width: number, height: number, text: string, avoid: Box | null): Box {
  const w = text.length * 7.2 + 16;
  const left = Math.max(0, Math.min(x - w / 2, width - w));
  const at = (top: number) => ({ left, top, right: left + w, bottom: top + TIP_HEIGHT });
  const above = at(Math.max(0, y - 44));
  if (!avoid || !overlaps(above, avoid)) return above;
  const below = at(Math.min(height - TIP_HEIGHT, y + 16));
  return overlaps(below, avoid) ? above : below;
}
