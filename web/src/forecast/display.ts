import { monthName } from "../chart/model";
import type { Edition, Outcome as ChartOutcome } from "../chart/types";
import type { Outcome, SeriesEdition } from "./types";
import { finite } from "../known";

export function asChartEdition(edition: Pick<SeriesEdition, "edition" | "history_through" | "values">): Edition {
  return {
    id: edition.edition,
    name: monthName(edition.edition),
    lastHistory: edition.history_through,
    points: edition.values.map((v) => ({ month: v.period, value: v.value, cell: v.cell })),
  };
}

// Prices in dollars and cents; quantities with one decimal and a short unit, so a tooltip fits on a phone.
const SHORT_UNITS: Record<string, string> = { "billion kilowatthours": "billion kWh", "billion cubic feet": "Bcf" };

export function unitFormat(unit: string) {
  // An average can be smaller than the chart's smallest displayed unit.
  function withMean(format: (v: number) => string, axis: (v: number) => string, step: number) {
    const mean = (v: number) => v > 0 && v < step ? `Less than ${format(step)}` : format(v);
    return { format, axis, mean, priceUnit: unit.startsWith("dollars ") ? unit.slice("dollars ".length) : null };
  }
  if (unit.startsWith("dollars")) {
    return withMean(v => `$${finite(v).toFixed(2)}`, v => `$${v}`, 0.01);
  }
  const number = (v: number) => finite(v).toLocaleString("en-US", { maximumFractionDigits: 1 });
  return withMean(v => `${number(v)} ${SHORT_UNITS[unit] ?? unit}`, number, 0.1);
}

/** A workbook number as written, with a true minus sign; `signed` also marks a rise with "+". */
export function figure(value: number, signed = false) {
  return finite(value) < 0 ? `−${Math.abs(value)}` : `${signed && value > 0 ? "+" : ""}${value}`;
}

// A first-reported outcome counts as different only beyond a rewrite of the same value's last digits (the files' own
// tolerance for an unchanged value, docs/forecast-files.md).
export function outcomeDiffers(first: number, latest: number) {
  return Math.abs(first - latest) > 1e-7 * Math.abs(latest);
}

// The latest outcome, with the first-reported one where it differs (outcomeDiffers).
export function asChartOutcome(outcome: Outcome): ChartOutcome {
  const { latest, first_reported: first } = outcome;
  const differs = outcomeDiffers(first.value, latest.value);
  return {
    month: outcome.period,
    value: latest.value,
    edition: latest.edition,
    ...(differs ? { firstReported: { value: first.value, edition: first.edition } } : {}),
  };
}
