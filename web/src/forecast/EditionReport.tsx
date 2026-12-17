import { useCallback, useState } from "react";
import { CitationViewer } from "../CitationViewer";
import { monthName } from "../chart/model";
import type { Citation } from "../types";
import type { Load } from "./ForecastExplorerPage";
import type { SeriesEdition } from "./types";

export function EditionReport({ edition, load }: { edition: SeriesEdition; load: Load }) {
  const [citation, select] = useState<Citation | null>(null);
  const title = monthName(edition.edition) + " report";
  const read = useCallback(async () => {
    if (!citation) return null;
    const texts = await load("report_" + edition.edition.replace("-", "_") + ".json");
    if (!texts || typeof texts !== "object" || !Object.hasOwn(texts, citation.ref)) return null;
    const text = (texts as Record<string, unknown>)[citation.ref];
    return typeof text === "string" && text.trim() ? { ...citation, text } : null;
  }, [load, citation, edition.edition]);
  return (
    <section className="edition-report" aria-label="Report passages">
      <h2>{edition.report_url
        ? <a href={edition.report_url} target="_blank" rel="noopener noreferrer">{title}</a>
        : title}</h2>
      {!edition.passages.length && <p>No passages are available for this series in this edition.</p>}
      {edition.passages.map((p, i) => (
        <button key={p.ref} type="button" onClick={() => select({
          ref: p.ref, title: title + " · " + p.locator, date: edition.released_on,
          publisher: "EIA", url: p.url, quote: "",
        })}>Passage {i + 1} · {p.locator}</button>
      ))}
      {citation && <CitationViewer load={read} citation={citation} onClose={() => select(null)} />}
    </section>
  );
}
