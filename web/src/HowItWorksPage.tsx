import "./chart/chart.css";
import "./how-it-works.css";

declare const __ASSISTANT_RESULT__: string;
declare const __RETRIEVAL_RESULT__: string;
const repo = "https://github.com/Karim-mans/RAG-Research-Assistant";

function DataFlow() {
  return (
    <svg viewBox="0 0 320 172" role="img" aria-label="Publishers supply workbook cells for charts and passages for cited answers">
      <g fill="none" stroke="var(--soft)" strokeWidth="1.5">
        <path d="M160 30v14H80v19m-5-5 5 5 5-5M160 44h80v19m-5-5 5 5 5-5" />
        <path d="M80 98v28m-5-5 5 5 5-5M240 98v28m-5-5 5 5 5-5" />
      </g>
      <g textAnchor="middle" fill="currentColor" fontSize="16">
        <text x="160" y="21" fontWeight="600">Publisher releases</text>
        <text x="80" y="87">Workbook cells</text>
        <text x="240" y="87">Passages</text>
        <text x="80" y="151" fontWeight="600">Forecast charts</text>
        <text x="240" y="151" fontWeight="600">Cited answers</text>
      </g>
    </svg>
  );
}

export function HowItWorksPage() {
  return (
    <div className="ledger">
      <header className="band">
        <h1>How It Works</h1>
        <p>What did the forecaster know at the time? Follow a number back to its spreadsheet cell
          and an explanation back to the evidence available by that date.</p>
      </header>
      <main className="method">
        <section>
          <h2>Where the numbers come from</h2>
          <DataFlow />
          <p>Each month the US Energy Information Administration (EIA) publishes its Short-Term Energy Outlook.
            The archive keeps each edition, including the point where history ends and forecasts begin.</p>
          <p>Python reads six series from the spreadsheets and prepares the chart files in advance.
            It calculates changes and forecast errors without AI. Each value keeps its workbook, sheet and cell.</p>
          <a href="/sources">Sources</a>
        </section>
        <section>
          <h2>Three ways a number can change</h2>
          <p>Take the price of natural gas for July. Compare the same July across two editions.</p>
          <dl>
            <dt>Revision</dt><dd>Both editions forecast July, but the predicted price changes.</dd>
            <dt>Realisation</dt><dd>The second edition reports July as history for the first time.</dd>
            <dt>Correction</dt><dd>Both editions treat July as history and the reported price changes.</dd>
          </dl>
          <p>The <strong>outcome</strong> is the latest historical value in the outlook by default.
            The first-reported outcome preserves what EIA reported initially. A <strong>latest observation</strong> from
            EIA’s data feed is separate and never counts towards forecast accuracy.</p>
        </section>
        <section>
          <h2>How an investigation finds evidence</h2>
          <p>For a revision, the publication date of the newer edition sets the cutoff. A later report
            might explain July perfectly, but it cannot tell us what EIA knew that day.</p>
          <p>Search combines exact terms with passages of similar meaning, then ranks the matches again.
            The assistant cites passages and checks each quote word for word against the saved text.</p>
          <p>If review flags a problem, an investigator can look for missing evidence and guide one retry.
            The cutoff still applies. A matching quote alone cannot prove why a forecast changed.</p>
        </section>
        <section>
          <h2>How answers are checked</h2>
          <p>The release test repeats questions held back from tuning. The same AI model writes and grades
            answers against a reference. No human graded these results.</p>
          <p className="result">{__ASSISTANT_RESULT__}</p>
          <p>The search test uses development questions that helped tune retrieval. Hit@5 measures how
            often a relevant passage appears in the first five. nDCG@5 rewards putting better matches higher.</p>
          <p className="result">{__RETRIEVAL_RESULT__}</p>
          <a href={repo + "/blob/main/docs/evaluation.md"}>Evaluation guide</a>
          <a href={repo + "/blob/main/docs/evaluation-results.json"}>Scorecard</a>
        </section>
        <section>
          <h2>Limits of the record</h2>
          <p>The initial archive covers 23 editions from January 2025 to November 2026.
            Many forecasts can refer to the same July. An accuracy figure covering fewer than 12 distinct
            target months is flagged because a few unusual months can dominate it. This is not financial advice.</p>
        </section>
        <section>
          <h2>Use the archive in your own assistant</h2>
          <p>Connect through the Model Context Protocol (MCP) to search the archive, or inspect the code on GitHub.</p>
          <a href="/mcp-server">MCP</a><a href={repo}>GitHub</a>
        </section>
      </main>
    </div>
  );
}
