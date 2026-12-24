// What the site may show of each data series (series.json in a publication, written by scripts/deploy/permitted.py): its
// dated credit, or that it was taken off the site. An older publication has no such file, and then nothing is said.
import { useEffect, useState } from "react";
import type { Load } from "../publication";

export interface SeriesNotice {
  id: string;
  label: string;
  /** For a series of daily or weekly values: the outlook series whose Explorer file holds its latest observations, and
   * beside which a topic page draws its own file. */
  explorer_series: string | null;
  shown: boolean;
  download: boolean;
  /** Null when the series is not shown or has no values yet. */
  credit: string | null;
}

export async function readNotices(load: Load): Promise<SeriesNotice[]> {
  const file = await load("series.json").catch(() => null) as { series?: SeriesNotice[] } | null | undefined;
  return Array.isArray(file?.series) ? file.series.filter(Boolean) : [];
}

/** Every series' notice, or null until they are read. */
export function useNotices(load: Load): SeriesNotice[] | null {
  const [read, setRead] = useState<{ load: Load; notices: SeriesNotice[] } | null>(null);
  useEffect(() => {
    let wanted = true;
    readNotices(load).then(notices => { if (wanted) setRead({ load, notices }); });
    return () => { wanted = false; };
  }, [load]);
  return read?.load === load ? read.notices : null;
}

export const isOff = (notices: SeriesNotice[], id: string) => notices.some(n => n.id === id && !n.shown);
export const notShown = (label: string) => `${label} is not shown on this site at present.`;
