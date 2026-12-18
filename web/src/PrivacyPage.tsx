import { RecordPage } from "./RecordPage";
// What the site keeps about a visit, in plain words (decisions Q16 and Q55).
export function PrivacyPage() {
  return (
    <RecordPage title="Privacy" intro="What the site records when you ask a question, share an answer or search through MCP.">
      <h2>Questions and searches</h2>
      <p>To improve the service, the site logs questions, answers, feedback, timings and cost. For calls to its MCP server it logs only which tool was called, the outcome, the time taken and the cost, not the search text.</p>
      <h2>Daily limits</h2>
      <p>
        The site keeps no account and no IP address. To apply the daily limit on questions, it keeps an anonymous visitor ID
        derived from a keyed hash of the address.
      </p>
      <h2>Retention and shared answers</h2>
      <p>These records are kept for 90 days, then reduced to counts only. Daily backups are deleted after a further 7 days. Shared answers stay up after that.</p>
    </RecordPage>
  );
}
