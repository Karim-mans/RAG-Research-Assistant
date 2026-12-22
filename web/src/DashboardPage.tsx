import { useState, type FormEvent } from "react";
import { DashboardLocked, exportFeedback, fetchDashboard, Paused } from "./api";
import { StepMeasurements } from "./StepMeasurements";
import { BriefingTrials } from "./briefing/BriefingTrials";
import type { Dashboard } from "./types";

// Dollars to four places: a question costs a fraction of a cent.
const dollars = (amount: number) => `$${amount.toFixed(4)}`;

// "citation_failure" as "Citation failure".
const label = (kind: string) => kind.charAt(0).toUpperCase() + kind.slice(1).replaceAll("_", " ");

// "2026-12-10T09:00:00+00:00" as "2026-12-10 09:00" (UTC).
const minute = (at: string) => at.slice(0, 16).replace("T", " ");

// Seconds to at most one decimal place, or a dash when nothing ran.
const seconds = (value: number | null) => (value === null ? "–" : `${Math.round(value * 10) / 10} s`);

// A share as a whole percentage, or a dash when there is nothing to divide.
const percent = (share: number | null) => (share === null ? "–" : `${Math.round(share * 1000) / 10}%`);

const EVENT_SERIES: Record<string, string> = { BREPUUS: "Brent", NGHHUUS: "US gas" };

const STEP_NAMES: Record<string, string> = { model: "Model call", search: "Search" };

// A value shown through format, or a dash when it is missing (a run that never started has no times).
function orDash<T>(value: T | null, format: (value: T) => string) {
  return value === null ? "–" : format(value);
}

// Saves the export through a temporary link, so the password stays in a header rather than a download URL.
async function download(password: string) {
  const url = URL.createObjectURL(await exportFeedback(password));
  const link = document.createElement("a");
  link.href = url;
  link.download = "feedback.json";
  link.click();
  URL.revokeObjectURL(url);
}

// Karim's monitoring page. The password stays in this page's memory only: not stored, not put in a URL.
export function DashboardPage() {
  const [password, setPassword] = useState("");
  const [figures, setFigures] = useState<Dashboard | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function open(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    try {
      const read = await fetchDashboard(password);
      setFigures(read);
      if (!read) setProblem("The password was not accepted.");
    } catch (error) {
      setFigures(null);
      setProblem(error instanceof DashboardLocked || error instanceof Paused ? error.message : "The dashboard could not be loaded. Please try again later.");
    }
  }

  const last = figures?.ingestion.last ?? null;

  return (
    <main className="dashboard">
      <h1>Dashboard</h1>
      <form onSubmit={open}>
        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="current-password" value={password}
          onChange={(e) => setPassword(e.target.value)} />
        <button type="submit" disabled={!password}>Open</button>
      </form>
      {problem && <p role="alert" className="notice">{problem}</p>}
      {figures && (
        <>
          <h2>Use</h2>
          <table aria-label="Use per day">
            <thead>
              <tr><th>Day (UTC)</th><th>Questions</th><th>Visitors</th><th>Returning</th></tr>
            </thead>
            <tbody>
              {figures.days.map((day) => (
                <tr key={day.day}>
                  <td>{day.day}</td><td>{day.questions}</td><td>{day.visitors}</td><td>{day.returning_visitors}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h2>Quality</h2>
          <table aria-label="Outcomes per day">
            <thead>
              <tr><th>Day (UTC)</th>{figures.outcome_kinds.map((kind) => <th key={kind}>{label(kind)}</th>)}</tr>
            </thead>
            <tbody>
              {figures.days.map((day) => (
                <tr key={day.day}>
                  <td>{day.day}</td>
                  {figures.outcome_kinds.map((kind) => <td key={kind}>{day.outcomes[kind] ?? 0}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
          {figures.days.length === 0 && <p>No questions recorded yet.</p>}
          <h2>Speed</h2>
          <table aria-label="Wait">
            <thead>
              <tr><th>Step</th><th>How many</th><th>Median</th><th>Slow case (95th percentile)</th></tr>
            </thead>
            <tbody>
              {[["Whole question", figures.speed.overall] as const,
                ...Object.entries(figures.speed.steps).map(([step, waits]) => [STEP_NAMES[step] ?? label(step), waits] as const)]
                .map(([name, waits]) => (
                  <tr key={name}>
                    <th scope="row">{name}</th><td>{waits.count}</td>
                    <td>{seconds(waits.median_seconds)}</td><td>{seconds(waits.p95_seconds)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
          <h2>Service</h2>
          <table aria-label="Service">
            <tbody>
              <tr><th scope="row">Questions a day</th><td>{figures.service.throughput.per_day ?? "–"}</td></tr>
              <tr><th scope="row">Questions an hour</th><td>{figures.service.throughput.per_hour ?? "–"}</td></tr>
              <tr>
                <th scope="row">Busiest hour (UTC)</th>
                <td>{figures.service.throughput.busiest_hour
                  ? `${figures.service.throughput.busiest_hour.hour.replace("T", " ")}:00, ${figures.service.throughput.busiest_hour.questions} questions`
                  : "–"}</td>
              </tr>
              <tr>
                <th scope="row">Error rate</th>
                <td>{percent(figures.service.errors.error_rate)} ({figures.service.errors.errors} of {figures.service.errors.ran} runs)</td>
              </tr>
              <tr>
                <th scope="row">Uptime</th>
                <td>{percent(figures.service.uptime.uptime)} ({figures.service.uptime.passed} of {figures.service.uptime.checks} health checks)</td>
              </tr>
              <tr>
                <th scope="row">Last health check (UTC)</th>
                <td>{figures.service.uptime.last_check
                  ? `${minute(figures.service.uptime.last_check)}, ${figures.service.uptime.last_ok ? "passed" : "failed"}`
                  : "–"}</td>
              </tr>
            </tbody>
          </table>
          <h2>Money</h2>
          <table aria-label="Spend against the cap">
            <tbody>
              <tr>
                <th scope="row">Spent today against the cap ({figures.spend_cap.day}, UTC)</th>
                <td>{figures.spend_cap.spent_usd === null
                  ? `Could not be read, so new questions are capped (cap $${figures.spend_cap.cap_usd.toFixed(2)})`
                  : `${dollars(figures.spend_cap.spent_usd)} of $${figures.spend_cap.cap_usd.toFixed(2)} `
                    + `(${percent(figures.spend_cap.spent_usd / figures.spend_cap.cap_usd)})`}</td>
              </tr>
            </tbody>
          </table>
          <table aria-label="Spend today">
            <tbody>
              <tr><th scope="row">Spent today ({figures.today.day}, UTC)</th><td>{dollars(figures.today.spend_usd)}</td></tr>
              <tr>
                <th scope="row">Cost per question</th>
                <td>{figures.today.cost_per_question_usd === null ? "–" : dollars(figures.today.cost_per_question_usd)}</td>
              </tr>
              {Object.entries(figures.today.spend_by_model).map(([model, amount]) => (
                <tr key={model}><th scope="row">{model}</th><td>{dollars(amount)}</td></tr>
              ))}
              {figures.today.unpriced_calls > 0 && (
                <tr><th scope="row">Calls without a cost</th><td>{figures.today.unpriced_calls}</td></tr>
              )}
            </tbody>
          </table>
          <table aria-label="Spend per day">
            <thead>
              <tr><th>Day (UTC)</th><th>Spend</th><th>Cost per question</th><th>By model</th></tr>
            </thead>
            <tbody>
              {figures.days.map((day) => (
                <tr key={day.day}>
                  <td>{day.day}</td>
                  <td>{dollars(day.spend_usd)}</td>
                  <td>{day.cost_per_question_usd === null ? "–" : dollars(day.cost_per_question_usd)}</td>
                  <td>{Object.entries(day.spend_by_model).map(([model, amount]) => `${model} ${dollars(amount)}`).join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h2>Routing</h2>
          <table aria-label="Escalations">
            <thead>
              <tr><th>Reason</th><th>Escalated</th><th>Ended cited</th></tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">All (of {figures.routing.ran} runs)</th>
                <td>{figures.routing.escalated}</td><td>{figures.routing.cited}</td>
              </tr>
              {Object.entries(figures.routing.by_reason).map(([reason, counts]) => (
                <tr key={reason}><th scope="row">{label(reason)}</th><td>{counts.escalated}</td><td>{counts.cited}</td></tr>
              ))}
            </tbody>
          </table>
          <h2>Ingestion</h2>
          {last === null ? <p>No ingestion run recorded yet.</p> : (
            <>
              <table aria-label="Last ingestion run">
                <tbody>
                  <tr><th scope="row">Started (UTC)</th><td>{orDash(last.started_at, minute)}</td></tr>
                  <tr><th scope="row">Ended (UTC)</th><td>{orDash(last.ended_at, minute)}</td></tr>
                  <tr>
                    <th scope="row">Status</th>
                    <td>{label(last.status)}{last.step && ` at ${last.step}`}{last.reason && `: ${last.reason}`}</td>
                  </tr>
                  <tr><th scope="row">Documents added</th><td>{last.documents_added ?? "–"}</td></tr>
                  <tr><th scope="row">Passages embedded</th><td>{last.passages_embedded ?? "–"}</td></tr>
                  <tr><th scope="row">Spend</th><td>{orDash(last.spend_usd, dollars)}</td></tr>
                </tbody>
              </table>
              <table aria-label="Added per source">
                <thead>
                  <tr><th>Source</th><th>Documents added</th><th>Documents checked</th><th>Files</th></tr>
                </thead>
                <tbody>
                  {Object.entries(last.added).map(([source, counts]) => (
                    <tr key={source}>
                      <th scope="row">{source}</th><td>{counts.documents ?? 0}</td><td>{counts.checked ?? 0}</td>
                      <td>{counts.files ?? 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          {figures.ingestion.failures.length > 0 && (
            <table aria-label="Recent ingestion failures">
              <thead>
                <tr><th>Started (UTC)</th><th>Status</th><th>Step</th><th>Reason</th></tr>
              </thead>
              <tbody>
                {figures.ingestion.failures.map((run, row) => (
                  <tr key={row}>
                    <td>{orDash(run.started_at, minute)}</td><td>{label(run.status)}</td>
                    <td>{run.step ?? "–"}</td><td>{run.reason ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {figures.ingestion.measured_runs.length > 0 && <StepMeasurements runs={figures.ingestion.measured_runs} />}
          <BriefingTrials password={password} publishing={figures.briefings.publishing}
            skipped={figures.briefings.skipped} trials={figures.briefings.trials} />
          <h2>Dated events waiting for an answer</h2>
          {figures.events.waiting.length === 0 ? (
            <p>{figures.events.listed_at ? "No events wait for an answer." : "No events listed yet."}</p>
          ) : (
            <table aria-label="Dated events waiting for an answer">
              <thead>
                <tr><th>Day</th><th>For</th><th>EIA's sentence</th><th>Document</th><th>Published</th><th>Availability</th><th>ID</th></tr>
              </thead>
              <tbody>
                {figures.events.waiting.map((event) => (
                  <tr key={event.id}>
                    <td>{event.year_stated ? event.day : `${event.day} (year inferred)`}</td>
                    <td>{event.commodities.map((code) => EVENT_SERIES[code] ?? code).join(" and ")}</td>
                    <td>{event.quote}</td>
                    <td><a href={event.url}>{event.title}</a></td>
                    <td>{event.published_on}</td><td>{label(event.availability)}</td><td>{event.id}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <h2>MCP server</h2>
          {figures.mcp.days.length === 0 ? <p>No MCP calls recorded yet.</p> : (
            <table aria-label="MCP calls per day">
              <thead>
                <tr>
                  <th>Day (UTC)</th><th>Calls</th><th>Callers</th>
                  {figures.mcp.kinds.map((kind) => <th key={kind}>{label(kind)}</th>)}
                  <th>Refusals</th><th>Errors</th><th>Spend</th>
                </tr>
              </thead>
              <tbody>
                {figures.mcp.days.map((day) => (
                  <tr key={day.day}>
                    <td>{day.day}</td><td>{day.calls}</td><td>{day.callers}</td>
                    {figures.mcp.kinds.map((kind) => <td key={kind}>{day.by_kind[kind] ?? 0}</td>)}
                    <td>{day.refusals}</td><td>{day.outcomes.error ?? 0}</td><td>{dollars(day.spend_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <h2>Feedback</h2>
          <button type="button" onClick={() => download(password).catch(() =>
            setProblem("The feedback could not be exported. Please try again later."))}>Export feedback</button>
          {figures.feedback.length === 0 ? <p>No feedback yet.</p> : (
            <table aria-label="Feedback">
              <thead>
                <tr><th>Finished (UTC)</th><th>Question</th><th>Reason</th><th>Diagnosis</th><th>Retry</th></tr>
              </thead>
              <tbody>
                {figures.feedback.map((item, row) => (
                  <tr key={row}>
                    <td>{minute(item.at)}</td><td>{item.question}</td><td>{item.reason}</td>
                    <td>{item.stage ? label(item.stage) : "–"}</td><td>{label(item.retry)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </main>
  );
}
