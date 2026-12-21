// The briefing trials on Karim's dashboard: each night's briefing before anyone else reads it, what its list considered,
// what it picked and set aside, what it cost, and his mark on it. Nothing here is on any public page.
import { useState, type FormEvent } from "react";
import { markTrial } from "../api";
import type { Trial, TrialMark } from "../types";
import { BriefingItems } from "./BriefingItems";

const STATES: Record<string, string> = {
  drafted: "Drafted", nothing_picked: "Nothing picked", nothing_researched: "No research counted",
  nothing_written: "Nothing written", all_dropped: "Every item dropped by the check", capped: "Stopped by the spend cap",
  failed: "Failed", started: "Did not finish", unreadable: "Could not be read",
};

// A night's spend to four places, or why it is unknown.
const cost = (trial: Trial) =>
  trial.cost?.dollars == null ? "unknown" : `$${trial.cost.dollars.toFixed(4)} of $${trial.cost.cap.toFixed(2)}`;

export function BriefingTrials({ password, publishing, skipped, trials }: {
  password: string; publishing: "on" | "off"; skipped: { file: string; problem: string }[]; trials: Trial[];
}) {
  return (
    <section aria-labelledby="trials">
      <h2 id="trials">Briefing trials</h2>
      <p>
        {publishing === "on"
          ? "Publishing is on: each night that drafts a briefing publishes it. Trials made while it was off stay private."
          : "Publishing is off: each night's briefing is a private trial, shown only here. Published briefings stay."}
        {" "}Switch with <code>deploy/aws/site.sh briefings on</code> or <code>off</code>.
      </p>
      {skipped.length > 0 && (
        <div className="notice" role="alert">
          <p>Published briefings left out of the public copy, since they are not whole briefings:</p>
          <ul>{skipped.map(each => <li key={each.file}>{each.file}: {each.problem}</li>)}</ul>
        </div>
      )}
      {trials.length === 0 && <p>No trial has been made yet.</p>}
      {trials.map(trial => <TrialView key={trial.night} password={password} trial={trial} />)}
    </section>
  );
}

function TrialView({ password, trial }: { password: string; trial: Trial }) {
  const { considered } = trial;
  return (
    <article className="trial" aria-label={`Trial of ${trial.day}`}>
      <h3>{trial.day} <span className="stamp">{trial.night}</span></h3>
      <p>
        {STATES[trial.state] ?? trial.state}{trial.failed_in && ` in ${trial.failed_in}`}
        {" · "}Cost {cost(trial)}
        {" · "}{trial.published ? "Published" : trial.publishing === "on" ? "Not published" : "Private: listed while publishing was off"}
      </p>
      {trial.error && <p className="notice">{trial.error}</p>}
      {trial.briefing && trial.briefing.items.length > 0
        ? <BriefingItems briefing={trial.briefing} items={trial.briefing.items} open followUp={false} />
        : <p>No briefing was drafted.</p>}
      <details>
        <summary>Considered: {considered.documents.length} documents, {considered.figures.length} figures,
          {" "}{considered.outlook_changes.length} outlook changes, {considered.left_out.length} left out</summary>
        <ul>
          {considered.documents.map(each => <li key={each.id}>{each.publisher} · {each.title ?? each.id}</li>)}
          {considered.figures.map(each => <li key={each.id}>Figure {each.id}{each.new ? " (new)" : ""}</li>)}
          {considered.outlook_changes.map(each => <li key={each.id}>Outlook change · {each.headline ?? each.id}</li>)}
          {considered.left_out.map(each => <li key={each.id}>Left out ({each.rule}) · {each.title ?? each.id}</li>)}
        </ul>
      </details>
      <details>
        <summary>Picked: {trial.picked.length}</summary>
        <ul>
          {trial.picked.map(pick => (
            <li key={pick.id}>{pick.id}: {pick.development} <em>{pick.question}</em> (rests on {pick.rests_on.join(", ")})</li>
          ))}
        </ul>
      </details>
      <details>
        <summary>Dropped: {trial.dropped.length}</summary>
        <ul>
          {trial.dropped.map((each, n) => (
            <li key={n}>{each.stage} · {each.what}: {each.reason}{each.sentences?.length ? ` (“${each.sentences.join(" ")}”)` : ""}</li>
          ))}
        </ul>
      </details>
      <MarkForm password={password} night={trial.night} saved={trial.mark} />
    </article>
  );
}

/** Good or not, with a reason; saved in the private briefing store, and shown again when the dashboard reopens. */
function MarkForm({ password, night, saved }: { password: string; night: string; saved: TrialMark | null }) {
  const [mark, setMark] = useState(saved);
  const [good, setGood] = useState<boolean | null>(saved?.good ?? null);
  const [reason, setReason] = useState(saved?.reason ?? "");
  const [problem, setProblem] = useState<string | null>(null);
  const name = `mark-${night}`;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (good === null) return;
    setProblem(null);
    try {
      setMark(await markTrial(password, night, good, reason));
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The mark could not be saved.");
    }
  }

  return (
    <form onSubmit={save} aria-label={`Mark the trial of ${night}`}>
      <fieldset>
        <legend>Your mark</legend>
        <label><input type="radio" name={name} checked={good === true} onChange={() => setGood(true)} /> Good</label>
        <label><input type="radio" name={name} checked={good === false} onChange={() => setGood(false)} /> Not good</label>
      </fieldset>
      <label htmlFor={`${name}-reason`}>Reason</label>
      <textarea id={`${name}-reason`} rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
      <button type="submit" disabled={good === null || !reason.trim()}>Save the mark</button>
      {mark && <p role="status">Marked {mark.good ? "good" : "not good"} on {mark.marked_at.slice(0, 16).replace("T", " ")}.</p>}
      {problem && <p role="alert" className="notice">{problem}</p>}
    </form>
  );
}
