// Whether forecasters.json has every list and field the page reads, so that a damaged file says the figures are not
// available instead of breaking the page.
import type { ForecastersFile } from "./types";

const isObject = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);
const strings = (x: Record<string, unknown>, ...keys: string[]) => keys.every((k) => typeof x[k] === "string");
const number = (x: unknown) => typeof x === "number" && Number.isFinite(x);
const every = (x: unknown, ok: (each: Record<string, unknown>) => boolean) => Array.isArray(x) && x.every((e) => isObject(e) && ok(e));

export function wellFormed(read: unknown): read is ForecastersFile {
  return isObject(read) && read.format === "forecaster-figures/1" && every(read.prices, (price) =>
    strings(price, "id", "label", "unit")
    && (price.real === null || (isObject(price.real) && every(price.real.years, (y) =>
      strings(y, "year", "edition", "published_on", "url") && number(y.value))))
    && every(price.forecasters, (f) => strings(f, "series_id", "name", "publication") && typeof f.counted === "boolean"
      && every(f.editions, (e) => strings(e, "edition", "name", "published_on", "url")
        && every(e.figures, (x) => strings(x, "year", "available_from") && number(x.value)))));
}
