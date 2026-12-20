// What official publishers put out since the last good nightly run, from the ready-made news.json
// (scripts/daily/news.py decides what is new, revised or only collected late).
import { dayName } from "../chart/model";
import { useFeed } from "../latest/LatestPage";
import { SectionDate } from "../SectionDate";
import "./news.css";

type Item = {
  source_id: string; publisher: string; title: string; url: string; published_on: string;
  class: "new" | "revised" | "collected_late"; collected_on: string;
};
type NewsFile = { built_at: string; new: Item[]; recent: Item[] };

/** The same list on Home and on every topic page: items carry no topic yet. A page's own choice of items belongs here,
 * before the split into new and recent is shown, so that a topic with nothing new falls back to its own recent items. */
export function News() {
  const feed = useFeed<NewsFile>("news.json", "news/1", "new", "built_at");
  // An older publication has no such file, and the list takes no room until it is there.
  if (feed === "loading" || feed === "missing") return null;
  return (
    <section className="news" aria-labelledby="news-heading">
      <h2 id="news-heading">News from official publishers</h2>
      {/* No alert or status role: those belong to the page's own figures, which can fail at the same time. */}
      {feed === "failed" ? <p>Could not load the news. Please try again later.</p> : <List {...feed.data} />}
    </section>
  );
}

function List({ new: fresh, recent, built_at }: NewsFile) {
  const items = fresh.length ? fresh : recent;
  return (
    <>
      <SectionDate section="news" built={fresh.length ? built_at : null} />
      <p>Official releases on every subject this site follows.{" "}
        {fresh.length > 0 && "Published or revised since the previous successful update."}</p>
      {!fresh.length && <p>{recent.length
        ? "Nothing new was found in the last update. The most recent items:" : "No news has been collected yet."}</p>}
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
