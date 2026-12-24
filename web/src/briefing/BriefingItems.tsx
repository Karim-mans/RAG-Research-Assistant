// A briefing's items: what is new and why it matters, its labels and day, and the quotes and links each rests on.
import { useState, type FormEvent } from "react";
import { dayName } from "../chart/model";
import { handOver, MAY_BE_SHARED } from "../home/AskBox";
import { Part } from "../Part";
import { REGIONS, sourcesOf, topicName, type Briefing, type DocumentCopy, type Item } from "./briefing";
import "./briefing.css";

/** What every page with a briefing says of it. */
export function AboutBriefing() {
  return (
    <p className="about-briefing">
      Written by AI from checked sources: every sentence was checked against the quotes it rests on, shown with it.
      Not financial advice.
    </p>
  );
}

/** `open` shows each item's sources at once, as a briefing's own page does; elsewhere they open on request. `followUp`
 * off leaves out the follow-up question, for a trial on the dashboard that no visitor reads. */
export function BriefingItems({ briefing, items, open = false, leave, followUp = true }: {
  briefing: Briefing; items: Item[]; open?: boolean; leave?: (path: string) => void; followUp?: boolean;
}) {
  return (
    <ol className="briefing-items">
      {items.map(item => (
        <li key={item.id}>
          <Part name="This item"><BriefingItem briefing={briefing} item={item} open={open} leave={leave} followUp={followUp} /></Part>
        </li>
      ))}
    </ol>
  );
}

function BriefingItem({ briefing, item, open, leave, followUp }: {
  briefing: Briefing; item: Item; open: boolean; leave?: (path: string) => void; followUp: boolean;
}) {
  const labels = [...item.topics.map(topicName), REGIONS[item.region] ?? item.region].join(" · ");
  // Switched off: the notice in the item's place, with nothing to quote or follow up (scripts/briefing/published.py).
  if (item.withheld) return (
    <article aria-label={`${labels}: not shown at present`}>
      <p className="stamp">{labels}{item.day && ` · ${dayName(item.day)}`}</p>
      <p className="briefing-notice">{item.withheld}</p>
    </article>
  );
  const { citations, figures } = sourcesOf(item);
  return (
    <article aria-label={`${labels}: ${item.sentences[0]?.text ?? ""}`}>
      <p className="stamp">{labels}{item.day && ` · ${dayName(item.day)}`}</p>
      <p>{item.sentences.map(sentence => sentence.text).join(" ")}</p>
      <details open={open}>
        <summary>Sources and quotes</summary>
        <ul className="briefing-sources">
          {citations.map((citation, n) => {
            const copy = citation.document ? briefing.documents[citation.document] : undefined;
            const title = copy?.title ?? citation.title ?? "Original document";
            const url = copy?.url ?? citation.url;
            const day = copy?.published_on ?? citation.date;
            return (
              <li key={n}>
                {copy && <><span className="publisher">{copy.publisher}</span>{" · "}</>}
                {url ? <a href={url} target="_blank" rel="noopener noreferrer">{title}</a> : title}
                {day && <span className="date"> · {dayName(day.slice(0, 10))}</span>}
                <blockquote>“{citation.quote}”</blockquote>
                {copy?.reporting && <OutletCredit copy={copy} />}
              </li>
            );
          })}
          {figures.map(id => <li key={id}><span className="publisher">Checked figure</span>{" · "}{item.figures[id]}</li>)}
        </ul>
      </details>
      {followUp && <FollowUp item={item} leave={leave} />}
    </article>
  );
}

/** What a news outlet's document is, and the credit its licence asks for: authors, licence and that we changed it. */
function OutletCredit({ copy }: { copy: DocumentCopy }) {
  return (
    <p className="outlet-credit">
      {copy.reporting === "roundup" ? "News roundup: second-hand, from other outlets’ reports."
        : copy.reporting === "relayed" ? `News report, second-hand: first reported by ${copy.credits?.join(", ")}.`
        : `News report, not an official source.${copy.credits?.length ? ` It also credits ${copy.credits.join(", ")}.` : ""}`}
      {copy.byline && ` By ${copy.byline}.`}
      {copy.licence && <>{" "}Text licensed under <a href={copy.licence_url} target="_blank" rel="noopener noreferrer">{copy.licence}</a>;
        summarised here by AI, with quotes unchanged.</>}
    </p>
  );
}

/** A follow-up opens in the Research Assistant, which answers it with its own checked quotes. */
function FollowUp({ item, leave }: { item: Item; leave?: (path: string) => void }) {
  const [asking, setAsking] = useState(false);
  const [question, setQuestion] = useState(`About “${item.sentences[0]?.text ?? ""}”: `);
  const field = `follow-up-${item.id}`;
  if (!asking) return <button type="button" className="follow-up" onClick={() => setAsking(true)}>Ask a follow-up question</button>;
  function submit(event: FormEvent) {
    event.preventDefault();
    handOver(question, leave);
  }
  return (
    <form className="follow-up" onSubmit={submit}>
      <label htmlFor={field}>Your follow-up question</label>
      <textarea id={field} aria-describedby={`${field}-shared`} rows={3} value={question}
        onChange={(e) => setQuestion(e.target.value)} />
      <p id={`${field}-shared`} className="may-be-shared">{MAY_BE_SHARED}</p>
      <button type="submit" disabled={!question.trim()}>Ask in the Research Assistant</button>
    </form>
  );
}
