import { useState } from "react";

export function ViewLink({ address }: { address: string }) {
  const [tried, setTried] = useState<{ address: string; copied: boolean } | null>(null);
  // What is said is about this address alone: the view may have moved on since the press.
  const copied = tried?.address === address ? tried.copied : null;
  async function copy() {
    try {
      await navigator.clipboard.writeText(address);
      setTried({ address, copied: true });
    } catch {
      setTried({ address, copied: false });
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
