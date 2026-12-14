import { useState, type FormEvent } from "react";
import { fetchDashboard } from "./api";
import type { Dashboard } from "./types";

// "citation_failure" as "Citation failure".
const label = (kind: string) => kind.charAt(0).toUpperCase() + kind.slice(1).replaceAll("_", " ");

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
    } catch {
      setFigures(null);
      setProblem("The dashboard could not be loaded. Please try again later.");
    }
  }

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
        </>
      )}
    </main>
  );
}
