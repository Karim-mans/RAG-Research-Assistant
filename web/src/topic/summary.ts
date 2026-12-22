// The line above a topic page's chart: the newest value, and what the outlook has for next year beside this one.
import { dayName, monthName } from "../chart/model";
import { unitFormat } from "../forecast/display";
import { OBSERVATION_SCOPE } from "../forecast/observations";
import type { ForecastSeriesFile, ObservationFile, SeriesEdition } from "../forecast/types";

// The site works a yearly figure out from the outlook's months, so the words say how, and never that EIA stated it.
const YEARLY = {
  mean: (next: string, now: string, year: number) => `averages ${next} for ${year + 1}, against ${now} for ${year}`,
  sum: (next: string, now: string, year: number) => `adds up to ${next} for ${year + 1}, against ${now} for ${year}`,
  december: (next: string, now: string, year: number) => `has ${next} at the end of ${year + 1}, against ${now} at the end of ${year}`,
};

/** A part whose figures are missing is left out; the latest month is not used, since it can be an estimate. */
export function summary(file: ForecastSeriesFile, { edition }: SeriesEdition, recent: ObservationFile | null): string {
  const { id, unit, yearly_rule: rule } = file.series;
  const { format, priceUnit } = unitFormat(unit);
  const year = Number(edition.slice(0, 4));
  const yearly = (of: number) => file.yearly.find((y) => y.edition === edition && y.year === String(of))?.value ?? null;
  const [now, next] = [yearly(year), yearly(year + 1)];
  const newest = recent?.values.at(-1);
  const scope = recent && OBSERVATION_SCOPE[id];
  const parts = [];
  if (recent && newest) {
    parts.push(`Latest ${recent.series.frequency} ${priceUnit ? "price" : "figure"}${scope ? `, ${scope.label}` : ""}: `
      + `${format(newest.value)}${priceUnit ? ` ${priceUnit}` : ""} on ${dayName(newest.date)}.`);
  }
  if (now !== null && next !== null) {
    const per = priceUnit && !newest ? ` ${priceUnit}` : "";
    parts.push(`EIA’s ${monthName(edition)} outlook ${YEARLY[rule](format(next) + per, format(now), year)}${scope ? " (US total)" : ""}.`);
  }
  return parts.join(" ");
}
