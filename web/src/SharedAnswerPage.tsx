import { RecordPage } from "./RecordPage";
import { useEffect, useState } from "react";
import { fetchSharedAnswer } from "./api";
import { AnswerView } from "./AnswerView";
import { changePath } from "./forecast/explorerView";
import { dayName } from "./chart/model";
import { LoadProblem } from "./LoadProblem";
import { Part } from "./Part";
import { ShareLink } from "./ShareLink";
import type { SharedAnswer } from "./types";

type Loaded = { status: "loading" } | { status: "found"; answer: SharedAnswer } | { status: "not_found" } | { status: "failed"; error: unknown };

/** A shared answer, read by its ID: the question and its verified answer, with nothing run again. */
export function SharedAnswerPage({ id }: { id: string }) {
  const [loaded, setLoaded] = useState<Loaded>({ status: "loading" });

  useEffect(() => {
    fetchSharedAnswer(id).then(
      (answer) => setLoaded(answer ? { status: "found", answer } : { status: "not_found" }),
      (error) => setLoaded({ status: "failed", error }),
    );
  }, [id]);

  if (loaded.status === "found") {
    const { answer } = loaded;
    return (
      <RecordPage
        title={answer.title}
        intro={(answer.follow_up_to ? `A follow-up to “${answer.follow_up_to}”` : "A question answered by the energy and economics research assistant.")
          + " Every claim cites its source."}
      >
        <Part name="The day of this answer"><Origin answer={answer} /></Part>
        <AnswerView askId={id} answer={answer} />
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
  if (loaded.status === "failed") {
    return (
      <RecordPage title="Shared answer" intro="An answer from the energy and economics research assistant, opened by its link.">
        <LoadProblem error={loaded.error} otherwise="This answer could not be loaded. Please try again later." />
      </RecordPage>
    );
  }
  return (
    <main className="ledger record">
      <div className="record-body" />
    </main>
  );
}

/** The day of the answer, and the change it is about when it explains one. */
function Origin({ answer }: { answer: SharedAnswer }) {
  return (
    <>
      {answer.answered_at && <p>Answered on <time dateTime={answer.answered_at}>{dayName(answer.answered_at.slice(0, 10))}</time></p>}
      {answer.figures?.length === 2 && <p><a href={changePath(answer.figures)}>See this change in the Forecast Explorer</a></p>}
    </>
  );
}
