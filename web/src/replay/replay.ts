// The replay of one month's forecast: which editions are its steps, and what its address says. Terms follow GLOSSARY.md.
// Nothing here tells of an outcome, so that a page built from the steps reached cannot show what came later.
import { DEFAULT_VISIBILITY, VISIBILITIES, type Visibility } from "../datedEvents";
import type { EditionEntry, ForecastSeriesFile, SeriesEdition, Value } from "../forecast/types";

/** The series that can be replayed, in the order offered. */
export const REPLAY_SERIES = ["BREPUUS", "NGHHUUS"];
const DEFAULT_MONTH = "2026-10";

/** An edition that forecast the month. */
export interface ReplayStep {
  edition: SeriesEdition;
  /** The month's value in the edition's own workbook. */
  value: Value;
  /** The edition's workbook is a re-issue, released on its own later day. */
  reissued: boolean;
  /** The value less the step before's; null at the first step. */
  move: number | null;
  /** The editions released between the step before and this one that lack the month. */
  skipped: string[];
  /** The move is a revision between consecutive editions, which the Explorer can investigate. */
  investigable: boolean;
}

// Publication chronology: the question is what was known when, so a re-issue stands at its own date.
const byPublication = (a: EditionEntry, b: EditionEntry) =>
  a.released_on.localeCompare(b.released_on) || a.edition.localeCompare(b.edition);

const valueIn = (edition: SeriesEdition, month: string) => edition.values.find(v => v.period === month);

/** An edition that records the month as history holds its outcome, and one that came out after the month estimates it: neither
 * is a step. */
const forecasts = (edition: SeriesEdition, month: string) =>
  month >= edition.edition && (edition.history_through === null || month > edition.history_through) && valueIn(edition, month) !== undefined;

/** `published` is every edition of the publication: one whose workbook lacks the whole series is not in its file. */
export function replaySteps(file: ForecastSeriesFile, published: EditionEntry[], month: string): ReplayStep[] {
  const lacking = published.filter(p => !file.editions.some(e => e.edition === p.edition && valueIn(e, month)));
  return file.editions.filter(e => forecasts(e, month)).sort(byPublication).map((edition, i, steps) => {
    const before = steps[i - 1];
    const value = valueIn(edition, month)!;
    return {
      edition, value,
      // EIA issues each edition in its own month. Files from before the mark tell a re-issue by this alone.
      reissued: edition.reissued ?? edition.released_on.slice(0, 7) > edition.edition,
      move: before ? value.value - valueIn(before, month)!.value : null,
      skipped: before
        ? lacking.filter(e => byPublication(before, e) < 0 && byPublication(e, edition) < 0).sort(byPublication).map(e => e.edition)
        : [],
      investigable: before !== undefined && file.changes.some(c => c.period === month && c.kind === "revision" &&
        c.from_edition === before.edition && c.to_edition === edition.edition),
    };
  });
}

/** How many editions forecast each month that at least two do, in order of month. */
function stepCounts(file: ForecastSeriesFile) {
  const counts = new Map<string, number>();
  for (const edition of file.editions) {
    for (const { period } of edition.values) {
      if (forecasts(edition, period)) counts.set(period, (counts.get(period) ?? 0) + 1);
    }
  }
  return [...counts].filter(([, count]) => count >= 2).sort(([a], [b]) => a.localeCompare(b));
}

export const replayMonths = (file: ForecastSeriesFile) => stepCounts(file).map(([month]) => month);

/** A place in the replay, as its address names it: each part may be missing, or name nothing. */
export interface Place {
  series: string | null;
  month: string | null;
  /** The step's edition. Not a number, which an edition added or re-issued later would move. */
  step: string | null;
  revealed: boolean;
  /** The second view, which adds what was published after the step, marked. */
  lookingBack?: boolean;
  /** Which events' levels are shown. In the address, so a shared link shows the same events. */
  visibility?: Visibility;
}

const LOOKING_BACK = "looking-back";

/** Any `view` but looking back means the normal one, and any other events choice the default. */
export function readReplay(search: string): Place {
  const params = new URLSearchParams(search);
  const events = params.get("events");
  return {
    series: params.get("series"), month: params.get("month"), step: params.get("step"), revealed: params.get("reveal") === "1",
    lookingBack: params.get("view") === LOOKING_BACK,
    visibility: VISIBILITIES.find(v => v === events) ?? DEFAULT_VISIBILITY,
  };
}

export function replayPath({ series, month, step, revealed, lookingBack, visibility }: { series: string } & Partial<Place>) {
  return "/replay?" + new URLSearchParams({
    series, ...(month ? { month } : {}), ...(step ? { step, view: lookingBack ? LOOKING_BACK : "normal" } : {}),
    ...(step && visibility && visibility !== DEFAULT_VISIBILITY ? { events: visibility } : {}),
    ...(revealed ? { reveal: "1" } : {}),
  });
}

/** The replay's address for a series, at the month asked for if it can be replayed; null with nothing to replay. */
export function replayLink(file: ForecastSeriesFile, month: string | null = null) {
  const months = REPLAY_SERIES.includes(file.series.id) ? replayMonths(file) : [];
  if (!months.length) return null;
  const at = month !== null && months.includes(month) ? month : null;
  return { href: replayPath({ series: file.series.id, month: at }), month: at };
}

/** Where an address leads in a series' file, or null when the file has no month to replay. */
export function resolveReplay(place: Place, file: ForecastSeriesFile, published: EditionEntry[]) {
  const counts = stepCounts(file);
  if (!counts.length) return null;
  const months = counts.map(([month]) => month);
  const most = Math.max(...counts.map(([, count]) => count));
  const month = [place.month, DEFAULT_MONTH].find(m => m !== null && months.includes(m))
    ?? counts.filter(([, count]) => count === most).at(-1)![0];
  const steps = replaySteps(file, published, month);
  const at = Math.max(0, month === place.month ? steps.findIndex(s => s.edition.edition === place.step) : 0);
  // What happened can be asked for only once every step has been seen; an edition added since hides it again.
  return { months, month, steps, at, revealed: place.revealed && at === steps.length - 1 };
}
