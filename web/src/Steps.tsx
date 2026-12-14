import type { Search, Step } from "./types";

// What the assistant is doing while a run works; only the API's step names and safe labels are shown.
export function Steps({ steps }: { steps: Step[] }) {
  const lines = steps.flatMap(describe);
  return (
    <ol className="steps" aria-label="Progress" aria-live="polite">
      {lines.map((line, i) => (
        <li key={i} className={i === lines.length - 1 ? "current" : undefined}>{line}</li>
      ))}
    </ol>
  );
}

function describe(step: Step): string[] {
  switch (step.step) {
    case "start":
      return ["Reading the question"];
    case "search":
      return step.searches.map(searching);
    case "read":
      return ["Reading a passage in context"];
    case "check":
      return ["Checking the quotes against the sources"];
    case "investigate":
      return ["Investigating the answer against your reason"];
    case "retry":
      return ["Looking again with the investigator's hint"];
  }
}

function searching({ publisher, months }: Search) {
  const where = publisher ?? "all publishers";
  return months.length ? `Searching ${where} for ${months.map(monthName).join(", ")}` : `Searching ${where}`;
}

function monthName(month: string) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number - 1)).toLocaleString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
}
