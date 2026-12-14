import type { Answer, Citation } from "./types";

// Headings for the runs that end without claims, so a visitor can tell a refusal from a failed check.
const NO_ANSWER: Record<Exclude<Answer["kind"], "answer">, string> = {
  refusal: "No verified answer in the archive",
  citation_failure: "The answer's quotes could not be checked, so it is not shown",
  out_of_scope: "Outside what this assistant does",
  declined: "This question was not answered",
};

export function AnswerView({ answer }: { answer: Answer }) {
  return (
    <article className="answer" aria-label="Answer">
      {answer.kind === "answer" ? (
        <ol className="claims">
          {answer.claims.map((claim, i) => (
            <li key={i}>
              <p>{claim.statement}</p>
              <ul className="citations">
                {claim.citations.map((citation, j) => (
                  <CitationLine key={j} citation={citation} />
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

function CitationLine({ citation }: { citation: Citation }) {
  const title = citation.title ?? citation.ref;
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
    </li>
  );
}
