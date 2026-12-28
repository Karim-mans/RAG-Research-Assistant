// forecasters.json as scripts/forecasters writes it and publishing leaves it (docs/forecast-files.md). The file holds
// figures only: the page works out the summary and the errors, so a forecaster taken off the site is in neither.

export interface ForecastersFile {
  format: "forecaster-figures/1";
  prices: ForecasterPrice[];
}

export interface ForecasterPrice {
  id: "brent" | "us_gas";
  label: string;
  unit: string;
  /** Null when the EIA series the real price comes from may not be shown. A year is absent until it is all recorded. */
  real: { series_id: string; years: RealYear[] } | null;
  /** In the registry's order. One with no figures, or that may not be shown, is absent. */
  forecasters: Forecaster[];
}

/** The average of the twelve months EIA recorded, as its newest edition gives them. */
export interface RealYear {
  /** YYYY */
  year: string;
  value: number;
  /** YYYY-MM: the EIA edition it was read from. */
  edition: string;
  published_on: string;
  url: string;
}

export interface Forecaster {
  /** Its series in series.json, which has the credit. */
  series_id: string;
  name: string;
  publication: string;
  /** Whether it enters the lowest, the highest, the gap and the scores. */
  counted: boolean;
  note: string | null;
  /** YYYY-MM-DD: the last day its publisher was read without a failure; null when that is not known. */
  read_on: string | null;
  /** By edition month, oldest first. */
  editions: ForecasterEdition[];
}

export interface ForecasterEdition {
  /** YYYY-MM */
  edition: string;
  /** As the publisher names it: "October 2026", "Fourth quarter of 2026". */
  name: string;
  /** YYYY-MM-DD: where the point stands on the chart. */
  published_on: string;
  /** The publisher's own report or file. */
  url: string;
  /** Present on an EIA edition whose kept copy is a re-issue: its first figures are not held. */
  reissued?: true;
  /** By year, then by copy, first copy first. Empty when the edition has no figure for a year still ahead. */
  figures: ForecasterFigure[];
}

export interface ForecasterFigure {
  /** YYYY: the calendar year whose average price this is. */
  year: string;
  value: number;
  /** Where in the publisher's file it stands. */
  locator: string;
  /** YYYY-MM-DD: the day the figure could first be known. The edition's publication, or for a corrected copy the day it
   * was collected. A comparison at an earlier date must not use it. */
  available_from: string;
  corrected?: true;
  /** EIA only: how many of the year's months had already happened, 0 to 11. */
  recorded_months?: number;
  /** The ECB survey only: how many forecasters gave a figure. */
  contributors?: number;
}
