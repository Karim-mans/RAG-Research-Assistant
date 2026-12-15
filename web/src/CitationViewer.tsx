// The citation viewer: the passage a citation comes from, as the run saved it, with the quoted words highlighted.
import { useEffect, useRef, useState } from "react";
import { fetchCitation } from "./api";
import { findQuote } from "./quote";
import type { Citation, CitedPassage } from "./types";

type Loaded = { status: "loading" } | { status: "found"; passage: CitedPassage } | { status: "missing" };

const MISSING = "This passage cannot be shown here. The title above opens the original.";

/** A dialog over the page showing the cited passage; closed by its button or Escape. */
export function CitationViewer({ askId, citation, onClose }: { askId: string; citation: Citation; onClose: () => void }) {
  const [loaded, setLoaded] = useState<Loaded>({ status: "loading" });
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    fetchCitation(askId, citation.ref).then(
      (passage) => setLoaded(passage ? { status: "found", passage } : { status: "missing" }),
      () => setLoaded({ status: "missing" }),
    );
  }, [askId, citation.ref]);

  // Read through a ref so a parent's re-render does not re-run the effect and pull focus back to Close.
  const closing = useRef(onClose);
  closing.current = onClose;
  useEffect(() => {
    // Focus moves into the dialog on opening and back to what opened it (the citation's button) on closing.
    const opener = document.activeElement as HTMLElement | null;
    close.current?.focus();
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && closing.current();
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      opener?.focus();
    };
  }, []);

  // The answer already carries where the passage comes from, so it shows even when the passage cannot.
  const source = loaded.status === "found" ? loaded.passage : citation;
  return (
    <div className="viewer-backdrop" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Cited passage" className="viewer" onClick={(e) => e.stopPropagation()}>
        <button type="button" ref={close} className="viewer-close" onClick={onClose}>Close</button>
        <p className="viewer-source">
          <span className="publisher">{source.publisher ?? "Unknown publisher"}</span>
          {source.date && <span className="date"> · {source.date}</span>}
        </p>
        <h2>
          {source.url ? <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title ?? "Original document"}</a>
                      : source.title ?? "Cited passage"}
        </h2>
        {loaded.status === "loading" && <p>Loading the passage…</p>}
        {loaded.status === "missing" && <p className="notice">{MISSING}</p>}
        {loaded.status === "found" && <Highlighted text={loaded.passage.text} quote={citation.quote} />}
      </div>
    </div>
  );
}

function Highlighted({ text, quote }: { text: string; quote: string }) {
  const found = findQuote(text, quote);
  if (!found) return <p className="passage">{text}</p>;
  const [start, end] = found;
  return (
    <p className="passage">
      {text.slice(0, start)}
      <mark>{text.slice(start, end)}</mark>
      {text.slice(end)}
    </p>
  );
}
