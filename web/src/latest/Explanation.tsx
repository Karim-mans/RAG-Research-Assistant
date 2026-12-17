import { useEffect, useState } from "react";
import { fetchSharedAnswer, followRun } from "../api";
import { monthName } from "../chart/model";
import { sharePath } from "../ShareLink";
import type { SharedAnswer } from "../types";
import type { Card } from "./LatestPage";

export function Explanation({ card, live }: { card: Card; live: boolean }) {
  const [answer, setAnswer] = useState<SharedAnswer | null>(null);
  const [busy, setBusy] = useState(Boolean(card.explanation_ref));
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!card.explanation_ref) return;
    fetchSharedAnswer(card.explanation_ref).then(setAnswer, () => setAnswer(null)).finally(() => setBusy(false));
  }, [card.explanation_ref]);

  async function investigate() {
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch("/api/investigations", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(card.investigation),
      });
      const result = await response.json();
      if (!response.ok || !result.id) {
        setMessage(result.message || "This investigation is unavailable.");
        return;
      }
      if (!result.reused && !await followRun(result.id, () => {})) throw new Error();
      const saved = await fetchSharedAnswer(result.id);
      if (!saved?.claims.length) setMessage("No cited explanation was available for this month.");
      setAnswer(saved);
    } catch {
      setMessage("Could not load the explanation. You can still explore the figures.");
    } finally {
      setBusy(false);
    }
  }

  const claim = answer?.claims[0];
  if (answer && claim) return <div className="explanation">
    {answer.id !== card.explanation_ref && card.investigation && <strong>{monthName(card.investigation.target_period)} {card.investigation.kind}</strong>}
    <p>{claim.statement}</p>
    {claim.citations.map((citation, i) => <a key={i} href={citation.url && /^https?:\/\//i.test(citation.url)
      ? citation.url : sharePath(answer.id)}>{citation.title || citation.ref}</a>)}
    <a href={sharePath(answer.id)}>Read the full investigation →</a>
  </div>;
  if (busy) return <p role="status">Loading investigation…</p>;
  if (!live || !card.investigation) return null;
  return <div className="explanation">
    <button onClick={investigate}>Investigate the {monthName(card.investigation.target_period)} {card.investigation.kind}</button>
    {message && <p role="status">{message}</p>}
  </div>;
}
