// The site's front page: the last energy briefing (once publishing is on), the newest outlook's biggest change, the
// next three, and a box to ask a question. Opening it reads ready-made files and asks whether investigations are
// available; a model runs only when a visitor asks or investigates.
import { useEffect, useState } from "react";
import { BriefingBlock, useLatestBriefing } from "../briefing/LatestBriefing";
import { useInvestigations } from "../forecast/investigations";
import { Move, Status, useCards, Withheld } from "../latest/LatestPage";
import { News } from "../news/News";
import { usePublication } from "../publication";
import { SectionDate } from "../SectionDate";
import { TOPICS } from "../topic/topics";
import { AskBox } from "./AskBox";
import { Featured } from "./Featured";
import "../chart/chart.css";
import "./home.css";

/** How long the changes wait for the briefing, in milliseconds. */
const BRIEFING_WAIT = 1000;

export function HomePage() {
  // The briefing leads the page, but its files arrive on their own. The changes are held for them a moment (their own
  // files still load meanwhile). A briefing that comes once the changes show goes below them, so it never pushes down
  // what a visitor is already reading.
  const briefing = useLatestBriefing();
  const feed = useCards();
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setWaited(true), BRIEFING_WAIT);
    return () => clearTimeout(timer);
  }, []);
  const held = briefing === null && !waited;
  const [below, setBelow] = useState(false);
  if (!below && briefing === null && waited && feed !== "loading") setBelow(true);
  return (
    <main className="ledger home">
      <header className="band">
        <h1>How energy forecasts change, and why</h1>
        <p>See what moved in the EIA’s newest Short-Term Energy Outlook, look back through earlier editions, and ask
          questions answered with cited sources.</p>
      </header>
      <div className="chart-page">
        <ForecastPages />
        {held && <Status state="loading" label="the briefing and latest changes" />}
        {!below && <BriefingBlock read={briefing} />}
        <div className="home-changes" hidden={held}>
          <Changes feed={feed} />
        </div>
        {below && <BriefingBlock read={briefing} />}
        <AskBox />
        <News />
      </div>
    </main>
  );
}

/** The topic pages and the replay. There from the start, so nothing below them moves, and gone if this version of the
 * site's data turns out to have no forecast files, which all of them need. */
function ForecastPages() {
  const { has } = usePublication();
  const [published, setPublished] = useState(true);
  useEffect(() => {
    let current = true;
    has("index.json").catch(() => false).then((found) => current && setPublished(found));
    return () => { current = false; };
  }, [has]);
  if (!published) return null;
  return (
    <nav className="forecast-pages" aria-label="Forecast pages">
      <ul>
        {Object.entries(TOPICS).map(([path, { title }]) => <li key={path}><a href={path}>{title}</a></li>)}
        <li><a href="/replay">Replay a forecast</a></li>
      </ul>
    </nav>
  );
}

function Changes({ feed }: { feed: ReturnType<typeof useCards> }) {
  const investigations = useInvestigations();
  if (typeof feed === "string") return <Status state={feed} label="forecast changes" />;
  const { data } = feed;
  const [biggest, ...others] = data.cards;
  const date = <SectionDate section="forecast_changes" built={data.built_at} />;
  if (!biggest) return (
    <>
      {date}
      {data.withheld ? <Withheld names={data.withheld} /> :
        <p>No annual changes above 2% in the newest outlook. Every edition is in the <a href="/forecasts">Forecast Explorer</a>.</p>}
    </>
  );
  const today = new Date().toISOString().slice(0, 10);
  return (
    <>
      {date}
      <Withheld names={data.withheld} />
      <Featured card={biggest} investigations={investigations} partial={Boolean(data.withheld)} />
      {others.length > 0 && (
        <section className="latest" aria-labelledby="latest-heading">
          <h2 id="latest-heading">Latest changes</h2>
          <div className="move-grid">
            {others.slice(0, 3).map((card) => (
              <Move key={card.id} card={card} investigations={investigations} fresh={card.new_today && data.built_at.startsWith(today)} />
            ))}
          </div>
          <a href="/latest">All latest changes and new documents →</a>
        </section>
      )}
    </>
  );
}
