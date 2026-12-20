// What the chart needs to know about a point, kept apart from drawing so it reads like the glossary.
import type { Edition, Point } from "./types";

export type Kind = "history" | "forecast";

export function kind(edition: Edition, month: string): Kind {
  return edition.lastHistory !== null && month <= edition.lastHistory ? "history" : "forecast";
}

/** The edition's history and forecast lines; the forecast starts at the last historical month so the two join. */
export function lines(edition: Edition) {
  return {
    history: edition.points.filter((p) => kind(edition, p.month) === "history"),
    forecast: edition.points.filter((p) => edition.lastHistory === null || p.month >= edition.lastHistory),
  };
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

/** "January 2026" from "2026-01". */
export function monthName(month: string, style: "long" | "short" = "long") {
  return new Date(`${month}-15T00:00:00Z`).toLocaleString("en-GB", { month: style, year: "numeric", timeZone: "UTC" });
}

/** "1 April 2026" from "2026-04-01". */
export function dayName(day: string) {
  return new Date(`${day}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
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
