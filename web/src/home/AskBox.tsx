// Home's question box. The question is handed to the Research Assistant's page through this tab's session storage, not
// the address: questions stay out of addresses, so out of server logs and history, and a link cannot spend one.
import { useState, type FormEvent } from "react";

const KEY = "question-from-home";

/** Stands in every form that takes a question, above its button: a cited answer goes on the public list by itself
 * (api/answer.py, `listable`), so a visitor is told before they ask. What is stored and for how long is on /privacy. */
export const MAY_BE_SHARED = "Your question and answer may appear in Shared Research. Leave out personal details.";

/** The question Home handed over, once: reading it removes it, so opening the page again asks nothing. */
export function takeQuestion() {
  try {
    const question = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    return question;
  } catch {
    return null; // Storage may be blocked: the visitor types the question on that page.
  }
}

/** Open the Research Assistant's page, which asks this question at once. Home's box and a briefing's follow-up use it. */
export function handOver(question: string, leave: (path: string) => void = (path) => window.location.assign(path)) {
  try { sessionStorage.setItem(KEY, question); } catch { /* See takeQuestion. */ }
  leave("/ask");
}

export function AskBox({ leave = (path) => window.location.assign(path) }: { leave?: (path: string) => void }) {
  const [question, setQuestion] = useState("");
  function submit(event: FormEvent) {
    event.preventDefault();
    handOver(question, leave);
  }
  return (
    <section className="ask" aria-labelledby="ask-heading">
      <h2 id="ask-heading">Ask the archive</h2>
      <p>Releases from EIA, BLS, ONS, the Federal Reserve and Ofgem. Every claim cites its source.</p>
      <form onSubmit={submit}>
        <label htmlFor="question">Your question</label>
        <textarea id="question" aria-describedby="question-shared" rows={3} value={question}
          onChange={(e) => setQuestion(e.target.value)} />
        <p id="question-shared">{MAY_BE_SHARED}</p>
        <button type="submit" disabled={!question.trim()}>Ask</button>
      </form>
    </section>
  );
}
