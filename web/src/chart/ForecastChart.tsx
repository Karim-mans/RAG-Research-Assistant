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

  function keys(event: KeyboardEvent, month: string) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(month);
      return;
    }
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: -points.length, End: points.length }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const i = points.findIndex((p) => p.month === month);
    moved.current = true;
    onSelect(points[Math.min(points.length - 1, Math.max(0, i + step))].month);
  }

  // A tap or hover anywhere over the plot picks the nearest month, so points need no 44 px targets.
  function nearest(event: MouseEvent<SVGRectElement>) {
    const at = localPoint(event);
    if (!at) return null;
    const i = Math.round(x.invert(at.x - MARGIN.left));
    const month = months[Math.min(months.length - 1, Math.max(0, i))];
    return points.some((p) => p.month === month) ? month : null;
  }

  const tip = current && points.find((p) => p.month === current);
  const yTicks = y.ticks(narrow ? 4 : 5);
  const yearStarts = months.filter((m) => m.endsWith("-01") || (!narrow && m.endsWith("-07")));

  return (
    <div className="chart" ref={box}>
      <svg width={width} height={HEIGHT} role="group" aria-label={`${edition.name} edition, ${unit}`}>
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
          {showOutcome && <LinePath className="outcome" data={outcomes(newest)} {...at} />}
          <LinePath className="history" data={history} {...at} />
          <LinePath className="forecast" data={forecast} {...at} />
          {observations.map((o) => (
            <path
              key={o.date}
              className="observed"
              d={`M${xOf(o.date.slice(0, 7))},${y(o.value) - 5}l5,5l-5,5l-5,-5z`}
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
            onPointerMove={(e) => setHovered(nearest(e))}
            onPointerLeave={() => setHovered(null)}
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
                r={p.month === selected ? 6 : 3}
                onClick={() => onSelect(p.month)}
              />
            ))}
          </g>
          {showOutcome && (
            <Callout x={xOf(peak(outcomes(newest)).month)} y={y(peak(outcomes(newest)).value)} width={innerWidth}>
              {`${dollars(peak(outcomes(newest)).value)} in ${monthName(peak(outcomes(newest)).month)}`}
            </Callout>
          )}
          {tip && (
            <Tooltip x={xOf(tip.month)} y={y(tip.value)} width={innerWidth}>
              {`${monthName(tip.month, "short")}: ${dollars(tip.value)}, ${kind(edition, tip.month)}`}
            </Tooltip>
          )}
        </Group>
      </svg>
    </div>
  );
}

function peak<T extends { value: number }>(points: T[]) {
  return points.reduce((a, b) => (b.value > a.value ? b : a));
}

// One callout per chart: a leader line to the highest outcome, its label in clear space to the right.
function Callout({ x, y, width, children }: { x: number; y: number; width: number; children: string }) {
  const tx = Math.min(x + 24, width - 170);
  return (
    <g className="callout" aria-hidden="true">
      <line x1={x + 5} y1={y} x2={tx - 4} y2={y + 14} />
      <text x={tx} y={y + 20}>{children}</text>
    </g>
  );
}

// Beside the point and above it, so a finger on a phone does not cover it.
function Tooltip({ x, y, width, children }: { x: number; y: number; width: number; children: string }) {
  const w = children.length * 7.2 + 16;
  const left = Math.max(0, Math.min(x - w / 2, width - w));
  return (
    <g className="tooltip" aria-hidden="true" transform={`translate(${left},${Math.max(0, y - 44)})`}>
      <rect width={w} height={28} rx={2} />
      <text x={8} y={19}>{children}</text>
    </g>
  );
}
