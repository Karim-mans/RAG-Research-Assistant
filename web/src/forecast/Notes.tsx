import { dayName, monthName } from "../chart/model";
import type { Outcome as ChartOutcome } from "../chart/types";
import type { ForecastIndex, ForecastSeriesFile } from "./types";
import { notShown, type SeriesNotice } from "./notices";
import { OBSERVATION_SCOPE } from "./observations";

// Says in words which edition each shown outcome comes from, so the red line is labelled without hovering.
export function RevealNote({ outcomes, observed, seriesId, daily }: {
  outcomes: ChartOutcome[]; observed: boolean; seriesId?: string;
  /** What is said about the series the latest observations belong to. */
  daily?: SeriesNotice;
}) {
  const scope = seriesId ? OBSERVATION_SCOPE[seriesId] : undefined;
  const editions = [...new Set(outcomes.map((o) => o.edition))].sort().map((e) => monthName(e));
  const recorded = editions.length === 1
    ? `the ${editions[0]} edition records it`
    : `the newest edition to record it gives it (${editions[0]} to ${editions[editions.length - 1]})`;
  const corrected = outcomes.filter((o) => o.firstReported).length;
  return (
    <p className="reveal-note">
      {editions.length > 0 && `What happened is each month as ${recorded}.`}
      {corrected > 0 && ` ${corrected === 1 ? "One month was" : `${corrected} months were`} first reported with another value; a forecast of such a month is scored against both.`}
      {observed && " Latest observations from EIA’s data API are provisional and are not scored."}
      {observed && scope && ` ${scope.note}`}
      {observed && daily?.credit && ` ${daily.credit}.`}
      {daily && !daily.shown && ` ${notShown(daily.label)}`}
    </p>
  );
}

/** Which edition the chart's data comes from, and the series' credit; when the section changed is said above it
 * (SectionDate.tsx). */
export function DataStamp({ index, file, credit }: { index: ForecastIndex; file: ForecastSeriesFile; credit?: string | null }) {
  const newest = index.editions.find((e) => e.edition === file.updated.edition);
  if (!file.updated.edition && !credit) return null;
  const released = newest ? ` (released ${dayName(newest.released_on)})` : "";
  return (
    <p className="data-stamp">
      {file.updated.edition && `Newest data from the ${monthName(file.updated.edition)} edition${released}.`}
      {credit && `${file.updated.edition ? " " : ""}${credit}.`}
    </p>
  );
}
