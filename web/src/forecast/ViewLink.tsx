import { useState } from "react";

export function ViewLink({ address }: { address: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <div className="view-link">
      <button type="button" onClick={copy}>Copy view link</button>
      {copied !== null && (
        <span role="status">
          {copied ? "Link copied." : <>Copy manually using <a href={address}>Link to this view</a>.</>}
        </span>
      )}
    </div>
  );
}
