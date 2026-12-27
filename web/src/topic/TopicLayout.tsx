import type { ReactNode } from "react";
import type { Topic } from "./topics";
import "../chart/chart.css";
import "../forecast/explorer.css";
import "./topic.css";

/** The one order every topic page has. A part with nothing to show takes no room. */
export function TopicLayout({ topic, headline, charts, briefing, news, accuracy, related, headlines }: {
  topic: Pick<Topic, "title" | "opening" | "note">;
  /** The chart beside the page's title. */
  headline?: ReactNode;
  charts: ReactNode;
  /** The briefing's items about this topic. */
  briefing?: ReactNode;
  /** What official publishers put out. */
  news?: ReactNode;
  accuracy?: ReactNode;
  /** Links to the site's pages on related subjects. */
  related?: ReactNode;
  /** Other outlets' headlines: never the site's own checked content. */
  headlines?: ReactNode;
}) {
  return (
    <main className="ledger topic">
      <header className="band">
        <div>
          <h1>{topic.title}</h1>
          <p>{topic.opening}</p>
        </div>
        {headline}
      </header>
      <div className="chart-page">
        {topic.note && <p className="topic-note">{topic.note}</p>}
        {charts}
        {briefing}
        {news}
        {accuracy}
        {related}
        {headlines}
      </div>
    </main>
  );
}
