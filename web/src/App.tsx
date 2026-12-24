import "./research.css";
import { RecordPage } from "./RecordPage";
import { useEffect, useState, type FormEvent } from "react";
import { askQuestion, continueAsk, fetchNotice, followRun, Paused, type Asked } from "./api";
import { AnswerStatus, AnswerView } from "./AnswerView";
import { Clarify } from "./Clarify";
import { Feedback } from "./Feedback";
import { ShareLink } from "./ShareLink";
import { Steps } from "./Steps";
import type { Answer, RunEvent, Step } from "./types";
import { HowItWorks, WorkedExample } from "./Explainer";
import { MAY_BE_SHARED, takeQuestion } from "./home/AskBox";
import { usePublication } from "./publication";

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
  // The ID of the run whose answer (or clarifying question) is shown.
  const [currentId, setCurrentId] = useState<string | null>(null);

  function show(id: string, event: RunEvent) {
    if (event.event === "progress") {
      // A reconnected stream replays the run from its start step.
      if (event.data.step === "start") setAnswer(null);
      setSteps((shown) => (event.data.step === "start" ? [event.data] : [...shown, event.data]));
    } else if (event.event === "answer") {
      setSteps([]);
      setCurrentId(id);
      setAnswer(event.data);
    } else if (event.event === "claim") {
      const claim = event.data;
      setAnswer((shown) => shown && { ...shown, claims: [...shown.claims, claim] });
    } else if (event.data.status === "failed") {
      setNotice({ role: "alert", message: event.data.message });
    } else {
      // Only a cited answer is shared; a refusal or a declined question has no link, and a clarifying question
      // waits for the visitor's reply.
      if (event.data.kind === "answer") setShareId(id);
      if (!["declined", "out_of_scope", "clarify"].includes(event.data.kind)) setFeedbackId(id);
    }
  }

  // What the assistant cannot read at present, asked again when a data series goes off or on while the page is open.
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const { load } = usePublication();
  useEffect(() => {
    fetchNotice().then(setUnavailable, () => setUnavailable(null));
  }, [load]);

  // A question typed on Home is asked as soon as this page opens.
  useEffect(() => {
    const fromHome = takeQuestion();
    if (!fromHome) return;
    setQuestion(fromHome);
    void ask(fromHome);
  }, []);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!waiting) void ask(question);
  }

  async function ask(question: string) {
    setAsked(true);
    setAnswer(null);
    setShareId(null);
    setFeedbackId(null);
    await askAndFollow(() => askQuestion(question));
  }

  // A reply to the clarifying question (or none: answer without it) runs the same question again under its ID. A
  // refused reply leaves the clarifying question in place, with the reason below it.
  async function continueWith(id: string, reply: string | null) {
    await askAndFollow(() => continueAsk(id, reply), true);
  }

  // `continuing`: the clarifying question stays shown until its reply is accepted, so a refused reply can be sent again.
  async function askAndFollow(start: () => Promise<Asked>, continuing = false) {
    setWaiting(true);
    setSteps([]);
    setNotice(null);
    try {
      const asked = await start();
      if (asked.status !== "asked") {
        const capped = asked.status === "capped";
        setNotice({ role: asked.status === "failed" ? "alert" : "status", message: asked.message, capped });
        return;
      }
      if (continuing) setAnswer(null);
      if (!(await followRun(asked.id, (event) => show(asked.id, event), retryMs))) {
        setNotice({ role: "alert", message: UNREACHABLE });
      }
    } catch (error) {
      setNotice(error instanceof Paused ? { role: "status", message: error.message } : { role: "alert", message: UNREACHABLE });
    } finally {
      setSteps([]);
      setWaiting(false);
    }
  }

  return (
    <RecordPage
      title="Energy and economics research assistant"
      intro="Ask about energy and economic releases from EIA, BLS, ONS, the Federal Reserve and Ofgem. Every claim cites its source."
    >
      {unavailable && <p role="status" className="notice">{unavailable}</p>}
      <form onSubmit={submit}>
        <label htmlFor="question">Your question</label>
        <textarea id="question" aria-describedby="question-shared" rows={3} value={question}
          onChange={(e) => setQuestion(e.target.value)} />
        <p id="question-shared" className="may-be-shared">{MAY_BE_SHARED}</p>
        {/* Not disabled while the answer is on its way, which would drop the keyboard's place on the page. */}
        <button type="submit" disabled={!question.trim()} aria-disabled={waiting}>
          {waiting ? "Answering…" : "Ask"}
        </button>
      </form>
      <AnswerStatus answer={waiting ? null : answer} />
      {waiting && !answer && <p className="waiting">The answer appears once its quotes have been checked. This takes about a minute.</p>}
      {steps.length > 0 && <Steps steps={steps} />}
      {notice && (
        <p role={notice.role} className="notice">
          {notice.message}
          {/* Shared answers stay open to a capped visitor. */}
          {notice.capped && <> <a href="/answers">Browse shared answers</a></>}
        </p>
      )}
      {answer?.kind === "clarify" && !waiting && (
        <Clarify question={answer.message ?? ""} onContinue={(reply) => continueWith(currentId!, reply)} />
      )}
      {answer && answer.kind !== "clarify" && (
        <div className="answers">
          <div>
            <AnswerView askId={currentId!} answer={answer} />
            {shareId && <ShareLink id={shareId} />}
          </div>
          {feedbackId && <Feedback key={feedbackId} askId={feedbackId} retryMs={retryMs} />}
        </div>
      )}
      {!asked && <WorkedExample />}
      <HowItWorks />
    </RecordPage>
  );
}
