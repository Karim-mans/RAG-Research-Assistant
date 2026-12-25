// The replay: what EIA's outlook expected for one month, one edition at a time in the order they came out, as it was known
// at each. Everything comes from the Forecast Explorer's ready-made files (docs/forecast-files.md). The page is drawn from
// the steps reached alone: nothing it holds may tell of a later step, or of what happened before the visitor asks. Dated
// events (docs/dated-events.md) are narrowed to the step by eventsAt before any part of the page is given them.
import { useEffect, useRef, useState } from "react";
import { dayName, monthName } from "../chart/model";
import { DEFAULT_VISIBILITY, EVENTS_FILE, EVENTS_FORMAT, eventsAt, type ApprovedEvent, type EventsFile,
  type Reason } from "../datedEvents";
import { asChartOutcome, unitFormat } from "../forecast/display";
import { editionPath } from "../forecast/explorerView";
import { errorText } from "../forecast/ForecastErrors";
import { useInvestigations } from "../forecast/investigations";
import { isOff, notShown, useNotices } from "../forecast/notices";
import type { ForecastIndex, ForecastSeriesFile } from "../forecast/types";
import { ViewLink } from "../forecast/ViewLink";
import { attempt, Part } from "../Part";
import { NotPublished, useFile, usePublication, type Load } from "../publication";
import { PRESS_MS, STEP_MS, still } from "./glide";
import { EventList, PickedEvent, type EventsState } from "./EventList";
import { readReplay, REPLAY_SERIES, replayPath, resolveReplay, type Place, type ReplayStep } from "./replay";
import { ReplayChart } from "./ReplayChart";
import { finite, known } from "../known";
import "../chart/chart.css";
import "../forecast/explorer.css";
import "./replay.css";

const FEW_EVENTS = 10;  // below this, looking back says that few dated events were approved for the series

export function ReplayPage({ load: given }: { load?: Load }) {
  const published = usePublication();
  const load = given ?? published.load;
  const [requested, setPlace] = useState(() => readReplay(location.search));
  const { data: index, error: failed } = useFile<ForecastIndex>(load, "index.json");
  const notices = useNotices(load);
  const offered = REPLAY_SERIES.flatMap(id => index?.series.find(s => s.id === id) ?? []);
  const entry = notices
    ? offered.find(s => s.id === requested.series) ?? offered.find(s => !isOff(notices, s.id)) ?? offered[0]
    : undefined;
  const off = Boolean(entry && notices && isOff(notices, entry.id));
  // An address for another series, or for none, says nothing about a step or an outcome of this one.
  const place = requested.series === entry?.id ? requested : { ...requested, step: null, revealed: false };
  const { data: file, error: unread } = useFile<ForecastSeriesFile>(load, off ? undefined : entry?.file);
  // Null inside when the file has no month to replay; null itself when the file is damaged, which counts as unread.
  const resolved = file && index && attempt(() => ({ label: known(file.series.label), found: resolveReplay(place, file, index.editions) }));
  const found = resolved?.found;
  const missing = unread || resolved === null;
  const events = seriesEvents(useFile<EventsFile>(load, EVENTS_FILE), entry?.id);

  let content;
  if (failed || (index && !offered.length)) {
    content = <p role="alert">The forecast data is not available yet. Please try again later.</p>;
  } else if (!index || !entry) {
    content = <p className="loading">Loading the forecast data…</p>;
  } else {
    content = (
      <>
        <div className="chart-controls explorer-controls replay-choice">
          <label className="field">
            Series
            <select value={entry.id} onChange={e => setPlace({ ...requested, series: e.target.value, step: null, revealed: false })}>
              {offered.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}
            </select>
          </label>
          {found && (
            <label className="field">
              Month being forecast
              <select value={found.month}
                onChange={e => setPlace({ ...requested, series: entry.id, month: e.target.value, step: null, revealed: false })}>
                {found.months.map(month => <option key={month} value={month}>{monthName(month)}</option>)}
              </select>
            </label>
          )}
        </div>
        {off ? <p role="status">{notShown(entry.label)} Please choose another series.</p>
          : missing ? <p role="alert">{entry.label} is not available yet. Please try again later or choose another series.</p>
          : file && found ? (
            <Part name="The replay"><Replay file={file} found={found} place={place} events={events} onChange={setPlace} /></Part>
          )
          : file ? <p role="status">No month of {entry.label} has been forecast by two editions yet.</p>
          : <p className="loading">Loading {entry.label}…</p>}
      </>
    );
  }
  return (
    <main className="ledger">
      <header className="band">
        <h1>Forecast replay</h1>
        <p>Pick a month and follow what the EIA expected for it, one edition at a time, as it was known when each came out.</p>
      </header>
      <div className="chart-page">{content}</div>
    </main>
  );
}

/** The events of one series, or why there are none to give. */
function seriesEvents({ data, error }: { data?: EventsFile; error?: unknown }, series: string | undefined): EventsState {
  if (error) return error instanceof NotPublished ? "missing" : "failed";
  if (data === undefined || series === undefined) return "loading";
  if (data?.format !== EVENTS_FORMAT || !Array.isArray(data.events)) return "failed";
  return attempt(() => data.events.filter(event => event.commodities.includes(series))) ?? "failed";
}

function Replay({ file, found, place, events, onChange }: {
  file: ForecastSeriesFile; found: NonNullable<ReturnType<typeof resolveReplay>>; place: Place; events: EventsState;
  onChange: (place: Place) => void;
}) {
  // What moves the replay on: the playing, or one press of Next. A step is reached, and told of, when the line gets there.
  const [moving, setMoving] = useState<"play" | "step" | null>(null);
  const playing = moving === "play";
  const [picked, pick] = useState<string | null>(null);
  const player = useRef<HTMLDivElement>(null);
  // Asked once for the page: a link offers an investigation only while the site can start one.
  const investigating = useInvestigations().status === "available";
  const { month, steps, at, revealed } = found;
  const { lookingBack = false, visibility = DEFAULT_VISIBILITY } = place;
  const series = file.series.id;
  const last = at === steps.length - 1;
  const address = replayPath({ series, month, step: steps[at].edition.edition, revealed, lookingBack, visibility });
  useEffect(() => {
    // Replacing keeps every step out of the visitor's Back history.
    if (location.pathname === "/replay" && address !== location.pathname + location.search) {
      history.replaceState(history.state, "", address);
    }
  }, [address]);

  function go(to: number, revealed = false) {
    if (steps[to]) onChange({ series, month, step: steps[to].edition.edition, revealed, lookingBack, visibility });
  }
  // Another month starts at its first step and waits to be played.
  useEffect(() => setMoving(null), [month]);
  // The latest one, so that a view or an events choice made on the way is kept and holds nothing up.
  const arrive = useRef(() => {});
  arrive.current = () => {
    go(at + 1);
    if (!playing) setMoving(null);
  };
  useEffect(() => {
    if (!moving) return;
    if (last) return setMoving(null);
    const next = setTimeout(() => arrive.current(), playing ? STEP_MS : PRESS_MS);
    return () => clearTimeout(next);
  }, [moving, at, last]);
  const toward = moving && !last && !still() ? steps[at + 1] : null;

  const { format, axis } = unitFormat(file.series.unit);
  const reached = steps.slice(0, at + 1);
  const step = steps[at];
  const recorded = revealed ? file.outcomes.find(o => o.period === month) : undefined;
  const outcome = recorded && asChartOutcome(recorded);
  // The buttons and the chart are one view: a press brings the rest of it on screen, and only a press does.
  const press = (act: () => void) => { act(); player.current?.scrollIntoView?.({ block: "nearest" }); };
  const previous = () => press(() => { setMoving(null); go(at - 1); });
  // A second press while the line is on its way reaches that step at once and sets off for the one after.
  const next = () => press(() => {
    if (still() || moving === "step") go(at + 1);
    setMoving(still() || last ? null : "step");
  });
  const play = () => press(() => {
    if (playing) return setMoving(still() ? null : "step");  // the line rests on a step, never between two
    if (last) go(0);
    setMoving("play");
  });
  // The events this view shows on the step's release day, and nothing else: every part below is given only these.
  const shown = Array.isArray(events) ? eventsAt(events, { asOf: step.edition.released_on, lookingBack, visibility }) : [];
  // A reason belongs to a step that has a change, and is shown once its report was out, for an event known by then.
  const reasons = ({ edition, move }: ReplayStep) => move === null ? [] : shown.flatMap(({ event, knownThen }) => !knownThen ? [] : event.reasons
    .filter(r => r.series === series && r.edition === edition.edition && r.published_on <= step.edition.released_on)
    .map(reason => ({ event, reason })));
  // Going back to a step before an event was known drops the chosen one with the rest.
  const chosen = shown.find(({ event }) => event.id === picked);
  return (
    <>
      <h2 className="replay-title">{file.series.label} for {monthName(month)}</h2>
      {/* Out of steps, a button says so but stays focusable: a disabled one would drop a keyboard visitor's place. */}
      <div ref={player} className="replay-player">
        <div className="replay-buttons" role="group" aria-label="Replay controls">
          <button type="button" aria-disabled={at === 0} onClick={previous}>Previous</button>
          <button type="button" onClick={play}>
            {playing ? "Pause" : last ? "Play again" : "Play"}
          </button>
          <button type="button" aria-disabled={last} onClick={next}>Next</button>
        </div>
        <ReplayChart key={`${series} ${month}`} playing={playing} reached={reached} toward={toward} events={shown} picked={picked} onPick={pick} month={month} outcome={outcome?.value ?? null}
          label={`${file.series.label}, ${file.series.unit}`} format={format} axis={axis}>
          <p className="replay-now" role="status" aria-label="Current step">
            {stepName(step)}: <strong>{format(step.value.value)}</strong>{moveText(reached, at, format)}
          </p>
          <p className="replay-points">Each point is one report’s forecast for {monthName(month)}.</p>
          {chosen && <PickedEvent each={chosen} onClose={() => pick(null)} />}
        </ReplayChart>
      </div>
      <section className="replay-step" aria-label="This step">
        {step.skipped.length > 0 && <p>{gapText(step)}</p>}
        <p className="source">
          Released {dayName(step.edition.released_on)}. Cell {step.value.cell} of <a href={step.edition.url}>{step.edition.file_name}</a>,
          from the EIA’s Short-Term Energy Outlook.
        </p>
        <StepReasons reasons={reasons(step)} />
        <StepLinks file={file} month={month} steps={reached} at={at} investigating={investigating} />
      </section>
      {last && (
        <div className="replay-end">
          <button type="button" onClick={() => { setMoving(null); go(at, !revealed); }}>{revealed ? "Hide" : "Reveal"} what happened</button>
          <div role="status" aria-label="What happened">
            {outcome ? (
              <p>
                {monthName(month)} came in at <strong>{format(outcome.value)}</strong>, as the {monthName(outcome.edition)} edition records it.
                {outcome.firstReported && ` It was first reported as ${format(outcome.firstReported.value)}, in the ${monthName(outcome.firstReported.edition)} edition.`}
                {" "}Open the steps below for each forecast’s error: the forecast minus what happened.
              </p>
            ) : revealed && <p>No edition records {monthName(month)} yet, so there is no outcome to show.</p>}
          </div>
        </div>
      )}
      <ViewLink address={location.origin + address} />
      {/* Closed at first: two years of editions would put the events far down the page. */}
      <details className="replay-list">
        <summary>Steps so far{outcome && ", with each forecast’s error"}</summary>
        <ol className="replay-steps" aria-label="Steps so far">
          {reached.map((each, i) => {
            const error = outcome && file.errors.find(e => e.edition === each.edition.edition && e.period === month);
            return (
              <li key={each.edition.edition} aria-current={i === at ? "step" : undefined}>
                <p>{stepName(each)}, released {dayName(each.edition.released_on)}: <strong>{format(each.value.value)}</strong>{moveText(reached, i, format)}</p>
                {each.skipped.length > 0 && <p>{gapText(each)}</p>}
                {error && <p>Error {errorText(error, file, format)}</p>}
                <StepReasons reasons={reasons(each)} />
                <StepLinks file={file} month={month} steps={reached} at={i} investigating={investigating} />
              </li>
            );
          })}
        </ol>
      </details>
      <EventList status={Array.isArray(events) ? "ready" : events} shown={shown} lookingBack={lookingBack} visibility={visibility}
        few={lookingBack && Array.isArray(events) && events.length < FEW_EVENTS}
        onChange={changes => onChange({ series, month, step: step.edition.edition, revealed, lookingBack, visibility, ...changes })} />
      <p className="replay-note">
        Each value is the one printed in that edition’s own workbook. The archive keeps one copy of each edition; where the EIA
        re-issued one, the step shows the re-issue, at the release date the EIA gives for it.
      </p>
    </>
  );
}

/** Where EIA's own report gave an event as a reason for this edition's change, with that sentence. Nothing else links
 * an event to a change: timing alone is not a cause. */
function StepReasons({ reasons }: { reasons: { event: ApprovedEvent; reason: Reason }[] }) {
  return reasons.map(({ event, reason }) => (
    <p key={event.id} className="step-reason">
      EIA gave <strong>{event.label}</strong> as a reason for this edition’s change: “{reason.quote}”{" "}
      <a href={reason.url}>Read it in the {monthName(reason.edition)} report</a>
    </p>
  ));
}

const stepName = ({ edition, reissued }: ReplayStep) => `${monthName(edition.edition)} edition${reissued ? ", re-issued" : ""}`;

/** ", down $4.20 from the September 2025 edition", or nothing at the first step. */
function moveText(steps: ReplayStep[], at: number, format: (value: number) => string) {
  const size = steps[at].move;
  if (size === null) return "";
  const from = `from the ${monthName(steps[at - 1].edition.edition)} edition`;
  if (size === 0) return `, unchanged ${from}`;
  // A move smaller than the last digit shown is still a move.
  const shown = format(Math.abs(finite(size)));
  return `, ${size > 0 ? "up" : "down"} ${shown === format(0) ? "slightly" : shown} ${from}`;
}

function gapText({ skipped }: ReplayStep) {
  const names = new Intl.ListFormat("en-GB").format(skipped.map(edition => monthName(edition)));
  return skipped.length === 1 ? `The ${names} edition, released between them, does not give this month.`
    : `The ${names} editions, released between them, do not give this month.`;
}

/** The Explorer at the step's edition and, where the move can be investigated, the same view over the step before's.
 * While investigations are paused or cannot be reached, that view is offered as a comparison, which is what it shows. */
function StepLinks({ file, month, steps, at, investigating }: {
  file: ForecastSeriesFile; month: string; steps: ReplayStep[]; at: number; investigating: boolean;
}) {
  const { edition, investigable } = steps[at];
  const year = month.slice(0, 4);
  const view = { series: file.series.id, edition: edition.edition, from: year, to: year, point: month };
  return (
    <p className="step-links">
      <a href={editionPath(view)}>Open the {monthName(edition.edition)} edition in the Forecast Explorer</a>
      {investigable && (
        <a href={editionPath({ ...view, overlay: steps[at - 1].edition.edition })}>
          {investigating ? `Investigate the ${monthName(edition.edition)} revision`
            : `Compare it with the ${monthName(steps[at - 1].edition.edition)} edition`}
        </a>
      )}
    </p>
  );
}
