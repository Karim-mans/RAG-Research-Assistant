// rates.json as scripts/economy/rates.py writes it and scripts/deploy/permitted.py publishes it (docs/forecast-files.md).
// A block is null when the archive lacks it or it may not be shown; series.json says which.
import type { FedProjections, ForecastRule, InflationForecasts } from "../inflation/types";

export type { ForecastRule };

export interface RatesFile {
  format: "rates/1";
  parts: (RatesUkPart | RatesUsPart)[];
}

export interface RatesUkPart {
  country: "uk";
  rate: BankRate | null;
  forecasts: RateForecasts | null;
}

/** Bank Rate from the first day held, then each day it changed, oldest first. */
export interface BankRate {
  series_id: string;
  unit: "%";
  /** The Database's download of the newest year held. */
  url: string;
  /** YYYY-MM-DD: the last day the Database was read, so the rate is known to that day and no further. */
  read_on: string;
  values: BankRateDay[];
}

export interface BankRateDay {
  /** YYYY-MM-DD */
  day: string;
  value: number;
  /** The Database's download of that year. */
  url: string;
  /** False for the first day held, whose rate was set before it. */
  changed: boolean;
}

/** The Treasury's newest edition, as on the Inflation page, with the rule its figure is read by. */
export interface RateForecasts extends InflationForecasts {
  rule: ForecastRule;
}

export interface RatesUsPart {
  country: "us";
  rate: FedRate | null;
  projections: FedProjections | null;
}

/** The target range for the federal funds rate as each statement held set it, oldest first. */
export interface FedRate {
  series_id: string;
  unit: "%";
  /** The newest statement held. */
  url: string;
  values: FedDecision[];
  /** The middle at the end of each year whose last decision is held, with the statement that set it. */
  year_ends: { year: string; middle: number; day: string; url: string }[];
}

export interface FedDecision {
  /** YYYY-MM-DD, the statement's day. */
  day: string;
  decision: "maintain" | "lower" | "raise";
  low: number;
  high: number;
  /** The middle of the range: what this site follows as the rate. */
  middle: number;
  /** The statement. */
  url: string;
}
