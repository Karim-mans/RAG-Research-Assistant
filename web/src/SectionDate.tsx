// When a section last changed, when its sources were last checked, and how the last nightly run went for it. Each section
// has its own: a monthly outlook and tonight's documents have no date in common.
import { dayName } from "./chart/model";
import { useFile, usePublication } from "./publication";

/** A section's name in both files (SECTIONS in scripts/daily/sections.py). */
type SectionName = "explorer" | "forecast_changes" | "new_documents" | "news" | "briefing"
  | "inflation_uk" | "inflation_us" | "rates_uk" | "rates_us";

// The publication's own dates, which a rollback brings back with the data.
type ChangeDates = { format: string; changed: Record<string, string | null> };

// Written at the end of every nightly run, whatever its result, and moved by no rollback.
type Status = { format: string; sections: Record<string, Run> };
type Run = { state: string; checked_at: string | null; changed_at: string | null };

export const STATES: Record<string, [label: string, note?: string]> = {
  updated: ["Updated"],
  nothing_new: ["Nothing new"],
  partly_updated: ["Partly updated", "Some of its sources could not be checked."],
  partly_checked: ["Partly checked", "Nothing new in the sources read; some could not be checked."],
  failed: ["Update failed", "This is the last good version."],
  held: ["No new version", "None was written this time."],
  late: ["Late", "Its sources have not been checked for more than 36 hours."],
  earlier: ["Earlier version"],
};

// One missed night plus a margin. A run that is killed writes nothing, so only its silence tells.
export const LATE_MS = 36 * 3600 * 1000;

function shownState({ state, checked_at, changed_at }: Run, changed: string | null) {
  if (checked_at && Date.now() - Date.parse(checked_at) > LATE_MS) return "late";
  // The last run served something newer than what this page was given: it was rolled back since.
  if (changed && changed_at && changed < changed_at) return "earlier";
  // A run killed after its switch left its data and no status, so the status is of the run before.
  if (changed && (!changed_at || changed > changed_at)) return "updated";
  return state;
}

/** A section's entry in either file. In files from before each country had its own, that of its whole page. */
const entryOf = <T,>(entries: Record<string, T> | undefined, section: SectionName): T | undefined =>
  entries?.[section in entries ? section : section.replace(/_u[ks]$/, "")];

/** How the last nightly run went for a section kept outside the publications (the briefing): its state as a page shows
 * it, late included, and when its sources were last checked. Undefined while the status loads, null when it names no
 * such section. */
export function useSectionRun(section: SectionName): { state: string; checked_at: string | null } | null | undefined {
  const status = useFile<Status>(usePublication().status, "status.json");
  if (status.data === undefined && status.error === undefined) return undefined;
  const run = entryOf(status.data?.sections, section);
  // No change date: such a section's data shows its own (a briefing its day), and no rollback moves it.
  return run ? { state: shownState(run, null), checked_at: run.checked_at } : null;
}

/** Whether the last update read the section's sources, so that an empty list means nothing new. Not while its state loads,
 * so no page says so above a line that then says the update failed. A site without a status has nothing against it. */
export function useWasRead(section: SectionName) {
  const run = useSectionRun(section);
  return run !== undefined && run?.state !== "failed" && run?.state !== "late";
}

/** `built` is the date of the section's own file, for a publication from before there were change dates. `hidden` says
 * that the last change may be one the page leaves out (permitted.py): then it names only the checks. */
export function SectionDate({ section, built = null, hidden = false }: { section: SectionName; built?: string | null; hidden?: boolean }) {
  const publication = usePublication();
  const dates = useFile<ChangeDates>(publication.load, "sections.json");
  const status = useFile<Status>(publication.status, "status.json");
  const settled = [dates, status].every(({ data, error }) => data !== undefined || error !== undefined);
  // The line keeps its place while it loads, so nothing below it moves.
  if (!settled) return <p className="section-date" aria-hidden="true">&nbsp;</p>;
  const changed = entryOf(dates.data?.changed, section) ?? built;
  const run = entryOf(status.data?.sections, section);
  const state = run && shownState(run, changed);
  const [label, note] = (state && !(hidden && state === "updated") && STATES[state]) || [];
  const facts = [
    changed && !hidden && `Last change ${dayName(changed.slice(0, 10))}`,
    run?.checked_at && `Last checked ${dayName(run.checked_at.slice(0, 10))}, ${run.checked_at.slice(11, 16)} UTC`,
  ].filter(Boolean).join(" · ");
  return (
    <p className="section-date">
      {label && <><strong>{label}</strong>{" "}</>}
      {note && note + " "}
      {facts}
    </p>
  );
}
