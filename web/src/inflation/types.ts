// inflation.json as scripts/economy/inflation.py writes it and scripts/deploy/permitted.py publishes it
// (docs/forecast-files.md). A block is null when the archive lacks it or it may not be shown; series.json says which.
export interface InflationFile {
  format: "inflation/1";
  parts: InflationPart[];
}

export interface InflationPart {
  country: "uk";
  figures: InflationFigures | null;
  forecasts: InflationForecasts | null;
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
