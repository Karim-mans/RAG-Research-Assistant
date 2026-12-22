// The forecast data files (format "steo-forecast-files/1"), written by scripts/forecasts/files.py and described in
// docs/forecast-files.md. Terms follow GLOSSARY.md. Months are YYYY-MM, days YYYY-MM-DD. A number is never zero in
// place of a missing value: what can be missing is null, and says so below.

/** One edition in the index, in edition chronology (by reference month). */
export interface EditionEntry {
  edition: string;
  released_on: string;
  /** The tables workbook the values come from, and EIA's link to it. */
  file_name: string;
  url: string;
}

export interface ForecastIndex {
  format: "steo-forecast-files/1";
  built_at: string;
  /** The newest edition by publication chronology (release date, then reference month); null in an empty archive. */
  newest_edition: string | null;
  editions: EditionEntry[];
  series: { id: string; label: string; unit: string; file: string; updated: Updated }[];
}

export interface Updated {
  /** The newest edition holding the series, and the last latest observation's day. */
  edition: string | null;
  observed_through: string | null;
}

/** A value read from one workbook cell. */
export interface Value {
  period: string;
  value: number;
  cell: string;
}

/** A passage of an edition's report found for the series: its passage ref, its place in the report and EIA's link
 *  to the report. Only the edition's own report is searched, never its workbook or another edition. */
export interface ReportPassage {
  ref: string;
  locator: string;
  url: string;
}

/** A series in one edition. A value is history when its period is on or before `history_through`, else
 * forecast; a forecast of a month before the edition's own is EIA's estimate of it (kind in chart/model.ts). */
export interface SeriesEdition extends EditionEntry {
  sheet: string;
  history_through: string | null;
  values: Value[];
  /** EIA's link to the edition's report PDF; null until the report has been found in the search index. */
  report_url: string | null;
  /** Best first; empty until the edition's report has been searched. */
  passages: ReportPassage[];
  /** The workbook is a re-issue, with its own release date. Absent when it is not, and from older files. */
  reissued?: true;
}

/** Points at a value in the file: the named edition's value for the entry's target period, which holds its cell. */
export interface ValueRef {
  edition: string;
  value: number;
}

export interface Outcome {
  period: string;
  latest: ValueRef;
  first_reported: ValueRef;
}

export interface LatestObservation {
  date: string;
  frequency: "daily" | "weekly";
  value: number;
  /** The data API request it came from, without its key. */
  request: string;
}

/** The daily or weekly history of a series, in a file named after EIA's data API series (format "observation-files/1").
 * Apart from the Explorer's files, and never an outcome or part of an error. */
export interface ObservationFile {
  format: "observation-files/1";
  series: { id: string; explorer_series: string; unit: string; frequency: "daily" | "weekly" };
  observed_through: string;
  /** The day the newest value had been published by: when the archive first held it. Null where it does not say. */
  published_by: string | null;
  /** The data API request the newest value came from, without its key. */
  request: string;
  values: { date: string; value: number }[];
}

export type ChangeKind = "revision" | "realisation" | "correction";

/** A change between consecutive editions; the two values are those editions' values for `period`. Unchanged months
 * are left out, except realisations, which are listed even of size 0. */
export interface Change {
  period: string;
  from_edition: string;
  to_edition: string;
  kind: ChangeKind;
  /** Newer minus older. */
  size: number;
}

/** A yearly figure calculated from the months listed (values of the same edition) by the series' yearly rule. */
export interface YearlyFigure {
  edition: string;
  year: string;
  complete: boolean;
  /** Null when the year lacks a month its rule needs; `missing` names them. */
  value: number | null;
  missing: string[];
  history_months: number;
  months: string[];
  /** EIA's own figure from the report's Table 2, where the archive has it. */
  reported: { value: number; unit: string; locator: string; url: string } | null;
}

export interface YearlyChange {
  year: string;
  from_edition: string;
  to_edition: string;
  from_value: number;
  to_value: number;
  total: number;
  /** The parts add up to the total before rounding. */
  parts: Record<ChangeKind, number>;
}

/** A forecast (the edition's value for `period`) against an outcome (the named edition's value for `period`). */
export interface Scored {
  edition: string;
  error: number;
  /** Null when the outcome is zero. */
  percentage_error: number | null;
}

export interface ForecastError {
  edition: string;
  period: string;
  horizon: number;
  latest: Scored;
  first_reported: Scored;
}

export interface AccuracyBand {
  band: "0-3" | "4-6" | "7-12" | "13+";
  count: number;
  editions: number;
  target_periods: number;
  evaluation_period: { from: string; through: string } | null;
  /** Null when the band has no forecasts. */
  mean_error: number | null;
  mean_absolute_percentage_error: number | null;
  percentage_count: number;
  /** Fewer than `min_target_periods` target months: shown, flagged, never hidden. */
  thin: boolean;
  min_target_periods: number;
  /** The errors it rests on, as [edition, period]. */
  forecasts: [string, string][];
  periods_differ_between_bands: boolean;
}

export interface ForecastSeriesFile {
  format: "steo-forecast-files/1";
  series: {
    id: string;
    label: string;
    unit: string;
    sheet: string;
    yearly_rule: "mean" | "sum" | "december";
    /** The label to show beside a calculated yearly figure. */
    yearly_label: string;
  };
  updated: Updated;
  editions: SeriesEdition[];
  outcomes: Outcome[];
  latest_observations: LatestObservation[];
  changes: Change[];
  yearly: YearlyFigure[];
  yearly_changes: YearlyChange[];
  errors: ForecastError[];
  accuracy: { latest: AccuracyBand[]; first_reported: AccuracyBand[] };
}
