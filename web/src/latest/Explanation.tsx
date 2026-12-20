import { useEffect, useState } from "react";
import { fetchSharedAnswer } from "../api";
import { monthName } from "../chart/model";
import { UNREACHABLE, type Investigations } from "../forecast/investigations";
import { LoadProblem } from "../LoadProblem";
import { Inquiry, type Target } from "../forecast/Investigate";
import { sharePath } from "../ShareLink";
import type { Claim } from "../types";
import type { Card } from "./LatestPage";

type Shown = { id: string; claims: Claim[] };

/** The card's live investigation, when the card names the figures it shows (older card files do not). */
function liveTarget(card: Card): Target | null {
  const request = card.investigation;
  if (!request?.expected_cutoff || request.expected_cells?.length !== 2) return null;
  return { ...request, kind: request.kind as Target["kind"], expected_cutoff: request.expected_cutoff,
    expected_cells: request.expected_cells };
}

export function Explanation({ card, investigations }: { card: Card; investigations: Investigations }) {
  const [answer, setAnswer] = useState<Shown | null>(null);
  const [busy, setBusy] = useState(Boolean(card.explanation_ref));
  useEffect(() => {
    if (!card.explanation_ref) return;
    fetchSharedAnswer(card.explanation_ref).then(setAnswer, () => setAnswer(null)).finally(() => setBusy(false));
  }, [card.explanation_ref]);

  // Before the rest: an explanation read before the pause is not shown either.
  if (investigations.status === "paused") return <p className="explanation" role="status">{investigations.message}</p>;
  const claim = answer?.claims[0];
  if (answer && claim) return <div className="explanation">
    {card.investigation && <strong>{monthName(card.investigation.target_period)} {card.investigation.kind}</strong>}
    <p>{claim.statement}</p>
    {claim.citations.map((citation, i) => <a key={i} href={citation.url && /^https?:\/\//i.test(citation.url)
      ? citation.url : sharePath(answer.id)}>{citation.title || citation.ref}</a>)}
    <a href={sharePath(answer.id)}>Read the full investigation →</a>
  </div>;
  const target = liveTarget(card);
  if (busy || (target && investigations.status === "loading")) return <p role="status">Loading investigation…</p>;
  // A prepared explanation is read from the same API, so it pauses and fails with the live ones.
  if ((target || card.explanation_ref) && investigations.status === "unreachable")
    return <LoadProblem className="explanation" error={investigations.error} otherwise={UNREACHABLE} />;
  if (!target || !card.investigation || investigations.status !== "available") return null;
  // The Explorer's investigation panel: its cost notice, progress steps and the server's own messages. A cited
  // answer is shown here as the card's opening claim; a refusal or a failure is shown as the panel shows it.
  return <div className="explanation">
    <Inquiry target={target} followUps={false}
      action={`Investigate the ${monthName(card.investigation.target_period)} ${card.investigation.kind}`}
      onAnswer={(id, result) => {
        if (result.kind !== "answer" || !result.claims.length) return false;
        setAnswer({ id, claims: result.claims });
        return true;
      }} />
  </div>;
}
