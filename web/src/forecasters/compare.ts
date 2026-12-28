// What the Compare forecasters view works out from forecasters.json (docs/forecast-files.md): the prices it may offer, the
// years a price has figures for, and each forecaster's line for one year. The file holds figures only.
import { dayName } from "../chart/model";
import type { SeriesNotice } from "../forecast/notices";
import { FORECASTERS, lookOf, type Look } from "./forecasters";
import type { Forecaster, ForecasterEdition, ForecasterPrice, ForecastersFile } from "./types";

/** A price is offered once two forecasters that count have a figure for it: before then there is nothing to compare. */
export function offered(file: ForecastersFile): ForecasterPrice[] {
  return file.prices.filter((price) =>
    price.forecasters.filter((f) => f.counted && f.editions.some((e) => e.figures.length > 0)).length >= 2);
}

/** Every year at least two forecasters that count gave a figure for, in order: with fewer there is nothing to compare, as
 * for a price (`offered`). A survey that looks further ahead than the others adds no year of its own. */
export function yearsOf(price: ForecasterPrice): string[] {
  const years = price.forecasters.filter((f) => f.counted)
    .flatMap((f) => [...new Set(f.editions.flatMap((e) => e.figures.map((x) => x.year)))]);
  return [...new Set(years.filter((year) => years.indexOf(year) !== years.lastIndexOf(year)))].sort();
}

/** The year under way by the visitor's clock if it has figures, else the nearest one that has (the earlier of two as near). */
export function openingYear(years: string[], today = new Date()): string {
  const now = today.getFullYear();
  return years.reduce((best, year) => Math.abs(Number(year) - now) < Math.abs(Number(best) - now) ? year : best, years[0]);
}

/** One figure on a forecaster's line: where it stands and what a visitor is told about it. */
export interface LinePoint {
  /** YYYY: the year whose average it is. */
  year: string;
  /** YYYY-MM-DD: the edition's publication, or the day a corrected copy was collected. */
  day: string;
  value: number;
  edition: ForecasterEdition;
  corrected: boolean;
  /** Which copy of the edition's figure it is, the first being 0. */
  copy: number;
  /** What it changed from: the edition before's figure, or for a corrected copy its first copy. */
  change: { from: number; edition: string | null } | null;
  recordedMonths: number;
  contributors: number | null;
}

export interface Line {
  forecaster: Forecaster;
  /** Its dashes and marker on the chart. */
  look: Look;
  points: LinePoint[];
}

/** Each forecaster's figures for the year, in the order they could be known. One with none for the year has no line. */
export function linesFor(price: ForecasterPrice, year: string): Line[] {
  return price.forecasters.flatMap((forecaster, place) => {
    const points: LinePoint[] = [];
    for (const edition of forecaster.editions) {
      const copies = edition.figures.filter((f) => f.year === year);
      // The edition before's figure as it stood when this one came out: a correction collected later is not it.
      const before = points.filter((p) => p.edition !== edition && p.day <= edition.published_on)
        .sort((a, b) => a.day.localeCompare(b.day)).at(-1);
      copies.forEach((figure, copy) => {
        points.push({
          year,
          day: figure.available_from,
          value: figure.value,
          edition,
          corrected: figure.corrected === true || copy > 0,
          copy,
          change: copy > 0 ? { from: copies[copy - 1].value, edition: null }
            : before ? { from: before.value, edition: before.edition.name } : null,
          recordedMonths: figure.recorded_months ?? 0,
          contributors: figure.contributors ?? null,
        });
      });
    }
    points.sort((a, b) => a.day.localeCompare(b.day));
    return points.length ? [{ forecaster, look: lookOf(forecaster.series_id, place), points }] : [];
  });
}

/** A point's name on the page: the forecaster's series, the edition and the copy, which no other point shares. */
export const pointId = (line: Line, point: LinePoint) => `${line.forecaster.series_id}-${point.edition.edition}-${point.copy}`;

/** "up $26.00 from the October 2025 edition", or for a corrected copy from its first copy. */
export function changeText(point: LinePoint, year: string, format: (value: number) => string) {
  const { change } = point;
  if (!change) return `its first figure for ${year}`;
  const from = change.edition ? `the ${change.edition} edition` : "its first copy";
  const by = Math.round((point.value - change.from) * 100) / 100;
  return by === 0 ? `unchanged from ${from}` : `${by > 0 ? "up" : "down"} ${format(Math.abs(by))} from ${from}`;
}

/** What else a visitor must know of the point: made during the year, how much of it was recorded, a survey's size. */
export function pointFacts(point: LinePoint, year: string): string[] {
  return [
    ...(point.day >= `${year}-01-01` ? [`made during ${year}`] : []),
    ...(point.recordedMonths > 0 ? [`${point.recordedMonths} of 12 months recorded`] : []),
    ...(point.contributors ? [`the average of ${point.contributors} forecasters`] : []),
  ];
}

export function pointLabel(line: Line, point: LinePoint, format: (value: number) => string) {
  const { year } = point;
  const edition = `${point.edition.name} edition${point.edition.reissued ? ", re-issued" : ""}`;
  const when = point.corrected ? `corrected on ${dayName(point.day)}` : `published ${dayName(point.day)}`;
  return [`${line.forecaster.name}, ${edition}, ${when}: ${format(point.value)}`, changeText(point, year, format),
    ...pointFacts(point, year)].join(", ");
}

/** Who the chart leaves out, so that silence is never taken for agreement: those with no figure for the year, those that
 * give none for the price at all, and those taken off the site (named by their series, as everywhere else). */
export function missing(price: ForecasterPrice, lines: Line[], notices: SeriesNotice[]) {
  const drawn = new Set(lines.map((line) => line.forecaster.series_id));
  const off = (series: string) => notices.find((n) => n.id === series && !n.shown);
  const own = FORECASTERS.filter((f) => f.price === price.id);
  const inFile = price.forecasters.map((f) => ({ series: f.series_id, name: f.name }));
  const expected = [...own, ...inFile.filter((f) => !own.some((g) => g.series === f.series))];
  const named = new Set([...own, ...price.forecasters].map((f) => f.name));
  return {
    noYear: unique(expected.filter((f) => !drawn.has(f.series) && !off(f.series)).map((f) => f.name)),
    noPrice: unique(FORECASTERS.filter((f) => !named.has(f.name)).map((f) => f.name)),
    off: own.flatMap((f) => off(f.series) && !inFile.some((g) => g.series === f.series) ? [off(f.series)!] : []),
  };
}

const unique = (names: string[]) => [...new Set(names)];

/** "EIA, World Bank or IMF". */
export function either(names: string[]) {
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} or ${names[names.length - 1]}`;
}

const DAY_MS = 864e5;

/** Whether a forecaster's publisher was last read too long ago for its pace: the scripted ones are read each night, so
 * two nights missed are late; the hand-entered ones once an edition is out, with a month's grace. */
export function readLate(forecaster: Forecaster, now = Date.now()) {
  if (forecaster.read_on === null) return true;
  const every = FORECASTERS.find((f) => f.series === forecaster.series_id)?.readEvery ?? 2;
  return now - (Date.parse(`${forecaster.read_on}T00:00:00Z`) + DAY_MS) > every * DAY_MS;
}
