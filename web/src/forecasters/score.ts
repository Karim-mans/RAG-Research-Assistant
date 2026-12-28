// How far off each forecaster was for a finished year (the spec's "How far off"): its last figure published before the
// year began, against the real average from forecasters.json. The file holds no errors; the page works them out here.
import type { Forecaster, ForecasterEdition, ForecasterPrice, RealYear } from "./types";

export interface Score {
  forecaster: Forecaster;
  edition: ForecasterEdition;
  /** YYYY-MM-DD: the day the figure could first be known, its edition's publication or a corrected copy's collection. */
  day: string;
  value: number;
  corrected: boolean;
  /** The figure less the real average, to the cent: above nought when it was too high. */
  difference: number;
  /** The difference as a share of the real average, in per cent. */
  percent: number;
}

export type Scoring =
  /** The file has no real price: the EIA series it comes from may not be shown. */
  | { kind: "no-real" }
  /** Not all twelve months of the year are recorded yet. */
  | { kind: "unfinished" }
  | {
    kind: "scored"; real: RealYear; scores: Score[];
    /** Not counted, so never scored, though it has figures for the year. */
    leftOut: Forecaster[];
    /** Counted, with figures for the year, but none published before it began. */
    notBefore: Forecaster[];
  };

export function scoresFor(price: ForecasterPrice, year: string): Scoring {
  if (!price.real) return { kind: "no-real" };
  const real = price.real.years.find((y) => y.year === year);
  if (!real) return { kind: "unfinished" };
  const scores = price.forecasters.filter((f) => f.counted).flatMap((forecaster) => {
    const last = lastBefore(forecaster, year);
    if (!last) return [];
    const difference = Math.round((last.value - real.value) * 100) / 100;
    return [{ forecaster, ...last, difference, percent: (difference / real.value) * 100 }];
  });
  const leftOut = price.forecasters.filter((f) => !f.counted && hasYear(f, year));
  const notBefore = price.forecasters.filter((f) => f.counted && hasYear(f, year) && !lastBefore(f, year));
  return { kind: "scored", real, scores, leftOut, notBefore };
}

/** The forecaster's figure for the year that could last be known before 1 January of it. */
function lastBefore(forecaster: Forecaster, year: string) {
  let last: Omit<Score, "forecaster" | "difference" | "percent"> | null = null;
  for (const edition of forecaster.editions) {
    edition.figures.forEach((figure, index) => {
      if (figure.year !== year || figure.available_from >= `${year}-01-01`) return;
      if (last && figure.available_from < last.day) return;
      const copy = edition.figures.slice(0, index).some((f) => f.year === year);
      last = { edition, day: figure.available_from, value: figure.value, corrected: figure.corrected === true || copy };
    });
  }
  return last as Omit<Score, "forecaster" | "difference" | "percent"> | null;
}

const hasYear = (forecaster: Forecaster, year: string) =>
  forecaster.editions.some((e) => e.figures.some((f) => f.year === year));
