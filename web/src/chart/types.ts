// One forecast series as the editions of a publication print it. Terms follow GLOSSARY.md: an edition records some
// target periods as history and forecasts the rest; the outcome is what the newest edition records as history.

/** One monthly value of a series in one edition, with the workbook cell it was read from. */
export interface Point {
  /** The target period, as YYYY-MM. */
  month: string;
  value: number;
  cell: string;
}

/** One edition of a series as the chart draws it. */
export interface Edition {
  /** The month the edition was published, as YYYY-MM. */
  id: string;
  name: string;
  /** The last target period the edition records as history; later ones are forecasts. Null when it records none. */
  lastHistory: string | null;
  points: Point[];
}

/** An edition of the prototype's hand-made sample, with the workbook its values were copied from. */
export interface SampleEdition extends Edition {
  /** The tables workbook the values come from. */
  file: string;
  /** The day EIA finished modelling for the edition. */
  modelled: string;
}

/** What happened in a target period: the value recorded as history by the edition named, the newest to record it;
 * where an earlier edition first reported another value, that one too. */
export interface Outcome {
  month: string;
  value: number;
  /** The recording edition's month, as YYYY-MM. */
  edition: string;
  firstReported?: { value: number; edition: string };
}

/** A provisional value from the publisher's data service for a period no edition has recorded yet. */
export interface Observation {
  /** The day observed, as YYYY-MM-DD. */
  date: string;
  value: number;
}

/** A forecast for a whole period, not a month: the average of several, with the lowest and highest where known. */
export interface PeriodForecast {
  /** The period's name, such as "Q4 2026". */
  name: string;
  /** The month it is drawn at, as YYYY-MM: the middle of the period. */
  month: string;
  value: number;
  low: number | null;
  high: number | null;
}
