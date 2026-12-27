// What the topic pages and Home's headline read of a series: its newest outlook and, where it has them, its daily or weekly
// values with their credit.
import { isOff, notShown, readNotices, type SeriesNotice } from "../forecast/notices";
import type { ForecastIndex, ForecastSeriesFile, ObservationFile, SeriesEdition } from "../forecast/types";
import { known } from "../known";
import type { Load } from "../publication";

/** Daily or weekly values with the credit they are shown under. */
export type Recent = { file: ObservationFile; credit: string };

/** A series with the newest edition that holds it. */
export type Outlook = { file: ForecastSeriesFile; edition: SeriesEdition };

/** The same with its daily or weekly values if there are any, and otherwise why a chart that should have them does not. */
export type Shown = Outlook & { recent: Recent | null; withoutRecent?: string };

/** What the page shows, the names of its series that were taken off the site, and the day the files were built. */
export type Read = { shown: Shown[]; off: string[]; built: string | null };

/** Whether a file has what the chart reads, so that a damaged one costs the page its daily line and nothing else. */
function isDrawable(file: ObservationFile | null): file is ObservationFile {
  return Boolean(file?.series?.frequency) && Array.isArray(file?.values) && file.values.length > 0
    && file.values.every((v) => typeof v?.date === "string" && typeof v.value === "number");
}

/** None without a credit: the values are never shown uncredited. */
async function readRecent(notice: SeriesNotice | undefined, load: Load): Promise<Recent | null> {
  if (!notice?.shown || !notice.credit) return null;
  const file = await load(`${notice.id}.json`).catch(() => null) as ObservationFile | null;
  return isDrawable(file) ? { file, credit: notice.credit } : null;
}

/** Why a chart that should have daily or weekly values has none: a line that is missing without a word looks like a fault. */
function missingRecent({ label, shown, credit }: SeriesNotice) {
  if (!shown) return notShown(label);
  return `${label}: ${credit ? "not available at the moment" : "not collected yet"}, so this chart has monthly values only.`;
}

/** A series and its newest edition, or null when its file is missing or names another series. */
export async function readOutlook(id: string, index: ForecastIndex, load: Load): Promise<Outlook | null> {
  const entry = index.series.find((s) => s.id === id);
  if (!entry) return null;
  const file = await load(entry.file).catch(() => null) as ForecastSeriesFile | null;
  const edition = file?.series.id === id ? file.editions.find((e) => e.edition === file.updated.edition) : undefined;
  if (file) known(file.series.label);
  return file && edition ? { file, edition } : null;
}

/** The series ids given, in their order. One whose file is missing is left out; without the index there are none. */
export async function readSeries(ids: string[], load: Load): Promise<Read> {
  const [index, notices] = await Promise.all([load("index.json") as Promise<ForecastIndex>, readNotices(load)]);
  const readOne = async (id: string) => {
    if (isOff(notices, id)) return [];
    const notice = notices.find((n) => n.explorer_series === id);
    const [outlook, recent] = await Promise.all([readOutlook(id, index, load), readRecent(notice, load)]);
    return outlook ? [{ ...outlook, recent, withoutRecent: notice && !recent ? missingRecent(notice) : undefined }] : [];
  };
  // A damaged file costs the page its own series, like one that is missing.
  const read = await Promise.all(ids.map((id) => readOne(id).catch(() => [])));
  return { shown: read.flat(), off: notices.filter((n) => ids.includes(n.id) && !n.shown).map((n) => n.label),
    built: index.built_at };
}
