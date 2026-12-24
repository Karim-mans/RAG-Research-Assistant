import { RecordPage } from "./RecordPage";
// What the site keeps about a visit, in plain words (decisions Q16 and Q55).
export function PrivacyPage() {
  return (
    <RecordPage title="Privacy" intro="What the site records when you ask a question or search through MCP, and which answers it shows to everyone.">
      <h2>Questions and searches</h2>
      <p>To improve the service, the site logs questions, answers, feedback, timings and cost. For calls to its MCP server it logs only which tool was called, the outcome, the time taken and the cost, not the search text.</p>
      <h2>Daily limits</h2>
      <p>
        The site keeps no account and no IP address. To apply the daily limit on questions, it keeps an anonymous visitor ID
        derived from a keyed hash of the address.
      </p>
      <h2>Retention</h2>
      <p>These records are kept for 90 days, then reduced to counts only. Daily backups are deleted after a further 7 days. Shared answers stay up after that.</p>
      <h2>Shared answers</h2>
      <p>
        A question that gets a cited answer is added to Shared Research with that answer, for anyone to read, and so is
        your reply if the assistant asked you for a detail. This happens by itself, without anyone pressing a share button.
      </p>
      <p>
        A question is left off the list if it is outside what the site covers, or if the site removed an email address, a phone
        number or a similar identifier from it. The site does not recognise every personal detail, a name for example, so
        leave them out of your question.
      </p>
    </RecordPage>
  );
}
