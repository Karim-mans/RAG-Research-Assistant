// What official publishers put out since the last good nightly run, from the ready-made news.json
// (scripts/daily/news.py decides what is new, revised or only collected late).
import { dayName } from "../chart/model";
import { notShown } from "../forecast/notices";
import { useFeed } from "../publication";
import { SectionDate } from "../SectionDate";
import "./news.css";

type Item = {
  source_id: string; publisher: string; title: string; url: string; published_on: string;
  class: "new" | "revised" | "collected_late"; collected_on: string;
};
/** `withheld` names the publishers whose items were left out because a data series was taken off the site. */
type NewsFile = { built_at: string; new: Item[]; recent: Item[]; withheld?: string[] };

const FIELDS = ["source_id", "publisher", "title", "url", "published_on", "class", "collected_on"] as const;
// dayName shows other text as "Invalid Date", or as a day of some other year.
const isDay = (day: string) => /^\d{4}-\d\d-\d\d$/.test(day) && !Number.isNaN(Date.parse(`${day}T12:00:00Z`));
const isItem = (item: Item | null) =>
  FIELDS.every(field => typeof item?.[field] === "string") && isDay(item!.published_on) && isDay(item!.collected_on);
/** Whether both lists are as the format says: drawing a broken item would take the whole page down. */
const isReadable = (file: NewsFile) => [file.new, file.recent].every(list => Array.isArray(list) && list.every(isItem));

/** The same list on Home and on every topic page: items carry no topic yet. A topic's own choice of
 * items belongs here, on both lists. `recent` is the newest few of every subject, so it will then need some of each. */
export function News() {
  const feed = useFeed<NewsFile>("news.json", "news/1", "new", "built_at");
  // An older publication has no such file, and the list takes no room until it is there.
  if (feed === "loading" || feed === "missing") return null;
  return (
    <section className="news" aria-labelledby="news-heading">
      <h2 id="news-heading">News from official publishers</h2>
      {/* No alert or status role: those belong to the page's own figures, which can fail at the same time. */}
      {feed === "failed" || !isReadable(feed.data)
        ? <p>Could not load the news. Please try again later.</p> : <List {...feed.data} />}
    </section>
  );
}

function List({ new: fresh, recent, built_at, withheld }: NewsFile) {
  const items = fresh.length ? fresh : recent;
  return (
    <>
      <SectionDate section="news" built={fresh.length ? built_at : null} hidden={Boolean(withheld) && !fresh.length} />
      <p>Official releases on every subject this site follows.{" "}
        {fresh.length > 0 && "Published or revised since the previous successful update of each source."}</p>
      {withheld && <p>{notShown(`News from ${withheld.join(", ")}`)}</p>}
      {!fresh.length && !withheld && <p>{recent.length
        ? "Nothing new was found in the last update. The most recent items:" : "No news has been collected yet."}</p>}
      {/* What was left out may have been new, so this claims nothing about the last update. */}
      {!fresh.length && withheld && recent.length > 0 && <p>The most recent items from other publishers:</p>}
      <ul>
        {items.map((item) => (
          <li key={item.url}>
            <div className="stamp">
              {item.class === "revised" && <><strong>Revised</strong>{" "}</>}
              {item.publisher} · Published {dayName(item.published_on)}
              {item.class === "revised" && ` · New text found ${dayName(item.collected_on)}`}
            </div>
            <a href={item.url}>{item.title} ↗</a>
          </li>
        ))}
      </ul>
    </>
  );
}
