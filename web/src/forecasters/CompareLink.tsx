// The way into Compare forecasters from another page. Like the page itself it is there only once two forecasters that count
// have figures for a price, so it never leads to a page with nothing to compare; without the file it is not there either.
import { offered } from "./compare";
import { COMPARE_PATH } from "./compareView";
import type { ForecastersFile } from "./types";

/** `file` is forecasters.json as the page read it: undefined while it loads or when it is not published. */
export function CompareLink({ file: data }: { file?: ForecastersFile | null }) {
  const prices = data?.format === "forecaster-figures/1" && Array.isArray(data.prices) ? offered(data) : [];
  if (!prices.length) return null;
  const names = prices.map((p) => p.label);
  const list = names.length < 2 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  return <a className="open-replay" href={COMPARE_PATH}>Compare forecasters of {list}</a>;
}
