// The summary above the Compare forecasters chart, worked out from forecasters.json alone (docs/forecast-files.md): at a
// chosen date, each forecaster's figure from its newest edition published by then, and over the counted ones the lowest,
// the highest and the gap. A forecaster taken off the site is not in the file, so it is in none of these.
import { linesFor, type LinePoint } from "./compare";
import type { Forecaster, ForecasterEdition, ForecasterPrice } from "./types";

/** One forecaster's figure at the chosen date. */
export interface Standing {
  forecaster: Forecaster;
  point: LinePoint;
}

/** A forecaster with no figure at the chosen date: it had published nothing by then, or its newest edition by then has no
 * figure for the year. An older edition's figure is not used in its place: it would make a stale view look current. */
export interface LeftOut {
  forecaster: Forecaster;
  newest: ForecasterEdition | null;
}

/** Each forecaster's figure for the year from its newest edition published by `day`, as it could be known on that day. */
export function standingsAt(price: ForecasterPrice, year: string, day: string) {
  const lines = linesFor(price, year);
  const standings: Standing[] = [];
  const leftOut: LeftOut[] = [];
  for (const forecaster of price.forecasters) {
    const points = lines.find((line) => line.forecaster === forecaster)?.points ?? [];
    // An edition whose figures could first be known after the day (a re-issue's kept copy) was not yet out on it.
    const newest = forecaster.editions.filter((e) => e.published_on <= day
      && !(e.figures.some((f) => f.year === year) && e.figures.every((f) => f.year !== year || f.available_from > day)))
      .sort((a, b) => a.published_on.localeCompare(b.published_on)).at(-1) ?? null;
    const point = points.filter((p) => p.edition === newest && p.day <= day).at(-1);
    if (point) standings.push({ forecaster, point });
    else leftOut.push({ forecaster, newest });
  }
  return { standings, leftOut };
}

export interface Spread {
  lowest: Standing;
  highest: Standing;
  gap: number;
}

/** The lowest, the highest and the gap over the forecasters that count; none with fewer than two. */
export function spreadOf(standings: Standing[]): Spread | null {
  const counted = standings.filter((s) => s.forecaster.counted).sort((a, b) => a.point.value - b.point.value);
  if (counted.length < 2) return null;
  const lowest = counted[0], highest = counted[counted.length - 1];
  return { lowest, highest, gap: Math.round((highest.point.value - lowest.point.value) * 100) / 100 };
}

/** The visitor's day, YYYY-MM-DD, by their own clock. */
export function todayOf(now = new Date()) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** How long before `day` an edition published on `published` came out: "6 days". */
export function ageText(published: string, day: string) {
  const days = Math.round((Date.parse(`${day}T00:00:00Z`) - Date.parse(`${published}T00:00:00Z`)) / 864e5);
  return days === 0 ? "published that day" : `${days} ${days === 1 ? "day" : "days"}`;
}

/** The dates a visitor may compare at, as the address names them; the latest is the address without one. */
export type DateKey = "latest" | "start" | "3m" | "6m";

export interface DateOption {
  key: DateKey;
  label: string;
  /** YYYY-MM-DD */
  day: string;
  /** After the visitor's today, so it can't be chosen: no forecaster can be judged on what it has yet to publish. */
  toCome: boolean;
}

/** The latest is today, or the year's last day once it is over; then its first day, and three and six months before. */
export function dateOptions(year: string, today: string): DateOption[] {
  const before = String(Number(year) - 1);
  const options: Omit<DateOption, "toCome">[] = [
    { key: "latest", label: "Latest", day: today > `${year}-12-31` ? `${year}-12-31` : today },
    { key: "start", label: `Start of ${year}`, day: `${year}-01-01` },
    { key: "3m", label: "3 months before", day: `${before}-10-01` },
    { key: "6m", label: "6 months before", day: `${before}-07-01` },
  ];
  return options.map((option) => ({ ...option, toCome: option.day > today }));
}

/** The date the address asks for, or the latest when it asks for none, one the page does not offer or one still to come. */
export function chosenDate(asked: string | null | undefined, year: string, today: string): DateOption {
  const options = dateOptions(year, today);
  return options.find((o) => o.key === asked && !o.toCome) ?? options[0];
}

/** The day three months before `day`, YYYY-MM-DD; the 31st of a shorter month is its last day. */
export function threeMonthsBefore(day: string) {
  const [y, m, d] = day.split("-").map(Number);
  const month = y * 12 + (m - 1) - 3;
  const last = new Date(Date.UTC(Math.floor(month / 12), month % 12 + 1, 0)).getUTCDate();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${Math.floor(month / 12)}-${pad(month % 12 + 1)}-${pad(Math.min(d, last))}`;
}

export interface GapChange {
  /** YYYY-MM-DD: three months before the chosen date. */
  since: string;
  /** The counted forecasters with a figure on both days, and whether they are all those counted now. */
  over: Forecaster[];
  all: boolean;
  by: number;
}

/** How the gap moved in the three months to `day`, over the counted forecasters with a figure on both days only, so that
 * one joining or leaving does not pass for a change of mind; null with fewer than two of them. */
export function gapChange(price: ForecasterPrice, year: string, day: string, now: Standing[]): GapChange | null {
  const since = threeMonthsBefore(day);
  const then = standingsAt(price, year, since).standings.filter((s) => s.forecaster.counted);
  const counted = now.filter((s) => s.forecaster.counted);
  const both = counted.filter((s) => then.some((t) => t.forecaster === s.forecaster));
  const gapNow = spreadOf(both), gapThen = spreadOf(then.filter((t) => both.some((s) => s.forecaster === t.forecaster)));
  if (!gapNow || !gapThen) return null;
  return { since, over: both.map((s) => s.forecaster), all: both.length === counted.length,
    by: Math.round((gapNow.gap - gapThen.gap) * 100) / 100 };
}
