import type { CSSProperties } from "react";
import { dayName, monthName } from "../chart/model";
import { figure } from "./display";
import type { Change, EditionEntry } from "./types";

export function EditionTimeline({ editions, current, onChange }: {
  editions: EditionEntry[]; current: number; onChange: (edition: string) => void;
}) {
  const stop = editions[current];
  // Sample at most four intervals. Keep the central tick on a narrow timeline.
  const last = editions.length - 1;
  const intervals = Math.min(4, last);
  const label = `${monthName(stop.edition)}, released ${dayName(stop.released_on)}`;
  function move(i: number) {
    if (editions[i] && i !== current) onChange(editions[i].edition);
  }
  return (
    <section className="edition-track" aria-label="Time machine">
      <div className="track-label">
        <strong>{label}</strong>
        <span>{current + 1} of {editions.length}</span>
      </div>
      <div className="track-input">
        <button type="button" aria-label="Previous edition" disabled={!current} onClick={() => move(current - 1)}>←</button>
        <input type="range" aria-label="Edition timeline" min={0} max={editions.length - 1} step={1}
          value={current} aria-valuetext={label} disabled={editions.length < 2}
          onChange={event => move(Number(event.target.value))}
          onKeyDown={event => {
            const delta = { ArrowRight: 1, ArrowLeft: -1, ArrowUp: 1, ArrowDown: -1 }[event.key];
            if (delta === undefined) return;
            event.preventDefault();
            move(current + delta);
          }} />
        <button type="button" aria-label="Next edition" disabled={current === editions.length - 1}
          onClick={() => move(current + 1)}>→</button>
      </div>
      <div className="track-label track-scale" aria-hidden="true">
        <span>{monthName(editions[0].edition, "short")}</span>
        {Array.from({ length: Math.max(0, intervals - 1) }, (_, i) => {
          const index = Math.round(last * (i + 1) / intervals);
          const middle = i + 1 === Math.ceil(intervals / 2);
          return <span className={middle ? "track-tick middle" : "track-tick"} key={index}
            style={{ "--at": index / last } as CSSProperties}>{monthName(editions[index].edition, "short")}</span>;
        })}
        {last > 0 && <span>{monthName(editions[last].edition, "short")}</span>}
      </div>
    </section>
  );
}

const kinds = { revision: "Revision", realisation: "Realisation", correction: "Correction" };

export function EditionChanges({ previous, changes, unit, selected, onSelect }: {
  previous: string; changes: Change[]; unit: string; selected: string | null; onSelect: (month: string) => void;
}) {
  return (
    <section className="edition-changes" aria-labelledby="changes-heading">
      <h2 id="changes-heading">Changes since {monthName(previous)}</h2>
      {changes.length === 0 ? <p>No changes in the selected years.</p> : (
        <>
          <p>Each ring marks a change. Select a month to check the two cells. Changes are in {unit}.</p>
          <div className="change-options">
            {changes.map(change => (
              <button type="button" key={change.period} aria-pressed={selected === change.period}
                onClick={() => onSelect(change.period)}>
                {kinds[change.kind]} · {monthName(change.period)}
                <strong>{figure(change.size, true)}</strong>
              </button>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
