import { useEffect, useState } from "react";
import { fetchSharedAnswer } from "./api";
import { AnswerView } from "./AnswerView";
import { ShareLink } from "./ShareLink";
import { SiteFooter } from "./SiteFooter";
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

  return (
    <main>
      {loaded.status === "found" && (
        <>
          <p className="intro">A question answered by the energy and economics research assistant. Every claim cites its source.</p>
          <h1>{loaded.answer.question}</h1>
          <AnswerView askId={id} answer={loaded.answer} />
          <ShareLink id={id} />
        </>
      )}
      {loaded.status === "not_found" && (
        <>
          <h1>Answer not found</h1>
          <p>No shared answer has this link. It may be mistyped, or the question may still be running or have ended without a cited answer.</p>
          <p><a href="/">Ask your own question</a></p>
        </>
      )}
      {loaded.status === "failed" && (
        <p role="alert" className="notice">This answer could not be loaded. Please try again later.</p>
      )}
      <SiteFooter />
    </main>
  );
}
