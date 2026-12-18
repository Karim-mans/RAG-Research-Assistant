import { RecordPage } from "./RecordPage";
import { useEffect, useState } from "react";
import { fetchSharedAnswer } from "./api";
import { AnswerView } from "./AnswerView";
import { ShareLink } from "./ShareLink";
import type { SharedAnswer } from "./types";

type Loaded = { status: "loading" } | { status: "found"; answer: SharedAnswer } | { status: "not_found" } | { status: "failed" };

/** A shared answer, read by its ID: the question and its verified answer, with nothing run again. */
export function SharedAnswerPage({ id }: { id: string }) {
  const [loaded, setLoaded] = useState<Loaded>({ status: "loading" });

  useEffect(() => {
    fetchSharedAnswer(id).then(
      (answer) => setLoaded(answer ? { status: "found", answer } : { status: "not_found" }),
      () => setLoaded({ status: "failed" }),
    );
  }, [id]);

  if (loaded.status === "found") {
    return (
      <RecordPage
        title={loaded.answer.question}
        intro="A question answered by the energy and economics research assistant. Every claim cites its source."
      >
        <AnswerView askId={id} answer={loaded.answer} />
        <ShareLink id={id} />
      </RecordPage>
    );
  }
  if (loaded.status === "not_found") {
    return (
      <RecordPage
        title="Answer not found"
        intro="No shared answer has this link. It may be mistyped, or the question may still be running or have ended without a cited answer."
      >
        <p><a href="/ask">Ask your own question</a></p>
      </RecordPage>
    );
  }
  return (
    <main className="ledger record">
      <div className="record-body">
        {loaded.status === "failed" && (
          <p role="alert" className="notice">This answer could not be loaded. Please try again later.</p>
        )}
      </div>
    </main>
  );
}
