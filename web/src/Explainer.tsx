// What the Research Assistant page shows to explain the product: one worked example and how it works. Both stay small, since visitors
// mostly arrive from a post that has already said what this is.
import { useEffect, useState } from "react";
import { fetchExample, Paused } from "./api";
import { AnswerView } from "./AnswerView";
import { sharePath } from "./ShareLink";
import type { SharedAnswer } from "./types";

/** A real shared answer, chosen on the server (RAG_API_EXAMPLE_ANSWER); nothing is shown when none is set or it fails to load. During the nightly update its place says that the assistant is paused. */
export function WorkedExample() {
  const [example, setExample] = useState<SharedAnswer | null>(null);
  const [paused, setPaused] = useState<string | null>(null);

  useEffect(() => {
    fetchExample().then(setExample, (error) => setPaused(error instanceof Paused ? error.message : null));
  }, []);

  if (paused) return <p role="status" className="notice">{paused}</p>;
  if (!example) return null;
  return (
    <section className="example" aria-labelledby="example-heading">
      <h2 id="example-heading">An example answer</h2>
      <p className="example-question">{example.title}</p>
      <AnswerView askId={example.id} answer={example} />
      <p><a href={sharePath(example.id)}>Open this example on its own page</a></p>
    </section>
  );
}

/** The three steps a question goes through, as a visitor would put them. */
export function HowItWorks() {
  return (
    <section className="how" aria-labelledby="how-heading">
      <h2 id="how-heading">How it works</h2>
      <ol>
        <li>It searches an archive of published releases by keyword and by meaning, with a search for each publisher (and, for dated releases, each month) your question needs.</li>
        <li>A model writes the answer from the passages it found, quoting the passage behind each claim.</li>
        <li>Every quote is checked word for word against its passage before you see the answer, and an answer whose quotes do not match is not shown. The numbers, units and dates in each statement are then looked for in the source it cites, and a statement that fails is left out. This does not check reasons, so read the quote to see whether the source gives one. If the archive does not settle the question, it says what is missing instead of guessing.</li>
      </ol>
    </section>
  );
}
