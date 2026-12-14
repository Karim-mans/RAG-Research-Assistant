import { useState, type FormEvent } from "react";
import { askQuestion, followRun } from "./api";
import { AnswerView } from "./AnswerView";
import { Steps } from "./Steps";
import type { Answer, RunEvent, Step } from "./types";
import { SiteFooter } from "./SiteFooter";

const UNREACHABLE = "The assistant could not be reached. Please try again.";

export function App({ retryMs }: { retryMs?: number }) {
  const [question, setQuestion] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [steps, setSteps] = useState<Step[]>([]);
  // The verified answer, which grows a claim at a time as the stream delivers it.
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [notice, setNotice] = useState<{ role: "status" | "alert"; message: string } | null>(null);

  function show(event: RunEvent) {
    if (event.event === "progress") {
      // A reconnected stream replays the run from its start step.
      if (event.data.step === "start") setAnswer(null);
      setSteps((shown) => (event.data.step === "start" ? [event.data] : [...shown, event.data]));
    } else if (event.event === "answer") {
      setSteps([]);
      setAnswer(event.data);
    } else if (event.event === "claim") {
      const claim = event.data;
      setAnswer((shown) => shown && { ...shown, claims: [...shown.claims, claim] });
    } else if (event.data.status === "failed") {
      setNotice({ role: "alert", message: event.data.message });
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setWaiting(true);
    setSteps([]);
    setAnswer(null);
    setNotice(null);
    try {
      const asked = await askQuestion(question);
      if (asked.status !== "asked") {
        setNotice({ role: asked.status === "busy" ? "status" : "alert", message: asked.message });
      } else if (!(await followRun(asked.id, show, retryMs))) {
        setNotice({ role: "alert", message: UNREACHABLE });
      }
    } catch {
      setNotice({ role: "alert", message: UNREACHABLE });
    } finally {
      setSteps([]);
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
      {waiting && !answer && <p className="waiting">The answer appears once its quotes have been checked. This takes about a minute.</p>}
      {steps.length > 0 && <Steps steps={steps} />}
      {notice && <p role={notice.role} className="notice">{notice.message}</p>}
      {answer && <AnswerView answer={answer} />}
      <SiteFooter />
    </main>
  );
}
