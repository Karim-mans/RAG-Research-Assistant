import "./research.css";
import { RecordPage } from "./RecordPage";
import { useEffect, useState } from "react";
import { dayName } from "./chart/model";
import { fetchSharedAnswers } from "./api";
import { LoadProblem } from "./LoadProblem";
import { Part } from "./Part";
import { sharePath } from "./ShareLink";
import type { SharedListEntry } from "./types";

/** The answers shared for browsing, newest first, each opening its shared link. Open to every visitor, capped or not. */
export function SharedAnswersPage() {
  const [answers, setAnswers] = useState<SharedListEntry[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    fetchSharedAnswers().then(setAnswers, setError);
  }, []);

  return (
    <RecordPage
      title="Shared answers"
      intro="Questions others have asked, with the answers they got. Every claim cites its source."
    >
      {error !== null && <LoadProblem error={error} otherwise="The shared answers could not be loaded. Please try again later." />}
      {answers?.length === 0 && <p>No answers have been shared yet. <a href="/ask">Ask the Research Assistant</a></p>}
      {answers && answers.length > 0 && <Part name="The list of shared answers"><AnswerList answers={answers} /></Part>}
    </RecordPage>
  );
}

function AnswerList({ answers }: { answers: SharedListEntry[] }) {
  return (
    <ul className="shared-answers" aria-label="Shared answers">
      {answers.map((answer) => <li key={answer.id}><Part name="This answer"><Entry answer={answer} /></Part></li>)}
    </ul>
  );
}

function Entry({ answer }: { answer: SharedListEntry }) {
  return (
    <>
      <a href={sharePath(answer.id)}>{answer.title}</a>
      {answer.follow_up_to && <small>A follow-up to “{answer.follow_up_to}”</small>}
      <time dateTime={answer.answered_at}>{dayName(answer.answered_at.slice(0, 10))}</time>
    </>
  );
}
