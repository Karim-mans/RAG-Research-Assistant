import type { Figure } from "../types";
import type { EditionEntry, ForecastSeriesFile } from "./types";

export function readView() {
  const params = new URLSearchParams(location.search);
  return {
    series: params.get("series"),
    edition: params.get("edition"),
    from: params.get("from"),
    to: params.get("to"),
    overlays: params.get("overlays")?.split(",") ?? [],
    point: params.get("point"),
    outcome: params.get("outcome"),
    revealed: params.get("reveal") === "1",
    first: params.get("basis") === "first",
  };
}

type View = ReturnType<typeof readView>;

// Resolve saved names only after the series file arrives. A series can skip an edition or a month.
export function resolveView(view: View, file: ForecastSeriesFile, stops: EditionEntry[]) {
  const years = [...new Set(file.editions.flatMap(e => e.values.map(v => v.period.slice(0, 4))))].sort();
  const stop = stops.find(e => e.edition === view.edition)?.edition ?? file.updated.edition;
  const edition = file.editions.find(e => e.edition === stop);
  let from = view.from && years.includes(view.from) ? view.from : years[0];
  let to = view.to && years.includes(view.to) ? view.to : years[years.length - 1];
  if (from > to) [from, to] = [years[0], years[years.length - 1]];
  const earlier = file.editions.filter(e => edition && e.edition < edition.edition);
  const overlays = earlier.map(e => e.edition).filter(id => view.overlays.includes(id));
  const month = view.point;
  const point = month && month >= `${from}-01` && month <= `${to}-12` && file.editions.some(e =>
    (e === edition || (overlays.includes(e.edition) && (!e.history_through || month >= e.history_through))) &&
    e.values.some(v => v.period === month)
  ) ? month : null;
  return {
    years,
    view: { ...view, series: file.series.id, edition: stop, overlays, from, to, point },
  };
}

/** The Explorer's address for the change two checked figures show: the newer edition over the older, at their month.
 * A forecast whose month was recorded in a later edition than the next opens its own edition instead, with what
 * happened revealed and the outcome's edition named, so the page offers that comparison first. */
export function changePath([older, newer]: Figure[]) {
  const month = older.target_period;
  const year = month.slice(0, 4);
  const view = { from: year, to: year, point: month };
  return "/forecasts?" + new URLSearchParams(
    older.kind === "forecast" && newer.kind === "history" && !isNextMonth(older.edition, newer.edition)
      ? { series: older.series_id, edition: older.edition, ...view, reveal: "1", outcome: newer.edition }
      : { series: older.series_id, edition: newer.edition, overlays: older.edition, ...view });
}

/** The Explorer's address for one edition of a series over a range of years, with a month picked and an
 * earlier edition drawn behind it if there is one. */
export function editionPath({ series, edition, from, to, point, overlay }: {
  series: string; edition: string; from: string; to: string; point: string | null; overlay?: string;
}) {
  return "/forecasts?" + new URLSearchParams({
    series, edition, from, to, ...(point ? { point } : {}), ...(overlay ? { overlays: overlay } : {}) });
}

const monthNumber = (month: string) => Number(month.slice(0, 4)) * 12 + Number(month.slice(5));
const isNextMonth = (older: string, newer: string) => monthNumber(newer) - monthNumber(older) === 1;

export function viewAddress(view: View) {
  const url = new URL(location.href);
  const fields = {
    series: view.series, edition: view.edition, overlays: view.overlays.join(","),
    from: view.from, to: view.to, point: view.point,
    reveal: view.revealed ? "1" : null, basis: view.first && view.revealed ? "first" : null,
    outcome: view.revealed ? view.outcome : null,
  };
  for (const [key, value] of Object.entries(fields)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  return url.href;
}
