// The Compare forecasters view's address, /forecasts/compare?price=brent&year=2026&hide=WB_BRENT, so a visitor can share
// exactly what they see. `hide` names the forecasters' series whose lines are off. A chosen date for the summary will be
// one more field (`date`).

export interface CompareView {
  price: string | null;
  year: string | null;
  hidden: string[];
}

export const COMPARE_PATH = "/forecasts/compare";

export function readCompareView(): CompareView {
  const params = new URLSearchParams(location.search);
  return { price: params.get("price"), year: params.get("year"), hidden: params.get("hide")?.split(",").filter(Boolean) ?? [] };
}

export function compareAddress({ price, year, hidden }: CompareView) {
  const fields = { price, year, hide: hidden.join(",") };
  return COMPARE_PATH + "?" + new URLSearchParams(Object.entries(fields).filter((entry): entry is [string, string] => Boolean(entry[1])));
}
