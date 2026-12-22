import { RecordPage } from "./RecordPage";

// For an address with no page, so that a mistyped or old link is not taken for a page of the site.
export function NotFoundPage() {
  return (
    <RecordPage title="Page not found" intro="This site has no page at this address. The link may be old or mistyped.">
      <p>Go to <a href="/">Home</a> for the newest forecast changes, or <a href="/ask">ask a question</a>.</p>
    </RecordPage>
  );
}
