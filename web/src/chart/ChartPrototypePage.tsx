// A page to try the forecast chart before the forecast data exists: Henry Hub as six STEO editions printed it, with
// the edition timeline, earlier editions, the outcome and point details. Reached only at /prototype/chart.
import { useState } from "react";
import { ForecastChart } from "./ForecastChart";
import { dollars, forecastError, kind, monthName, outcomes } from "./model";
import { HENRY_HUB } from "./sample";
import type { SampleEdition } from "./types";
import "./chart.css";

const UNIT = "Henry Hub spot price, dollars per MMBtu";

export function ChartPrototypePage({ editions = HENRY_HUB }: { editions?: SampleEdition[] }) {
  const [focus, setFocus] = useState(1);
  const [showEarlier, setShowEarlier] = useState(true);
  const [showOutcome, setShowOutcome] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const edition = editions[focus];

  return (
    <div className="ledger">
      <header className="band">
        <h1>How EIA’s Henry Hub forecast moved, edition by edition</h1>
        <p>
          Move through six editions of the Short-Term Energy Outlook, show the earlier ones behind, and reveal what
          happened. Tap any month for the spreadsheet cell it came from.
        </p>
      </header>
      <main className="chart-page">
        <ForecastChart
          editions={editions}
          focus={focus}
          overlays={showEarlier ? editions.map((_, i) => i).filter((i) => i < focus) : []}
          showOutcome={showOutcome}
          unit={UNIT}
          selected={selected}
          onSelect={setSelected}
        />
        <Key />
        <div className="chart-controls">
          <EditionTimeline editions={editions} focus={focus} onChange={setFocus} />
          <label className="toggle">
            <input type="checkbox" checked={showEarlier} onChange={(e) => setShowEarlier(e.target.checked)} />
            Show earlier editions
          </label>
          <label className="toggle">
            <input type="checkbox" checked={showOutcome} onChange={(e) => setShowOutcome(e.target.checked)} />
            Show what happened
          </label>
        </div>
        <PointDetails edition={edition} newest={editions[editions.length - 1]} month={selected} />
        <p className="sample-note">
          Prototype with a hand-made sample: values copied from each edition’s tables workbook (sheet 2tab, row 26,
          series NGHHUUS). The Explorer will read the full archive.
        </p>
      </main>
    </div>
  );
}

function EditionTimeline({ editions, focus, onChange }: { editions: SampleEdition[]; focus: number; onChange: (i: number) => void }) {
  return (
    <div className="timeline">
      <label htmlFor="edition">
        Edition: <b>{editions[focus].name}</b>
      </label>
      <input
        id="edition"
        type="range"
        min={0}
        max={editions.length - 1}
        step={1}
        value={focus}
        aria-valuetext={editions[focus].name}
        onChange={(e) => onChange(Number(e.target.value))}
        // Browsers move a range with the arrow keys by themselves; doing it here too keeps one edition per press
        // everywhere, including the page tests.
        onKeyDown={(e) => {
          const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key];
          if (step === undefined) return;
          e.preventDefault();
          onChange(Math.min(editions.length - 1, Math.max(0, focus + step)));
        }}
      />
      <ol className="ticks" aria-hidden="true">
        {editions.map((e) => (
          <li key={e.id}>{monthName(e.id, "short")}</li>
        ))}
      </ol>
    </div>
  );
}

function PointDetails({ edition, newest, month }: { edition: SampleEdition; newest: SampleEdition; month: string | null }) {
  const point = edition.points.find((p) => p.month === month);
  const error = month ? forecastError(edition, month, newest) : null;
  const outcome = outcomes(newest).find((p) => p.month === month);
  return (
    <section className="point-details" aria-label="Point details" aria-live="polite">
      {!point ? (
        <p>Pick a month on the line to see where its value comes from.</p>
      ) : (
        <>
          <h2>
            {monthName(point.month)}: {dollars(point.value)} per MMBtu
          </h2>
          <dl>
            <dt>Kind</dt>
            <dd>
              {kind(edition, point.month) === "history" ? "History" : "Forecast"} in the {edition.name} edition
            </dd>
            <dt>Edition</dt>
            <dd>
              {edition.name}, modelling finished {edition.modelled}
            </dd>
            <dt>Cell</dt>
            <dd>
              {edition.file}, sheet 2tab, cell {point.cell}
            </dd>
            {error !== null && outcome && (
              <>
                <dt>Outcome</dt>
                <dd>
                  {dollars(outcome.value)} in the {newest.name} edition; forecast error {error >= 0 ? "+" : "−"}
                  {dollars(Math.abs(error))}
                </dd>
              </>
            )}
            <dt>Source</dt>
            <dd>
              <a href="https://www.eia.gov/outlooks/steo/outlook.php">EIA Short-Term Energy Outlook</a>
            </dd>
          </dl>
        </>
      )}
    </section>
  );
}

function Key() {
  const marks = [
    ["history", "History"],
    ["forecast", "Forecast"],
    ["earlier", "Earlier editions"],
    ["outcome", "What happened"],
    ["edition-marker", "Edition’s last month of history"],
  ];
  return (
    <ul className="chart-key">
      {marks.map(([mark, label]) => (
        <li key={mark}>
          <svg width="28" height="10" aria-hidden="true">
            <line className={mark} x1="0" x2="28" y1="5" y2="5" />
          </svg>
          {label}
        </li>
      ))}
    </ul>
  );
}
