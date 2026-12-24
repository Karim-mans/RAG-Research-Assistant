import type { MeasuredRun, MeasuredStep } from "./types";

type Figure = "seconds" | "peak_memory_bytes" | "peak_swap_bytes" | "least_free_bytes" | "least_disk_bytes";

// Two decimals of a GB (a billion bytes): the server has 2 GB of memory, so 10 MB is as fine as matters.
const gigabytes = (bytes: number) => `${(bytes / 1e9).toFixed(2)} GB`;

// Seconds under two minutes, else minutes.
const duration = (seconds: number) =>
  seconds < 120 ? `${Math.round(seconds * 10) / 10} s` : `${Math.round(seconds / 6) / 10} min`;

const TABLES: { name: string; figure: Figure; show: (value: number) => string;
                limit?: { name: string; of: "memory_bytes" | "swap_bytes" } }[] = [
  { name: "Time per step", figure: "seconds", show: duration },
  { name: "Peak memory per step", figure: "peak_memory_bytes", show: gigabytes,
    limit: { name: "Server's memory", of: "memory_bytes" } },
  { name: "Peak swap per step", figure: "peak_swap_bytes", show: gigabytes,
    limit: { name: "Server's swap", of: "swap_bytes" } },
  { name: "Least memory and swap left per step", figure: "least_free_bytes", show: gigabytes },
  { name: "Least room left on the data disk per step", figure: "least_disk_bytes", show: gigabytes },
];

const label = (step: string) => step.charAt(0).toUpperCase() + step.slice(1).replaceAll("_", " ");

function heading(run: MeasuredRun) {
  const started = run.started_at?.slice(0, 16).replace("T", " ") ?? "–";
  return run.status === "succeeded" ? started : `${started} (${run.status})`;
}

// A missing figure is never shown as zero: the step did not run, the run ended in it, or the machine has no such figure.
// A finished step always has its time, so another figure it lacks is one that runs did not record yet.
function cell(step: MeasuredStep | undefined, figure: Figure, show: (value: number) => string) {
  const value = step?.[figure];
  if (typeof value === "number") return show(value);
  if (!step || step.outcome === "not run") return "–";
  return value === null || step.seconds !== undefined ? "Not read" : "Not finished";
}

// What each step of the last nightly runs took, one column per run, to see where the time goes and how near the
// server came to running out of memory or disk.
export function StepMeasurements({ runs }: { runs: MeasuredRun[] }) {
  const steps = [...new Set(runs.flatMap((run) => run.steps.map((step) => step.step)))];
  const reasons = [...new Set(runs.flatMap((run) => run.steps.flatMap((step) => Object.values(step.unread ?? {}))))];
  return (
    <>
      <h3>What each step took (runs by start time, UTC)</h3>
      {TABLES.map(({ name, figure, show, limit }) => (
        <table key={name} aria-label={name} className="measurements">
          <caption>{name}</caption>
          <thead>
            <tr><th>Step</th>{runs.map((run, column) => <th key={column}>{heading(run)}</th>)}</tr>
          </thead>
          <tbody>
            {steps.map((step) => (
              <tr key={step}>
                <th scope="row">{label(step)}</th>
                {runs.map((run, column) => (
                  <td key={column}>{cell(run.steps.find((entry) => entry.step === step), figure, show)}</td>
                ))}
              </tr>
            ))}
            {limit && (
              <tr>
                <th scope="row">{limit.name}</th>
                {runs.map((run, column) => {
                  const total = run.machine?.[limit.of];
                  return <td key={column}>{typeof total === "number" ? gigabytes(total) : "Not read"}</td>;
                })}
              </tr>
            )}
          </tbody>
        </table>
      ))}
      {reasons.map((reason) => <p key={reason}>Not read: {reason}.</p>)}
    </>
  );
}
