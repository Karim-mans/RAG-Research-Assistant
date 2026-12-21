// rates.json as scripts/economy/rates.py writes it and scripts/deploy/permitted.py publishes it (docs/forecast-files.md).
// A block is null when the archive lacks it or it may not be shown; series.json says which.
import type { InflationForecasts } from "../inflation/types";

export interface RatesFile {
  format: "rates/1";
  /** The UK part only, so far. */
  parts: RatesUkPart[];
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
