// What the chart needs to know about a point, kept apart from drawing so it reads like the glossary.
import type { Edition, Point } from "./types";

/** An estimate is the publisher's figure for a month already over when the edition came out, before the real one was known.
 * The files record it as a forecast, since it is not what happened. */
export type Kind = "history" | "estimate" | "forecast";

export function kind(edition: Pick<Edition, "id" | "lastHistory">, month: string): Kind {
  if (edition.lastHistory !== null && month <= edition.lastHistory) return "history";
  return month < edition.id ? "estimate" : "forecast";
}

/** The edition's lines, each starting where the one before it ends so that they join. `forecast` is everything that is not
 * history; `estimate` and `ahead` are its two parts, the first empty where the edition estimates no month. */
export function lines(edition: Edition) {
  const forecast = edition.points.filter((p) => edition.lastHistory === null || p.month >= edition.lastHistory);
  const last = estimates(edition).at(-1)?.month;
  return {
    history: edition.points.filter((p) => kind(edition, p.month) === "history"),
    forecast,
    estimate: last ? forecast.filter((p) => p.month <= last) : [],
    ahead: last ? forecast.filter((p) => p.month >= last) : forecast,
  };
}

/** The months the edition estimates. */
export function estimates(edition: Edition): Point[] {
  return edition.points.filter((p) => kind(edition, p.month) === "estimate");
}

/** The outcome line: what the newest edition records as history. */
export function outcomes(newest: Edition): Point[] {
  return lines(newest).history;
}

/** A forecast minus its outcome, or null when the month is not a forecast here or has no outcome yet. */
export function forecastError(edition: Edition, month: string, newest: Edition): number | null {
  const forecast = edition.points.find((p) => p.month === month);
  const outcome = outcomes(newest).find((p) => p.month === month);
  if (!forecast || !outcome || kind(edition, month) !== "forecast") return null;
  return forecast.value - outcome.value;
}

// Made once: building one is slow, and a chart with every edition compared names thousands of months at each key press.
const MONTH = {
  long: new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" }),
  short: new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" }),
};
const DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

/** Text that is no date reads "Invalid Date", where the formatter itself would throw and take the page down. */
function named(format: Intl.DateTimeFormat, date: Date) {
  return Number.isNaN(date.getTime()) ? "Invalid Date" : format.format(date);
}

/** "January 2026" from "2026-01". */
export function monthName(month: string, style: "long" | "short" = "long") {
  return named(MONTH[style], new Date(`${month}-15T00:00:00Z`));
}

/** "1 April 2026" from "2026-04-01". */
export function dayName(day: string) {
  return named(DAY, new Date(`${day}T12:00:00Z`));
}

export function dollars(value: number) {
  return `$${value.toFixed(2)}`;
}

/** Every month from the first to the last, as YYYY-MM. */
export function monthsBetween(first: string, last: string) {
  const index = (month: string) => Number(month.slice(0, 4)) * 12 + Number(month.slice(5)) - 1;
  return Array.from({ length: index(last) - index(first) + 1 }, (_, i) => {
    const month = index(first) + i;
    return `${Math.floor(month / 12)}-${String(month % 12 + 1).padStart(2, "0")}`;
  });
}
