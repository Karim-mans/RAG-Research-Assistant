// Invented forecast files for the replay's tests: one month, March 2026, through every case the fixtures lack. November
// revises October's forecast, December's workbook lacks the month, February's edition was re-issued after April's, and
// April first records the month, which May corrects.
import type { ForecastIndex, ForecastSeriesFile, SeriesEdition } from "../forecast/types";

export const MONTH = "2026-03";

// [edition, release day, last month of history, March's value]
const EDITIONS: [string, string, string, number | null][] = [
  ["2025-10", "2025-10-07", "2025-09", 60.11], ["2025-11", "2025-11-06", "2025-10", 65.22],
  ["2025-12", "2025-12-09", "2025-11", null], ["2026-01", "2026-01-13", "2025-12", 53.33],
  ["2026-02", "2026-04-20", "2026-01", 71.44], ["2026-03", "2026-03-10", "2026-02", 90.55],
  ["2026-04", "2026-04-07", "2026-03", 120.66], ["2026-05", "2026-05-06", "2026-04", 124.77],
];

const editions: SeriesEdition[] = EDITIONS.map(([edition, released_on, history_through, value]) => ({
  edition, released_on, history_through, file_name: `${edition}_base.xlsx`, url: `https://example.org/${edition}_base.xlsx`,
  sheet: "2tab", report_url: null, passages: [],
  values: [
    ...(value === null ? [] : [{ period: MONTH, value, cell: "F8" }]),
    { period: "2026-06", value: 80, cell: "I8" },
  ],
}));

const errors = EDITIONS.flatMap(([edition, , history, value]) => value === null || history >= MONTH ? [] : [{
  edition, period: MONTH, horizon: 0,
  latest: { edition: "2026-05", error: value - 124.77, percentage_error: 100 * (value - 124.77) / 124.77 },
  first_reported: { edition: "2026-04", error: value - 120.66, percentage_error: 100 * (value - 120.66) / 120.66 },
}]);

export const BRENT: ForecastSeriesFile = {
  format: "steo-forecast-files/1",
  series: { id: "BREPUUS", label: "Brent crude oil spot price", unit: "dollars per barrel", sheet: "2tab", yearly_rule: "mean",
    yearly_label: "Calculated: mean of the twelve months" },
  updated: { edition: "2026-05", observed_through: "2026-05-08" },
  editions,
  outcomes: [{ period: MONTH, latest: { edition: "2026-05", value: 124.77 }, first_reported: { edition: "2026-04", value: 120.66 } }],
  latest_observations: [{ date: "2026-05-08", frequency: "daily", value: 133.88, request: "petroleum/pri/spt/data" }],
  changes: [
    { period: MONTH, from_edition: "2025-10", to_edition: "2025-11", kind: "revision", size: 5.11 },
    { period: MONTH, from_edition: "2026-01", to_edition: "2026-02", kind: "revision", size: 18.11 },
    { period: MONTH, from_edition: "2026-02", to_edition: "2026-03", kind: "revision", size: 19.11 },
    { period: MONTH, from_edition: "2026-03", to_edition: "2026-04", kind: "realisation", size: 30.11 },
    { period: MONTH, from_edition: "2026-04", to_edition: "2026-05", kind: "correction", size: 4.11 },
  ],
  yearly: [], yearly_changes: [], errors, accuracy: { latest: [], first_reported: [] },
};

export const INDEX: ForecastIndex = {
  format: "steo-forecast-files/1", built_at: "2026-05-09T03:30:00Z", newest_edition: "2026-05",
  editions: editions.map(({ edition, released_on, file_name, url }) => ({ edition, released_on, file_name, url })),
  series: ["BREPUUS", "NGHHUUS", "NGWGPUS"].map(id => ({ id, file: `${id}.json`, updated: BRENT.updated,
    label: id === "BREPUUS" ? BRENT.series.label : id === "NGHHUUS" ? "Henry Hub natural gas spot price" : "Working gas",
    unit: "dollars per barrel" })),
};
