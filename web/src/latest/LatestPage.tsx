import { useState } from "react";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { useInvestigations, type Investigations } from "../forecast/investigations";
import { asChartEdition, unitFormat } from "../forecast/display";
import type { Value, YearlyChange } from "../forecast/types";
import { SectionDate, useWasRead } from "../SectionDate";
import { useFeed } from "../publication";
import { Explanation } from "./Explanation";
import "./latest.css";

type Line = { edition: string; history_through: string | null; points: Value[] };
type ShownCell = { released_on: string; file_name: string; sheet: string; cell: string; value: number };
type Investigation = Pick<YearlyChange, "from_edition" | "to_edition"> & {
  series_id: string; target_period: string; kind: string;
  // The figures the card was built from; absent from older card files.
  expected_cutoff?: string; expected_cells?: ShownCell[];
};
export type Card = YearlyChange & {
  id: string; headline: string; released_on: string; unit: string; new_today: boolean;
  yearly_rule?: "mean" | "sum" | "december";
  /** The series this card shares its place with, and that one's own move in the same year. */
  pair?: { series_id: string; percent: number; headline: string };
  chart: [Line, Line]; explorer: string; explanation_ref: string | null; investigation?: Investigation | null;
};
/** `withheld` names the series whose cards were left out because the series was taken off the site. */
type Cards = { built_at: string; cards: Card[]; withheld?: string[] };
type Document = { title: string; published_on: string | null; url: string; summary: string | null };
/** `withheld` names the publishers whose documents were left out for the same reason. */
type Documents = { withheld?: string[]; collected_on: string; publishers: {
  id: string; publisher: string; credit: string; documents: Document[];
}[] };

/** The number cards, biggest change first. Home shows the first few of the same feed. */
export const useCards = () => useFeed<Cards>("cards.json", "steo-cards/1", "cards", "built_at");

// The headline's figure is yearly; the chart's points are months. Say so, or 400 beside 4,525 reads as an error.
const RULES = { mean: "The yearly average is their mean.", sum: "The yearly total adds them up.",
  december: "The December level is the last month." };
export function caption(card: Card) {
  return `Monthly values in ${card.unit}, January to December ${card.year}.` +
    (card.yearly_rule ? " " + RULES[card.yearly_rule] : "");
}

const PARTS = { revision: "revision", realisation: "months now recorded", correction: "correction" };

/** How a change divides between revised forecasts, months that became history and corrected history; shown only where
 * at least two of them are big enough to show. */
export function Split({ card }: { card: Card }) {
  const { format } = unitFormat(card.unit);
  const shown = (Object.keys(PARTS) as (keyof typeof PARTS)[])
    .map(kind => ({ kind, size: format(Math.abs(card.parts[kind])), sign: card.parts[kind] < 0 ? "−" : "+" }))
    .filter(part => part.size !== format(0));
  if (shown.length < 2) return null;
  const line = shown.map(part => `${PARTS[part.kind]} ${part.sign}${part.size}`).join(", ");
  return <p className="chart-caption">{line[0].toUpperCase() + line.slice(1)}</p>;
}

/** The move of the series that shares the card's place: Brent and WTI take one place a year. */
export function Pair({ card }: { card: Card }) {
  return card.pair ? <p className="chart-caption">In the same outlook: {card.pair.headline}.</p> : null;
}

/** The card's year in its two editions, with one of them in focus: by default the newer, the older drawn behind it. */
export function CardChart({ card, focus = 1, height = 182, point, onSelect }: {
  card: Card; focus?: 0 | 1; height?: number; point: string | null; onSelect: (month: string) => void;
}) {
  const units = unitFormat(card.unit);
  return <ForecastChart height={height} editions={card.chart.map(line => asChartEdition({ ...line, values: line.points }))}
    focus={focus} overlays={focus ? [0] : []} showOutcome={false}
    range={{ from: card.year + "-01", through: card.year + "-12" }}
    unit={card.headline + ", " + card.unit} selected={point} onSelect={onSelect} format={units.format} axis={units.axis} />;
}

/** The way into the Explorer: the card's comparison at the month picked on the card, else the month it explains. */
export function CardLinks({ card, point }: { card: Card; point: string | null }) {
  const month = point ?? card.investigation?.target_period;
  const path = card.explorer.startsWith("/forecasts?") ? card.explorer : "/forecasts";
  const separator = path.includes("?") ? "&" : "?";
  return (
    <div className="card-links">
      <a href={month ? path + separator + "point=" + month : path}>Explore this change →</a>
    </div>
  );
}

export function Move({ card, investigations, fresh }: { card: Card; investigations: Investigations; fresh: boolean }) {
  const [point, select] = useState<string | null>(null);
  const units = unitFormat(card.unit);
  return (
    <article className="move" aria-label={card.headline}>
      <div className="stamp">{fresh && <strong>New today</strong>}
        {monthName(card.to_edition)} outlook · Released {dayName(card.released_on)}</div>
      <h3>{card.headline}</h3>
      <div className="change-values">
        <span>{units.format(card.from_value)}</span> → <b>{units.format(card.to_value)}</b>
        {units.priceUnit && <small>{units.priceUnit}</small>}
      </div>
      <Split card={card} />
      <Pair card={card} />
      <CardChart card={card} point={point} onSelect={select} />
      <p className="chart-caption">{caption(card)}</p>
      <ul className="chart-key">
        <li><i />{monthName(card.from_edition, "short")}</li>
        <li><i className="current-line" />{monthName(card.to_edition, "short")}</li>
        {card.chart[1].history_through?.startsWith(card.year) && <li><i className="recorded" />History</li>}
      </ul>
      <Explanation card={card} investigations={investigations} />
      <CardLinks card={card} point={point} />
    </article>
  );
}

export function Withheld({ names = [] }: { names?: string[] }) {
  return names.length > 0 && <p role="status">Changes in these series are not shown on this site at present: {names.join(", ")}.</p>;
}

export function Status({ state, label }: { state: string; label: string }) {
  if (state === "loading") return <p role="status" className="loading">Loading {label}…</p>;
  if (state === "missing") return <p>No {label} are available for this release.</p>;
  return <p role="alert">Could not load {label}. Please try again later.</p>;
}

export function LatestPage() {
  const moves = useCards();
  const investigations = useInvestigations();
  const docs = useFeed<Documents>("documents.json", "new-documents/1", "publishers", "collected_on");
  const docsRead = useWasRead("new_documents");
  const today = new Date().toISOString().slice(0, 10);
  return (
    <main className="ledger latest">
      <header className="band">
        <h1>Latest changes</h1>
        <p>Compare EIA outlooks and read the releases added to the archive overnight.</p>
      </header>
      <div className="chart-page">
        <div className="jump"><a href="#moves">Forecast changes</a><a href="#documents">New documents</a></div>
        <section id="moves">
          <h2>Forecast changes</h2>
          {typeof moves === "string" ? <Status state={moves} label="forecast changes" /> : <>
            <SectionDate section="forecast_changes" built={moves.data.built_at} />
            <Withheld names={moves.data.withheld} />
            {!moves.data.cards.length ? !moves.data.withheld && <p>No annual changes above 2% in this outlook.</p> :
              <div className="move-grid">{moves.data.cards.map(card =>
                <Move key={card.id} card={card} investigations={investigations} fresh={card.new_today && moves.data.built_at.startsWith(today)} />
              )}</div>}
          </>}
        </section>
        <section id="documents">
          <h2>New documents</h2>
          {typeof docs === "string" ? <Status state={docs} label="new documents" /> : <>
            {docs.data.publishers.length > 0 && docs.data.collected_on === today &&
              <p className="stamp"><strong>New today</strong></p>}
            {/* The list is one night's arrivals, so the date of an empty one is not that of a change. */}
            <SectionDate section="new_documents" built={docs.data.publishers.length ? docs.data.collected_on : null}
              hidden={Boolean(docs.data.withheld) && !docs.data.publishers.length} />
            {docs.data.withheld && <p role="status">New documents from {docs.data.withheld.join(", ")} are not shown on this site at present.</p>}
            {!docs.data.publishers.length && !docs.data.withheld &&
              <p>{docsRead ? "No new documents in this run." : "No new documents in the last update that worked."}</p>}
            {docs.data.publishers.map(group => (
              <section className="document-publisher" key={group.id}>
                <h3>{group.publisher}</h3>
                {group.documents.map((doc, i) => (
                  <article key={i}>
                    <div className="stamp">{doc.published_on ? "Published " + dayName(doc.published_on) : "Publication date unknown"}</div>
                    <a href={doc.url}>{doc.title} ↗</a>
                    {doc.summary && <p><b>AI summary</b> · {doc.summary}</p>}
                  </article>
                ))}
                <small>{group.credit}</small>
              </section>
            ))}
          </>}
        </section>
      </div>
    </main>
  );
}
