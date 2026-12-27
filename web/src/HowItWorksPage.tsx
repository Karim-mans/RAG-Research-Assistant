import "./chart/chart.css";
import "./how-it-works.css";
import { RecordPage } from "./RecordPage";
import { REPOSITORY } from "./repository";
import results from "./evaluation-headlines.json";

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
    <RecordPage title="How It Works"
      intro="What did the forecaster know at the time? Follow a number back to its spreadsheet cell and an explanation back to the evidence available by that date.">
      <div className="method">
        <section>
          <h2>Where the numbers come from</h2>
          <DataFlow />
          <p>Each month the US Energy Information Administration (EIA) publishes its Short-Term Energy Outlook.
            The archive keeps each edition, including the point where history ends and forecasts begin.
            For electricity and storage, the last months before an edition are often EIA’s own estimates. They are marked as
            such, and never count as what happened.</p>
          <p>Python reads each series from the spreadsheets and prepares the chart files in advance.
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
          <h2>How an answer finds evidence</h2>
          <p>Search combines exact terms with passages of similar meaning, then ranks the matches again.
            The assistant cites passages and checks each quote word for word against the saved text. It then looks for
            the numbers, units and dates in each statement in the source it cites, and leaves out a statement that fails.
            It cannot tell whether a reason in a statement is the source’s own, so read the quote for that.</p>
          <p>If you mark an answer as wrong and say why, an investigator looks for missing evidence and may
            guide one second attempt, shown beside the first. A matching quote alone cannot prove why a forecast changed.</p>
        </section>
        <section>
          <h2>How a forecast change is investigated</h2>
          <p>For a revision, the release date of the newer edition sets the cutoff. A later report
            might explain July perfectly, but it cannot tell us what EIA knew that day.</p>
          <p>The investigation uses the same search and quote checks, with the two checked figures and that cutoff.
            A follow-up question keeps the original cutoff.</p>
          <p>Each statement says what it cites: the checked figures only, this outlook, or other sources. One that cites
            the figures only has no source for any reason it gives.</p>
        </section>
        <section>
          <h2>How answers are checked</h2>
          <p>The release test repeats questions held back from tuning. In the test, a review step also checks
            each answer and can ask for the same second attempt. The same AI model writes and grades answers
            against a reference. No human graded these results.</p>
          <p className="result">{results["Whole assistant"]}</p>
          <p>The search test uses development questions that helped tune retrieval. Hit@5 measures how
            often a relevant passage appears in the first five. nDCG@5 rewards putting better matches higher.</p>
          <p className="result">{results.Retrieval}</p>
          <a href={REPOSITORY + "/blob/main/docs/evaluation.md"}>Evaluation guide</a>
          <a href={REPOSITORY + "/blob/main/docs/evaluation-results.json"}>Scorecard</a>
        </section>
        <section>
          <h2>What else the site shows</h2>
          <p>The energy pages, such as <a href="/oil">Oil</a>, show EIA’s newest monthly forecast for each topic, how past
            forecasts did by lead time, the latest daily or weekly prices where they may be shown, and news from official
            publishers. The Economy pages, <a href="/inflation">Inflation</a> and <a href="/interest-rates">Interest rates</a>,
            show official figures beside published forecasts and how past forecasts did, each with its source and date.</p>
          <p>The <a href="/replay">Forecast replay</a> steps through the editions that forecast one month, showing only what
            was known at each; what happened stays hidden until you ask.</p>
          <p>Compare forecasters, inside the Forecast Explorer, draws one line per forecaster of what it expected a year’s
            average price of Brent or US natural gas to be, with a point on the day each edition was published. Above the
            chart, the lowest, highest and the gap between them are given at a chosen date. Once a year is over, the real
            average is shown with how far off each forecaster’s last forecast before the year was. The IMF’s figure is shown
            but not counted, as it is for a mix of crude oils. The ECB survey is an average of many forecasters, many of whom
            follow futures prices. The figures are read from the publishers’ own files without AI, and the view’s address can
            be shared.</p>
          <p>The <a href="/briefings">Energy briefings</a> are one short account a day, written by AI from checked sources.
            Every sentence is checked against the quotes it rests on, which are shown with it. A correction is shown with a
            note, and on a quiet day the last briefing stays with its date.</p>
          <p>News from official publishers is listed by plain rules, without AI. Headlines from other outlets are not checked
            by this site and not used in its answers; each opens on the outlet’s own site. The news meter on the Oil and Gas
            pages places the last complete week’s news attention and price movement among earlier weeks. It does not say that
            news caused a move, and it appears only once enough weeks have been counted.</p>
        </section>
        <section>
          <h2>Limits of the record</h2>
          <p>The archive starts with the January 2025 edition. Many forecasts can refer to the same July. An accuracy figure covering fewer than 12 distinct
            target months is flagged because a few unusual months can dominate it. This is not financial advice.</p>
        </section>
        <section>
          <h2>Use the archive in your own assistant</h2>
          <p>Connect through the Model Context Protocol (MCP) to search the archive, or inspect the code on GitHub.</p>
          <a href="/mcp-server">MCP</a><a href={REPOSITORY}>GitHub</a>
        </section>
      </div>
    </RecordPage>
  );
}
