import { useEffect, useRef, useState } from "react";
import { followRun, Paused } from "../api";
import { AnswerStatus, AnswerView } from "../AnswerView";
import { dayName, monthName } from "../chart/model";
import { Feedback } from "../Feedback";
import { ShareLink } from "../ShareLink";
import { LoadProblem } from "../LoadProblem";
import { UNREACHABLE, type Investigations } from "./investigations";
import { MAY_BE_SHARED } from "../home/AskBox";
import { Steps } from "../Steps";
import type { Answer, Step } from "../types";
import type { ChangeKind, ForecastSeriesFile, SeriesEdition } from "./types";

function displayed({ released_on, file_name, sheet, values }: SeriesEdition, month: string) {
  const point = values.find(v => v.period === month);
  return point && { released_on, file_name, sheet, cell: point.cell, value: point.value };
}

export type Target = {
  expected_cells: NonNullable<ReturnType<typeof displayed>>[];
  series_id: string; target_period: string; kind: ChangeKind | "forecast_error";
  from_edition: string; to_edition: string; expected_cutoff: string;
};

/** Offers each change the page shows at the month. `linkedOutcome` is the edition of the outcome a shared explanation
 * compared the forecast with: that error is then offered first. */
export function Investigate({ investigations, file, month, focus, comparisons, revealed, linkedOutcome }: {
  file: ForecastSeriesFile; month: string; focus: SeriesEdition; comparisons: SeriesEdition[]; revealed: boolean;
  investigations: Investigations;
  linkedOutcome: string | null;
}) {
  const [picked, select] = useState<number | null>(null);
  const choices: { target: Target; label: string }[] = [];
  function add(kind: Target["kind"], from: string, to: string, name: string) {
    const older = file.editions.find(e => e.edition === from);
    const newer = file.editions.find(e => e.edition === to);
    if (!older || !newer || older.released_on > newer.released_on) return;
    const before = displayed(older, month);
    const after = displayed(newer, month);
    if (!before || !after) return;
    choices.push({
      target: { series_id: file.series.id, target_period: month, kind, from_edition: from, to_edition: to,
        expected_cutoff: newer.released_on, expected_cells: [before, after] },
      label: name + " · " + monthName(from, "short") + " → " + monthName(to, "short"),
    });
  }
  const change = file.changes.find(c => c.period === month && c.to_edition === focus.edition);
  if (change) add(change.kind, change.from_edition, change.to_edition,
    change.kind[0].toUpperCase() + change.kind.slice(1));
  if (revealed) for (const { edition } of [focus, ...comparisons]) {
    const error = file.errors.find(e => e.edition === edition && e.period === month);
    if (!error) continue;
    add("forecast_error", edition, error.latest.edition, "Error vs latest");
    // As on the rest of the page: a first-reported outcome is offered only when its value differs from the latest.
    if (error.first_reported.edition !== error.latest.edition && error.first_reported.error !== error.latest.error)
      add("forecast_error", edition, error.first_reported.edition, "Error vs first reported");
  }
  if (!choices.length) return null;
  if (investigations.status === "unreachable") return (
    <section className="investigate" aria-label="Investigation">
      <LoadProblem error={investigations.error} otherwise={UNREACHABLE} />
    </section>
  );
  if (investigations.status === "paused") return (
    <section className="investigate" aria-label="Investigation"><p role="status">{investigations.message}</p></section>
  );
  if (investigations.status !== "available") return null;
  // Each new edition becomes the latest outcome's, so an older link falls back to the forecast's first error.
  const errors = choices.filter(({ target }) => target.kind === "forecast_error" && target.from_edition === focus.edition);
  const linked = linkedOutcome ? errors.find(({ target }) => target.to_edition === linkedOutcome) ?? errors[0] : undefined;
  const choice = picked ?? (linked ? choices.indexOf(linked) : 0);
  return (
    <section className="investigate" aria-label="Investigation">
      {choices.length === 1 ? <strong>{choices[0].label}</strong> :
        <label>Change to investigate
          <select value={choice} onChange={event => select(Number(event.target.value))}>
            {choices.map(({ label }, i) => <option key={label} value={i}>{label}</option>)}
          </select>
        </label>}
      <Inquiry key={choice} target={choices[choice].target} />
    </section>
  );
}

/** Whether the server has no run with this ID (a 404); a failed request leaves the run presumed alive. */
async function runIsGone(id: string) {
  try {
    return (await fetch(`/api/runs/${encodeURIComponent(id)}`)).status === 404;
  } catch {
    return false;
  }
}

/** The ID of the change's saved explanation, or null: looking starts no run and uses no question. */
async function findSaved(target: Target, signal: AbortSignal): Promise<string | null> {
  const response = await fetch("/api/investigations/saved", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(target), signal,
  });
  return response.ok ? (await response.json()).id : null;
}

/** One change's investigation: the notice of what it costs, progress, the answer and follow-ups. A saved
 * explanation shows at once, and the button is offered only without one. Also used by the Latest changes cards,
 * which show a cited answer their own way (onAnswer returns true) and offer no follow-up. */
export function Inquiry({ target, action = "Investigate this change", onAnswer, followUps = true }: {
  target: Target; action?: string; onAnswer?: (id: string, answer: Answer) => boolean; followUps?: boolean;
}) {
  const [looking, setLooking] = useState(true);
  const [result, show] = useState<{ id: string; answer: Answer } | null>(null);
  const [question, edit] = useState("");
  const [busy, setBusy] = useState(false);
  const [steps, progress] = useState<Step[]>([]);
  const [notice, warn] = useState("");
  // The investigation and its latest follow-up are remembered apart, so a follow-up never replaces it.
  const storageKey = "investigation:" + JSON.stringify(target);
  const keys = { investigation: storageKey, followUp: storageKey + ":follow-up" };
  const read = (key: string) => { try { return sessionStorage.getItem(key); } catch { return null; } };
  const [resume, remember] = useState(() => ({ investigation: read(keys.investigation), followUp: read(keys.followUp) }));
  async function ask(kind: "investigation" | "followUp", text?: string, existing?: string | null) {
    if (busy) return;
    const key = keys[kind];
    const keep = (id: string | null) => {
      remember(previous => ({ ...previous, [kind]: id }));
      try {
        if (id) sessionStorage.setItem(key, id);
        else sessionStorage.removeItem(key);
      } catch { /* Storage may be blocked. */ }
    };
    setBusy(true);
    warn("");
    progress([{ step: "start" }]);
    let id = existing ?? undefined;
    try {
      if (!id) {
        const response = await fetch(text ? "/api/investigations/follow-up" : "/api/investigations", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(text ? { ...target, question: text } : target),
        });
        const body = await response.json();
        if (!response.ok || !body.id) {
          warn(body.message || "This change cannot be investigated right now.");
          return;
        }
        id = String(body.id);
        keep(id);
      }
      // A finished run replays its result here too, including refusals that have no public link.
      let answer: Answer | undefined;
      let problem = "";
      const ended = await followRun(id, event => {
        if (event.event === "progress") {
          const step = event.data;
          progress(previous => step.step === "start" ? [step] : [...previous, step]);
        } else if (event.event === "answer") answer = event.data;
        else if (event.event === "claim" && answer) answer.claims.push(event.data);
        else if (event.event === "end" && event.data.status === "failed") problem = event.data.message;
      });
      if (problem) {
        if (read(key) === id) keep(null);
        else remember(previous => ({ ...previous, [kind]: null }));
        return warn(problem);
      }
      if (!ended || !answer) throw new Error();
      if (!onAnswer?.(id, answer)) show({ id, answer });
      if (kind === "followUp") edit("");
    } catch (error) {
      if (error instanceof Paused) return warn(error.message);  // the run's ID is kept, to resume afterwards
      if (!id) return warn("Could not start the investigation. Your chart is still available.");
      // A dropped connection does not end the run: its ID is kept so Resume picks it up without another question.
      // Only a run the server no longer knows is forgotten, so a new investigation can be started.
      if (await runIsGone(id)) {
        keep(null);
        warn("This investigation is no longer available. You can start it again.");
      } else {
        keep(id);
        warn(`The connection was lost. Press Resume to carry on; it uses no extra question.`);
      }
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    const controller = new AbortController();
    // Wait until the visitor rests on a point, so moving along the chart does not use up the looks a minute allows.
    const wait = setTimeout(async () => {
      // A look that fails leaves the button, which finds the same explanation.
      const id = await findSaved(target, controller.signal).catch(() => null);
      if (controller.signal.aborted) return;
      if (id) await ask("investigation", undefined, id);
      setLooking(false);
    }, 250);
    return () => { clearTimeout(wait); controller.abort(); };
    // The key names the target; the object itself is new on every render.
  }, [storageKey]);
  const shown = result?.id;
  // The button goes when its answer comes, so the keyboard's place moves on to the answer; anyone who has moved elsewhere
  // on the page meanwhile stays there.
  const place = useRef<HTMLDivElement>(null);
  const pressed = useRef(false);
  useEffect(() => {
    if (shown && pressed.current && document.activeElement === document.body) place.current?.focus({ preventScroll: true });
    pressed.current = false;
  }, [shown]);
  function start(id?: string | null) {
    pressed.current = true;
    void ask("investigation", undefined, id);
  }
  const canResume = (id: string | null) => id && !busy && id !== shown;
  if (looking) return <p>Looking for a saved explanation…</p>;
  return <>
    <AnswerStatus answer={busy ? null : result && result.answer} />
    {!result && <p>Evidence through {dayName(target.expected_cutoff)}. Saved explanations are free.
      A new investigation uses one daily question.</p>}
    {result && <div key={result.id} ref={place} tabIndex={-1}>
      <p>{result.answer.title}</p>
      {result.answer.follow_up_to && <p>A follow-up to “{result.answer.follow_up_to}”</p>}
      <AnswerView askId={result.id} answer={result.answer} />
      {result.answer.kind === "answer" && <ShareLink id={result.id} />}
      {["answer", "refusal", "citation_failure"].includes(result.answer.kind) && <Feedback askId={result.id} />}
    </div>}
    {busy && <Steps steps={steps} />}
    {notice && <p role="alert">{notice}</p>}
    {!result && (canResume(resume.investigation)
      ? <button type="button" onClick={() => start(resume.investigation)}>Resume investigation</button>
      : <button type="button" aria-disabled={busy} onClick={() => start()}>{action}</button>)}
    {result && followUps && canResume(resume.followUp) &&
      <button type="button" onClick={() => ask("followUp", undefined, resume.followUp)}>Resume follow-up</button>}
    {result && followUps && <form onSubmit={event => { event.preventDefault(); if (question.trim()) void ask("followUp", question.trim()); }}>
      <label>Follow-up question
        <textarea maxLength={500} required disabled={busy} value={question} onChange={event => edit(event.target.value)} />
      </label>
      <p>Uses one daily question and the same chart figures and cutoff. Previous answers are not included. {MAY_BE_SHARED}</p>
      <button aria-disabled={busy || !question.trim()}>Ask follow-up</button>
    </form>}
  </>;
}
