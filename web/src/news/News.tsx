// What official publishers put out since the last good nightly run, from the ready-made news.json
// (scripts/daily/news.py decides what is new, revised or only collected late).
import { dayName } from "../chart/model";
import { notShown } from "../forecast/notices";
import { Part } from "../Part";
import { useFeed } from "../publication";
import { SectionDate } from "../SectionDate";
import "./news.css";

type Item = {
  source_id: string; publisher: string; title: string; url: string; published_on: string;
  class: "new" | "revised" | "collected_late"; collected_on: string;
  /** Only in a file with `labels`. */
  topics?: string[]; region?: string;
  /** Only in a file with `economy_topics`. */
  economy_topics?: string[];
};
/** `labels` says that each item has its topics and region (scripts/sources/news_labels.py), and `economy_topics` that it
 * has its topics among inflation and interest rates (scripts/sources/economy_news.py); without them no page can pick its
 * own. `withheld` names the publishers whose items were left out because a data series was taken off the site. */
type NewsFile = {
  built_at: string; new: Item[]; recent: Item[]; labels?: boolean; economy_topics?: boolean; withheld?: string[];
};
/** An Economy page's topic: its name in the news file, and in words. An energy topic page gives its topic as a string. */
export type NewsTopic = { id: "inflation" | "interest_rates"; name: string };

const REGIONS: Record<string, string> = { us: "US", uk: "UK", global: "Global" };
/** What a quiet night shows. A file with topics holds this many of each besides the newest of all. */
const RECENT = 10;

const FIELDS = ["source_id", "publisher", "title", "url", "published_on", "class", "collected_on"] as const;
// dayName shows other text as "Invalid Date", or as a day of some other year.
const isDay = (day: string) => /^\d{4}-\d\d-\d\d$/.test(day) && !Number.isNaN(Date.parse(`${day}T12:00:00Z`));
const isItem = (item: Item | null) =>
  FIELDS.every(field => typeof item?.[field] === "string") && isDay(item!.published_on) && isDay(item!.collected_on);
const isLabelled = (item: Item) => Array.isArray(item.topics) && Object.hasOwn(REGIONS, String(item.region));
const hasTopics = (item: Item) => Array.isArray(item.economy_topics) && item.economy_topics.every(t => typeof t === "string");
/** Whether both lists are as the format says: one broken item would take the whole section down. */
const isReadable = (file: NewsFile) => [file.new, file.recent].every(list =>
  Array.isArray(list) && list.every(isItem) && (!file.labels || list.every(isLabelled))
  && (!file.economy_topics || list.every(hasTopics)));
/** The topic a page can pick its items by in this file: none while the file lacks that kind of topic. */
const usable = (file: NewsFile, topic?: string | NewsTopic) =>
  typeof topic === "string" ? (file.labels ? topic : undefined) : (file.economy_topics ? topic : undefined);

/** Home lists every item, an energy topic page those on its topic and an Economy page those on its own. While the file
 * has no such topics every page has the same list. */
export function News({ topic }: { topic?: string | NewsTopic }) {
  return <Part name="The news from official publishers"><OfficialNews topic={topic} /></Part>;
}

function OfficialNews({ topic }: { topic?: string | NewsTopic }) {
  const feed = useFeed<NewsFile>("news.json", "news/1", "new", "built_at");
  // An older publication has no such file, and the list takes no room until it is there.
  if (feed === "loading" || feed === "missing") return null;
  return (
    <section className="news" aria-labelledby="news-heading">
      <h2 id="news-heading">News from official publishers</h2>
      {/* No alert or status role: those belong to the page's own figures, which can fail at the same time. */}
      {feed === "failed" || !isReadable(feed.data)
        ? <p>Could not load the news. Please try again later.</p>
        : <List file={feed.data} topic={usable(feed.data, topic)} />}
    </section>
  );
}

function List({ file, topic }: { file: NewsFile; topic?: string | NewsTopic }) {
  const { built_at, withheld } = file;
  const has = (item: Item) => typeof topic === "string" ? item.topics!.includes(topic) : item.economy_topics!.includes(topic!.id);
  const [fresh, listed] = [file.new, file.recent].map(list => topic ? list.filter(has) : list);
  const recent = listed.slice(0, RECENT);
  const about = topic ? ` about ${typeof topic === "string" ? topic : topic.name}` : "";
  const items = fresh.length ? fresh : recent;
  return (
    <>
      <SectionDate section="news" built={fresh.length ? built_at : null} hidden={Boolean(withheld) && !fresh.length} />
      <p>Official releases{about || " on every subject this site follows"}.{" "}
        {fresh.length > 0 && "Published or revised since the previous successful update of each source."}</p>
      {withheld && <p>{notShown(`News from ${withheld.join(", ")}`)}</p>}
      {!fresh.length && !withheld && <p>{recent.length
        ? `Nothing new${about} was found in the last update. The most recent items:` : `No news${about} has been collected yet.`}</p>}
      {/* What was left out may have been new, so this claims nothing about the last update. */}
      {!fresh.length && withheld && recent.length > 0 && <p>The most recent items from other publishers:</p>}
      <ul>
        {items.map((item) => (
          <li key={item.url}>
            <div className="stamp">
              {item.class === "revised" && <><strong>Revised</strong>{" "}</>}
              {file.labels && `${REGIONS[item.region!]} · `}{item.publisher} · Published {dayName(item.published_on)}
              {item.class === "revised" && ` · New text found ${dayName(item.collected_on)}`}
            </div>
            <a href={item.url}>{item.title} ↗</a>
          </li>
        ))}
      </ul>
    </>
  );
}
