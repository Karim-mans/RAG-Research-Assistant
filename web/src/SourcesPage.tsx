import { useEffect, useState } from "react";
import { fetchSources } from "./api";
import { SiteFooter } from "./SiteFooter";
import type { Source } from "./types";

export function SourcesPage() {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    fetchSources().then(setSources, () => setFailed(true));
  }, []);

  return (
    <main>
      <h1>Sources</h1>
      <p>
        This is an independent project, free to use and not endorsed by any publisher listed here. Answers quote and
        link to each publisher's own documents; check the original before relying on a figure.
      </p>
      {failed && <p role="alert" className="notice">The list of sources could not be loaded. Please try again later.</p>}
      {sources && (
        <ul className="sources">
          {sources.map((source) => (
            <li key={source.id} aria-label={source.publisher}>
              <h2>{source.publisher}</h2>
              <p>Licence: {source.licence ?? "not recorded"}</p>
              {source.credit && <p className="credit">{source.credit}</p>}
              {source.terms_url && (
                <a href={source.terms_url} target="_blank" rel="noopener noreferrer">
                  Terms of reuse
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
      <SiteFooter />
    </main>
  );
}
