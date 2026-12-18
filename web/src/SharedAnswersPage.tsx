import "./research.css";
import { RecordPage } from "./RecordPage";
import { useEffect, useState } from "react";
import { fetchSharedAnswers } from "./api";
import { sharePath } from "./ShareLink";
import type { SharedListEntry } from "./types";

/** The answers shared for browsing, newest first, each opening its shared link. Open to every visitor, capped or not. */
export function SharedAnswersPage() {
  const [answers, setAnswers] = useState<SharedListEntry[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    fetchSharedAnswers().then(setAnswers, () => setFailed(true));
  }, []);

  return (
    <RecordPage
      title="Shared answers"
      intro="Questions others have asked, with their verified answers. Every claim cites its source."
    >
      {failed && <p role="alert" className="notice">The shared answers could not be loaded. Please try again later.</p>}
      {answers?.length === 0 && <p>No answers have been shared yet.</p>}
      {answers && answers.length > 0 && (
        <ul className="shared-answers" aria-label="Shared answers">
          {answers.map((answer) => (
            <li key={answer.id}>
              <a href={sharePath(answer.id)}>{answer.title}</a>
              {answer.follow_up_to && <small>A follow-up to “{answer.follow_up_to}”</small>}
              <time dateTime={answer.answered_at}>{answer.answered_at.slice(0, 10)}</time>
            </li>
          ))}
        </ul>
      )}
    </RecordPage>
  );
}
