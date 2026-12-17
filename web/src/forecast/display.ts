import { monthName } from "../chart/model";
import type { Edition } from "../chart/types";
import type { SeriesEdition } from "./types";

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
    return withMean(v => `$${v.toFixed(2)}`, v => `$${v}`, 0.01);
  }
  const number = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  return withMean(v => `${number(v)} ${SHORT_UNITS[unit] ?? unit}`, number, 0.1);
}
