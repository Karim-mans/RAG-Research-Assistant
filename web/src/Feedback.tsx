import { useState, type FormEvent } from "react";
import { followFeedback, Paused, sendFeedback } from "./api";
import { AnswerView } from "./AnswerView";
import { ShareLink } from "./ShareLink";
import { Steps } from "./Steps";
import type { Diagnosis, FeedbackEvent, SharedAnswer, Stage, Step } from "./types";

const UNREACHABLE = "The feedback could not be followed. Please try again later.";

// The investigator's stage in plain words; its own explanation stays on the server.
const STAGES: Record<Stage, string> = {
  retrieval: "the search missed the evidence",
  reranking: "the right passages were found but ranked too low",
  answer_citation: "the answer misread or left out its evidence",
  evaluation: "the concern is with how the answer was judged, not its evidence",
  healthy: "the answer is supported by its evidence",
  insufficient_evidence: "the archive does not hold the evidence needed",
};

const OUTCOMES: Record<Diagnosis["outcome"], string> = {
  retried: "The assistant looked again with the investigator's hint; the second attempt is shown beside the first.",
  no_retry: "A second attempt would not help, so the answer stands.",
  kept_first: "The second attempt found no answer, so the first answer is kept.",
  retry_failed: "The second attempt failed, so the first answer is kept.",
};

/** A thumbs-down with a typed reason under a finished answer: the investigation, its diagnosis and any second attempt. */
export function Feedback({ askId, retryMs }: { askId: string; retryMs?: number }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const [steps, setSteps] = useState<Step[]>([]);
  const [diagnosis, setDiagnosis] = useState<Diagnosis | null>(null);
  const [retry, setRetry] = useState<SharedAnswer | null>(null);
  const [retryDone, setRetryDone] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  function show(event: FeedbackEvent) {
    if (event.event === "progress") {
      // A reconnected stream replays from its start step.
      if (event.data.step === "start") setRetry(null);
      setSteps((shown) => (event.data.step === "start" ? [event.data] : [...shown, event.data]));
    } else if (event.event === "diagnosis") {
      setSteps([]);
      setDiagnosis(event.data);
    } else if (event.event === "answer") {
      setRetry(event.data);
    } else if (event.event === "claim") {
      const claim = event.data;
      setRetry((shown) => shown && { ...shown, claims: [...shown.claims, claim] });
    } else if (event.data.status === "failed") {
      setNotice(event.data.message);
    } else {
      setRetryDone(true);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setNotice(null);
    try {
      const answer = await sendFeedback(askId, reason);
      if (answer.status === "refused") {
        setNotice(answer.message);
        return;
      }
      setSent(true);
      if (!(await followFeedback(answer.id, show, retryMs))) setNotice(UNREACHABLE);
    } catch (error) {
      setNotice(error instanceof Paused ? error.message : UNREACHABLE);
    } finally {
      setSteps([]);
      setSending(false);
    }
  }

  return (
    <section className={retry ? "feedback retry" : "feedback"} aria-label="Feedback">
      {!open && (
        <button type="button" onClick={() => setOpen(true)}>
          <span aria-hidden="true">👎</span> Not right?
        </button>
      )}
      {open && !sent && (
        <form onSubmit={submit}>
          <label htmlFor="reason">What was wrong with this answer?</label>
          <textarea id="reason" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
          <button type="submit" disabled={sending || !reason.trim()}>{sending ? "Sending…" : "Send feedback"}</button>
        </form>
      )}
      {steps.length > 0 && <Steps steps={steps} />}
      {notice && <p role="alert" className="notice">{notice}</p>}
      {diagnosis && (
        <p role="status" className="diagnosis">
          {diagnosis.stage && <>Diagnosis: {STAGES[diagnosis.stage]}. </>}
          {OUTCOMES[diagnosis.outcome]}
        </p>
      )}
      {retry && (
        <>
          <h2>Second attempt</h2>
          <AnswerView askId={retry.id} answer={retry} />
          {retryDone && retry.kind === "answer" && <ShareLink id={retry.id} />}
        </>
      )}
    </section>
  );
}
