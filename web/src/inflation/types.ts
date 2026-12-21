// inflation.json as scripts/economy/inflation.py writes it and scripts/deploy/permitted.py publishes it
// (docs/forecast-files.md). A block is null when the archive lacks it or it may not be shown; series.json says which.
export interface InflationFile {
  format: "inflation/1";
  parts: InflationPart[];
}

export type InflationPart = UkPart | UsPart;

export interface UkPart {
  country: "uk";
  figures: InflationFigures | null;
  forecasts: InflationForecasts | null;
}

export interface UsPart {
  country: "us";
  figures: UsFigures | null;
  outlook: UsOutlook | null;
  /** Absent from files written before PCE was collected. */
  pce?: UsPce | null;
  /** The Fed's projections of PCE inflation: another measure, never drawn with the consumer price figures. Absent from a
   * file built before they were read. */
  projections?: FedProjections | null;
}

export interface InflationFigures {
  series_id: string;
  unit: "%";
  /** The publisher's page for the series. */
  url: string;
  /** Each month's rate, oldest first, with the release that gave it, or null where the archive does not hold it. */
  values: { period: string; value: number; released_on: string | null; url: string | null }[];
}

export interface InflationForecasts {
  series_id: string;
  unit: "%";
  /** The newest edition held, as YYYY-MM. */
  edition: string;
  /** The file the figures were read from. */
  url: string;
  targets: ForecastTarget[];
}

/** One period's forecasts; a highest or lowest the publisher gave no usable figure for is null. */
export interface ForecastTarget {
  /** A fourth quarter, as YYYY-Q4. */
  period: string;
  average: ForecastFigure | null;
  lowest: ForecastFigure | null;
  highest: ForecastFigure | null;
}

/** A figure and its place in the file. */
export interface ForecastFigure { value: number; read_from: string }

/** A month of a US series: its yearly rate, or null and `missing`, the reason. */
export interface UsMonth { period: string; value: number | null; missing: string | null }

/** The official rates, worked out from the index of the Bureau of Labor Statistics. */
export interface UsFigures {
  series_id: string;
  unit: "%";
  url: string;
  values: (UsMonth & { released_on: string | null; url: string | null })[];
}

/** An index value and its workbook cell. */
export interface IndexCell { value: number; cell: string }

/** EIA's newest edition: every month's rate with the two index values of that edition it is worked out from. */
export interface UsOutlook {
  series_id: string;
  unit: "%";
  edition: string;
  released_on: string;
  file_name: string;
  sheet: string;
  url: string;
  /** `kind` is that of the month's own index: "estimate" is EIA's, for a month already over; null is no figure. */
  values: (UsMonth & { kind: "history" | "estimate" | "forecast" | null; index: IndexCell | null; year_before: IndexCell | null })[];
}

/** A figure as the site held it, with the day it was first seen there (not BEA's release day). */
export interface Seen { value: number; seen_on: string }

/** PCE prices from the Bureau of Economic Analysis, seasonally adjusted: the measure of the Fed's inflation projections.
 * Rates use the latest index; `first` is what the site held first, where that differs. */
export interface UsPce {
  series_id: string;
  unit: "%";
  url: string;
  values: (UsMonth & { index: Seen | null; first: Seen | null })[];
  /** Each year's fourth quarter on the fourth quarter before. */
  years: { year: string; value: number | null; seen_on: string | null; missing: string | null; first: Seen | null }[];
}

/** scripts/economy/forecast_rules.py */
export interface ForecastRule {
  measures: string;
  /** The publisher's own words. */
  stated: string;
  read_in: string;
  /** What the forecast is compared with, or null while that is not settled. */
  outcome: string | null;
  error_in: string;
  why_not_scored: string | null;
}

/** Federal Reserve officials' projections of one series, from Table 1 of each meeting's projection page, oldest first. */
export interface FedProjections {
  series_id: string;
  unit: "%";
  /** The newest meeting's page. */
  url: string;
  meetings: FedMeeting[];
  rule: ForecastRule;
}

export interface FedMeeting {
  /** YYYY-MM */
  edition: string;
  /** YYYY-MM-DD, the meeting's last day. */
  meeting: string;
  /** The meeting's projection page. */
  url: string;
  targets: FedTarget[];
}

/** A year end ("2026") for the rate, a fourth quarter ("2026-Q4") for inflation: the median and the range's two ends. */
export interface FedTarget {
  period: string;
  median: ForecastFigure | null;
  lowest: ForecastFigure | null;
  highest: ForecastFigure | null;
}
