import { SiteFooter } from "./SiteFooter";

// What the site keeps about a visit, in plain words (decisions Q16 and Q55).
export function PrivacyPage() {
  return (
    <main>
      <h1>Privacy</h1>
      <p>To improve the service, the site logs questions, answers, feedback, timings and cost. For calls to its MCP server it logs only which tool was called, the outcome, the time taken and the cost, not the search text.</p>
      <p>
        It keeps no account and no IP address. To apply the daily limit on questions, it keeps an anonymous visitor ID
        instead: a keyed hash of the address, not the address itself.
      </p>
      <p>These records are kept for 90 days, then reduced to counts only; daily backups are deleted after a further 7 days. Shared answers stay up after that.</p>
      <SiteFooter />
    </main>
  );
}
