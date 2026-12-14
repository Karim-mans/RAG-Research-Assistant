import { useState, type FormEvent } from "react";
import { askQuestion, type Outcome } from "./api";
import { AnswerView } from "./AnswerView";
import { SiteFooter } from "./SiteFooter";

export function App({ pollMs }: { pollMs?: number }) {
  const [question, setQuestion] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setWaiting(true);
    setOutcome(null);
    try {
      setOutcome(await askQuestion(question, pollMs));
    } catch {
      setOutcome({ status: "failed", message: "The assistant could not be reached. Please try again." });
    } finally {
      setWaiting(false);
    }
  }

  return (
    <main>
      <h1>Energy and economics research assistant</h1>
      <p className="intro">Ask about energy and economic releases from EIA, BLS, ONS, the Federal Reserve and Ofgem. Every claim cites its source.</p>
      <form onSubmit={submit}>
        <label htmlFor="question">Your question</label>
        <textarea id="question" rows={3} value={question} onChange={(e) => setQuestion(e.target.value)} />
        <button type="submit" disabled={waiting || !question.trim()}>
          {waiting ? "Answering…" : "Ask"}
        </button>
      </form>
      {waiting && <p className="waiting">Searching the archive and checking quotes. This takes about a minute.</p>}
      {outcome?.status === "busy" && <p role="status" className="notice">{outcome.message}</p>}
      {outcome?.status === "failed" && <p role="alert" className="notice">{outcome.message}</p>}
      {outcome?.status === "finished" && <AnswerView answer={outcome.answer} />}
      <SiteFooter />
    </main>
  );
}
