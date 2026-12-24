// The citation viewer: the passage a citation comes from, as the run saved it, with the quoted words highlighted.
import { useEffect, useRef, useState } from "react";
import { fetchCitation, Paused } from "./api";
import { findQuote, quotedRow } from "./quote";
import type { Citation, CitedPassage } from "./types";

type Loaded = { status: "loading" } | { status: "found"; passage: CitedPassage } | { status: "missing"; paused?: string };

const MISSING = "This passage cannot be shown here. The title above opens the original.";

/** A dialog over the page showing the cited passage; closed by its button or Escape. */
type ViewerProps = { citation: Citation; onClose: () => void } & (
  | { askId: string; load?: never }
  | { askId?: never; load: () => Promise<CitedPassage | null> }
);
export function CitationViewer({ askId, citation, onClose, load }: ViewerProps) {
  const [loaded, setLoaded] = useState<Loaded>({ status: "loading" });
  const dialog = useRef<HTMLDivElement>(null);
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let active = true;
    setLoaded({ status: "loading" });
    const request = load ? load() : fetchCitation(askId, citation.ref);
    request.then(
      (passage) => active && setLoaded(passage ? { status: "found", passage } : { status: "missing" }),
      (error) => active && setLoaded({ status: "missing", paused: error instanceof Paused ? error.message : undefined }),
    );
    return () => { active = false; };
  }, [askId, citation.ref, load]);

  // Read through a ref so a parent's re-render does not re-run the effect and pull focus back to Close.
  const closing = useRef(onClose);
  closing.current = onClose;
  useEffect(() => {
    // Focus moves into the dialog on opening and back to what opened it (the citation's button) on closing.
    const opener = document.activeElement as HTMLElement | null;
    close.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") closing.current();
      if (event.key !== "Tab") return;
      // The page behind is still there, and on a phone out of sight: Tab goes round the dialog's own controls.
      event.preventDefault();
      const stops = [...dialog.current!.querySelectorAll<HTMLElement>("button, a[href]")];
      const at = stops.indexOf(document.activeElement as HTMLElement);
      const next = event.shiftKey ? (at > 0 ? at : stops.length) - 1 : (at + 1) % stops.length;
      stops[next].focus();
    };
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
      <div ref={dialog} role="dialog" aria-modal="true" aria-label="Cited passage" className="viewer" onClick={(e) => e.stopPropagation()}>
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
        {loaded.status === "missing" && <p className="notice">{loaded.paused ?? MISSING}</p>}
        {loaded.status === "found" && (loaded.passage.table
          ? <WholeTable rows={loaded.passage.table} quote={citation.quote} passage={loaded.passage.text} />
          : <Highlighted text={loaded.passage.text} quote={citation.quote} />)}
      </div>
    </div>
  );
}

/** The text with the quote highlighted: a paragraph, or `inline` within a table row. */
function Highlighted({ text, quote, inline = false }: { text: string; quote: string; inline?: boolean }) {
  const Wrapper = inline ? "span" : "p";
  const found = quote && findQuote(text, quote);
  if (!found) return <Wrapper className="passage">{text}</Wrapper>;
  const [start, end] = found;
  return (
    <Wrapper className="passage">
      {text.slice(0, start)}
      <mark>{text.slice(start, end)}</mark>
      {text.slice(end)}
    </Wrapper>
  );
}

/** A cited table row inside its whole table: one line per row, the cited row marked so its headings and units can be
 * read around it. A quote found in no row leaves the table unmarked. */
function WholeTable({ rows, quote, passage }: { rows: string[]; quote: string; passage: string }) {
  const cited = quotedRow(rows, quote, passage);
  return (
    <div className="viewer-table">
      <table>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} aria-current={i === cited ? "true" : undefined} className={i === cited ? "cited-row" : undefined}>
              <td>{i === cited ? <Highlighted text={row} quote={quote} inline /> : row}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
