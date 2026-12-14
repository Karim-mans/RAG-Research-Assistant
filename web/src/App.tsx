import { useState, type FormEvent } from "react";
import { askQuestion, followRun } from "./api";
import { AnswerView } from "./AnswerView";
import { Feedback } from "./Feedback";
import { ShareLink } from "./ShareLink";
import { Steps } from "./Steps";
import type { Answer, RunEvent, Step } from "./types";
import { SiteFooter } from "./SiteFooter";
import { HowItWorks, WorkedExample } from "./Explainer";

const UNREACHABLE = "The assistant could not be reached. Please try again.";

export function App({ retryMs }: { retryMs?: number }) {
  const [question, setQuestion] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [steps, setSteps] = useState<Step[]>([]);
  // The verified answer, which grows a claim at a time as the stream delivers it.
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [notice, setNotice] = useState<{ role: "status" | "alert"; message: string; capped?: boolean } | null>(null);
  // The ID of a run whose cited answer has finished arriving, so it can be shared; null until its end event.
  const [shareId, setShareId] = useState<string | null>(null);
  // The ID of a finished run that can take feedback: an answer, a refusal or a citation failure, not a declined or
  // out-of-scope question.
  const [feedbackId, setFeedbackId] = useState<string | null>(null);
  // The worked example makes room for the visitor's own answer once they ask.
  const [asked, setAsked] = useState(false);

  function show(id: string, event: RunEvent) {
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
    } else {
      // Only a cited answer is shared; a refusal or a declined question has no link.
      if (event.data.kind === "answer") setShareId(id);
      if (event.data.kind !== "declined" && event.data.kind !== "out_of_scope") setFeedbackId(id);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setWaiting(true);
    setAsked(true);
    setSteps([]);
    setAnswer(null);
    setNotice(null);
    setShareId(null);
    setFeedbackId(null);
    try {
      const asked = await askQuestion(question);
      if (asked.status !== "asked") {
        const capped = asked.status === "capped";
        setNotice({ role: asked.status === "failed" ? "alert" : "status", message: asked.message, capped });
      } else if (!(await followRun(asked.id, (event) => show(asked.id, event), retryMs))) {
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
      <p className="stored">Your question, its answer and any feedback are kept for 90 days with an anonymised visitor ID, then only as counts.</p>
      {waiting && !answer && <p className="waiting">The answer appears once its quotes have been checked. This takes about a minute.</p>}
      {steps.length > 0 && <Steps steps={steps} />}
      {notice && (
        <p role={notice.role} className="notice">
          {notice.message}
          {/* Shared answers stay open to a capped visitor. */}
          {notice.capped && <> <a href="/answers">Browse shared answers</a></>}
        </p>
      )}
      {answer && (
        <div className="answers">
          <div>
            <AnswerView answer={answer} />
            {shareId && <ShareLink id={shareId} />}
          </div>
          {feedbackId && <Feedback key={feedbackId} askId={feedbackId} retryMs={retryMs} />}
        </div>
      )}
      {!asked && <WorkedExample />}
      <HowItWorks />
      <SiteFooter />
    </main>
  );
}
