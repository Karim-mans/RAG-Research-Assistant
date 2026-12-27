// The way into Compare forecasters from another page. Like the page itself it is there only once two forecasters that count
// have figures for a price, so it never leads to a page with nothing to compare; without the file it is not there either.
import { offered } from "./compare";
import { compareAddress, COMPARE_PATH } from "./compareView";
import type { ForecastersFile } from "./types";

/** `file` is forecasters.json as the page read it: undefined while it loads or when it is not published. With `price`, the
 * link opens on that price and is there only while it is offered; without, it names every price offered. */
export function CompareLink({ file: data, price, className = "open-replay" }:
  { file?: ForecastersFile | null; price?: string; className?: string }) {
  const all = data?.format === "forecaster-figures/1" && Array.isArray(data.prices) ? offered(data) : [];
  const prices = price ? all.filter((p) => p.id === price) : all;
  if (!prices.length) return null;
  const names = prices.map((p) => p.label);
  const list = names.length < 2 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  const href = price ? compareAddress({ price, year: null, hidden: [] }) : COMPARE_PATH;
  return <a className={className} href={href}>Compare forecasters of {list}</a>;
}
