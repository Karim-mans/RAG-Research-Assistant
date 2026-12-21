// What the two Economy pages (Inflation, Interest rates) share: how a missing series is explained, where a forecast was
// read, the link to the Bank of England's own report, whose forecasts this site does not show, and links to the energy
// pages whose forecasts bear on prices and rates.
import { useEffect, useState } from "react";
import { notShown, type SeriesNotice } from "../forecast/notices";
import type { ForecastTarget } from "../inflation/types";
import { usePublication } from "../publication";
import { TOPICS } from "../topic/topics";

export const BANK_REPORT = "https://www.bankofengland.co.uk/monetary-policy-report/monetary-policy-report";

/** In place of a series without data: that it was taken off the site, or else that it is yet to be collected. */
export function Absent({ id, notices, children }: { id: string; notices: SeriesNotice[]; children: string }) {
  const notice = notices.find((n) => n.id === id);
  return notice?.shown === false ? <p role="status">{notShown(notice.label)}</p> : <p>{children}</p>;
}

/** "rows 12, 14, 10": the average's, the lowest's and the highest's, in the table's order. */
export function rowsRead({ average, lowest, highest }: ForecastTarget) {
  const rows = [average, lowest, highest].flatMap((figure) => figure ? [figure.read_from.replace("row ", "")] : []);
  return `row${rows.length === 1 ? "" : "s"} ${rows.join(", ")}`;
}

/** Energy prices feed into inflation, and so into interest rates. */
const RELATED = [
  { path: "/oil", about: "Brent and WTI crude oil prices, and EIA’s forecast of them" },
  { path: "/gas", about: "US natural gas prices and storage, and EIA’s forecast of them" },
];

/** The energy pages need the Explorer's files: while the publication has none, the section takes no room. */
export function RelatedForecasts() {
  const { has } = usePublication();
  const [shown, setShown] = useState(false);
  useEffect(() => {
    let current = true;
    has("index.json").catch(() => false).then((found) => current && setShown(found));
    return () => { current = false; };
  }, [has]);
  if (!shown) return null;
  return (
    <section className="topic-chart related" aria-labelledby="related-heading">
      <h2 id="related-heading">Related energy forecasts</h2>
      <ul>
        {RELATED.map(({ path, about }) => (
          <li key={path}><a href={path}>{TOPICS[path].title}</a>: {about}.</li>
        ))}
      </ul>
    </section>
  );
}
