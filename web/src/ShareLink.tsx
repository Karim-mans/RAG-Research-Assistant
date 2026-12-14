import { useState } from "react";

// The page path of a shared answer, built from the ID the API gave when the question was asked.
export const sharePath = (id: string) => `/answers/${encodeURIComponent(id)}`;

/** A finished answer's link, shown as a link (so it still works where the clipboard is blocked) and a copy button. */
export function ShareLink({ id }: { id: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  const link = `${window.location.origin}${sharePath(id)}`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <p className="share">
      <button type="button" onClick={copy}>Copy link</button>{" "}
      <a href={sharePath(id)}>Link to this answer</a>
      {copied !== null && (
        <span role="status"> {copied ? "Link copied." : "Could not copy; use the link instead."}</span>
      )}
    </p>
  );
}
