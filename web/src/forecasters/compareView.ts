// The Compare forecasters view's address, /forecasts/compare?price=brent&year=2026&hide=WB_BRENT, so a visitor can share
// exactly what they see. `hide` names the forecasters' series whose lines are off. `date` is the summary's chosen date:
// start, 3m or 6m (summaryFigures.ts), and absent for the latest.

export interface CompareView {
  price: string | null;
  year: string | null;
  hidden: string[];
  date?: string | null;
}

export const COMPARE_PATH = "/forecasts/compare";

export function readCompareView(): CompareView {
  const params = new URLSearchParams(location.search);
  return { price: params.get("price"), year: params.get("year"), hidden: params.get("hide")?.split(",").filter(Boolean) ?? [],
    date: params.get("date") };
}

export function compareAddress({ price, year, hidden, date }: CompareView) {
  const fields = { price, year, hide: hidden.join(","), date };
  return COMPARE_PATH + "?" + new URLSearchParams(Object.entries(fields).filter((entry): entry is [string, string] => Boolean(entry[1])));
}
