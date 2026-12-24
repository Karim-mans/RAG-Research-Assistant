import "./research.css";
import { useState } from "react";
import { dayName, monthName } from "./chart/model";
import { CitationViewer } from "./CitationViewer";
import { unitFormat } from "./forecast/display";
import type { Answer, Citation } from "./types";

// Headings for the runs that end without claims, so a visitor can tell a refusal from a failed check.
const NO_ANSWER: Record<Exclude<Answer["kind"], "answer">, string> = {
  refusal: "No verified answer in the archive",
  citation_failure: "The answer's quotes could not be checked, so it is not shown",
  out_of_scope: "Outside what this assistant does",
  declined: "This question was not answered",
  clarify: "One more detail is needed",
};

/** Tells a screen reader that the wait is over, which nothing visible says in words. `answer` is null until it has all
 * arrived. The element stays on the page, empty: one that appears together with its words is often not read out. */
export function AnswerStatus({ answer }: { answer: Answer | null }) {
  return (
    <p aria-live="polite" className="read-out">
      {answer && (answer.kind === "answer" ? "The answer is ready."
        : answer.kind === "clarify" ? "The assistant asks for one more detail."
        : "There is no answer this time. The page says why.")}
    </p>
  );
}

/** A checked figure as the Explorer shows it: dollars and cents for prices, a short unit for quantities. */
function figure(value: number, unit: string) {
  const { format, priceUnit } = unitFormat(unit);
  return priceUnit ? `${format(value)} ${priceUnit}` : format(value);
}

/** `askId` is the run-store ID the answer is read by, which its citations are opened with. */
export function AnswerView({ askId, answer }: { askId: string; answer: Answer }) {
  return (
    <article className="answer" aria-label="Answer">
      {answer.cutoff && <p>Using documents up to {dayName(answer.cutoff)}</p>}
      {answer.figures?.map(f => <p key={f.edition}>
        {f.name} · {monthName(f.target_period)} · {monthName(f.edition)} edition · {figure(f.value, f.unit)}{" "}
        <a className="checked-cell" href={f.url} target="_blank" rel="noopener noreferrer">{f.file_name} · {f.sheet}!{f.cell}</a>
      </p>)}
      {/* A question answered after a clarifying question shows the visitor's reply above the answer. */}
      {answer.detail_reply && <p className="asked-about">Asked about: {answer.detail_reply}</p>}
      {answer.kind === "answer" ? (
        <ol className="claims">
          {answer.claims.map((claim, i) => (
            <li key={i}>
              {claim.label && <strong>{claim.label}</strong>}
              <p>{claim.statement}</p>
              <ul className="citations">
                {claim.citations.map((citation, j) => (
                  <CitationLine key={j} askId={askId} citation={citation} />
                ))}
              </ul>
            </li>
          ))}
        </ol>
      ) : (
        <section className="no-answer">
          <h2>{NO_ANSWER[answer.kind]}</h2>
          <p>{answer.message}</p>
        </section>
      )}
      {answer.gap && (
        <aside className="gap">
          <h3>Evidence gap</h3>
          <p>{answer.gap}</p>
        </aside>
      )}
    </article>
  );
}

function CitationLine({ askId, citation }: { askId: string; citation: Citation }) {
  const [open, setOpen] = useState(false);
  // A visitor never sees a passage ref, even for a source saved without a title.
  const title = citation.title ?? "Original document";
  return (
    <li>
      <span className="publisher">{citation.publisher ?? "Unknown publisher"}</span>
      {" · "}
      {citation.url ? (
        <a href={citation.url} target="_blank" rel="noopener noreferrer">
          {title}
        </a>
      ) : (
        title
      )}
      {citation.date && <span className="date"> · {citation.date}</span>}
      <blockquote>“{citation.quote}”</blockquote>
      <button type="button" className="show-passage" onClick={() => setOpen(true)}>Show in passage</button>
      {open && <CitationViewer askId={askId} citation={citation} onClose={() => setOpen(false)} />}
    </li>
  );
}
