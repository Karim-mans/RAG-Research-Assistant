// How It Works' paragraph on Compare forecasters. It reads forecasters.json, as the links to the view do, so it says only
// what a visitor can see at that moment: nothing while the view is hidden, and only the prices, forecasters and notes the
// file holds.
import { offered } from "./compare";
import { wellFormed } from "./wellFormed";
import { COMPARE_PATH } from "./compareView";
import { useFile, usePublication, type Load } from "../publication";
import type { ForecastersFile } from "./types";

/** Copied by hand from their reports with an AI assistant's help, each figure checked against two of the publisher's own
 * tables and approved by the site's owner before it appeared. Every other forecaster's figures are read by a script. */
const HAND_ENTERED = new Set(["AU_REQ_BRENT", "IMF_WEO_OIL"]);

export function CompareExplained({ load: given }: { load?: Load }) {
  const published = usePublication();
  const { data } = useFile<ForecastersFile>(given ?? published.load, "forecasters.json");
  const prices = wellFormed(data) ? offered(data) : [];
  if (!prices.length) return null;
  const shown = prices.flatMap((p) => p.forecasters.filter((f) => f.editions.some((e) => e.figures.length > 0)));
  const names = (list: typeof shown) => [...new Set(list.map((f) => f.name))];
  const scripted = names(shown.filter((f) => !HAND_ENTERED.has(f.series_id)));
  const hand = names(shown.filter((f) => HAND_ENTERED.has(f.series_id)));
  const noted = shown.filter((f, i) => f.note && shown.findIndex((g) => g.name === f.name) === i);
  return (
    <p>
      <a href={COMPARE_PATH}>Compare forecasters</a>, inside the Forecast Explorer, draws one line per forecaster of what it
      expected a year’s average price of {and(prices.map((p) => p.label))} to be, with a point on the day each edition was
      published. Above the chart, the lowest, highest and the gap between them are given at a chosen date.
      {prices.some((p) => p.real) && " Once a year is over and EIA has recorded all twelve of its months, the real average is"
        + " shown with how far off each forecaster’s last forecast before the year was."}
      {noted.map((f) => ` ${f.name}: ${f.note}`).join("")}
      {scripted.length > 0 && ` The figures of ${and(scripted)} are read from the publishers’ own files by a script, with no AI.`}
      {hand.length > 0 && ` Those of ${and(hand)} were copied from their reports by hand with the help of an AI assistant, each`
        + " checked against two of the publisher’s own tables and approved before it appeared."}
      {" "}The view’s address can be shared.
    </p>
  );
}

/** "EIA, the World Bank and Australia". */
const and = (names: string[]) => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
