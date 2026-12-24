// The news meter on the Oil and Gas pages: whether the last complete week got unusual news attention, and whether the
// price really moved, each placed among the earlier complete weeks. scripts/news_attention/meter.py writes the file
// beside the publications; a topic whose daily prices may not be shown is not in it, and then nothing is shown here.
import { useRef } from "react";
import { dayName, dollars } from "../chart/model";
import { Part } from "../Part";
import { useFile, usePublication } from "../publication";
import { LATE_MS, STATES } from "../SectionDate";

type Level = "low" | "normal" | "high";
type Mark = { percentile: number; level: Level };
type Price = { name: string; unit: string; percent: number; direction: "rose" | "fell" | "unchanged";
  previous: { on: string; value: number }; last: { on: string; value: number } };
type Shown = { series: string; state: "shown"; week: { from: string; to: string }; attention: Mark; movement: Mark;
  price: Price; compared: number; missing_of_last_12: number; sentence: string; method: string; credit: string };
type Waiting = { series: string; state: "waiting"; complete_weeks: number; needed: number };
type Meter = Shown | Waiting;
const PRICE_SERIES = ["BREPUUS", "NGHHUUS"];
type MeterFile = { format: string; checked_at: string | null; topics: Record<string, Meter> };

// What the news counted mentions, and how far the topic's measure can be trusted (docs/news-attention.md).
const LIMITS: Record<string, { name: string; mentions: string; them: string; relevance?: string }> = {
  oil: { name: "Brent", mentions: "oil prices", them: "them" },
  gas: { name: "Henry Hub", mentions: "natural gas", them: "it",
    relevance: "The gas measure is only about 60% relevant: on a small sample checked by hand, the other stories were not about the gas market." },
};

function isMeter(meter: unknown): meter is Meter {
  const m = meter as Partial<Omit<Shown, "state"> & Omit<Waiting, "state">> & { state?: string };
  if (typeof m?.series !== "string") return false;
  if (m.state === "waiting") return typeof m.complete_weeks === "number" && typeof m.needed === "number";
  const texts = [m.week?.from, m.week?.to, m.attention?.level, m.movement?.level, m.price?.name, m.price?.unit,
    m.price?.direction, m.price?.last?.on, m.price?.previous?.on, m.sentence, m.method, m.credit];
  const numbers = [m.attention?.percentile, m.movement?.percentile, m.price?.percent, m.price?.last?.value,
    m.price?.previous?.value, m.compared, m.missing_of_last_12];
  return m.state === "shown" && texts.every(each => typeof each === "string") && numbers.every(each => typeof each === "number");
}

/** "7 to 13 December 2026", or with both months or years where they differ. */
function weekName({ from, to }: { from: string; to: string }) {
  const [first, last] = [dayName(from), dayName(to)];
  const shared = from.slice(0, 7) === to.slice(0, 7) ? 2 : from.slice(0, 4) === to.slice(0, 4) ? 1 : 0;
  return `${first.split(" ").slice(0, 3 - shared).join(" ")} to ${last}`;
}

function change(price: Price) {
  const from = `${dollars(price.previous.value)} on ${dayName(price.previous.on)}`;
  const to = `${dollars(price.last.value)} on ${dayName(price.last.on)}`;
  return price.direction === "unchanged"
    ? `${price.name} was unchanged, at ${to}, as at ${from}, in ${price.unit}.`
    : `${price.name} ${price.direction} ${price.percent.toFixed(1)}%, from ${from} to ${to}, in ${price.unit}.`;
}

function missing(count: number) {
  if (!count) return "None of the last 12 weeks is unavailable.";
  return `${count} of the last 12 weeks ${count === 1 ? "is" : "are"} unavailable, so ${count === 1 ? "it is" : "they are"} left out; `
    + `${count === 1 ? "it is not a week" : "they are not weeks"} without news.`;
}

/** The meter of the topic whose price is one of `series`; none on other pages. */
export function NewsMeter({ series }: { series: string[] }) {
  return <Part name="The news meter"><TopicMeter series={series} /></Part>;
}

function TopicMeter({ series }: { series: string[] }) {
  // Only a page with one of the meter's prices asks for its file (history.TOPICS in scripts/news_attention).
  const asks = series.some((id) => PRICE_SERIES.includes(id));
  const { data, error } = useFile<MeterFile>(usePublication().meter, asks ? "news-attention.json" : undefined);
  // The meter stays while its file is read again, so it does not blink. A file that cannot be read takes it down; one
  // with no topic, or without this page's (its prices switched off), shows nothing.
  const last = useRef<MeterFile | null>(null);
  if (data !== undefined || error !== undefined) last.current = data?.format === "news-meter/1" ? data : null;
  const found = Object.entries(last.current?.topics ?? {}).find(([, meter]) => series.includes((meter as Meter)?.series));
  if (!found || !(found[0] in LIMITS) || !isMeter(found[1])) return null;
  const [topic, meter] = found;
  const limits = LIMITS[topic];
  const checked = last.current!.checked_at;
  const late = checked && Date.now() - Date.parse(checked) > LATE_MS;
  const dates = [
    meter.state === "shown" && `Week of ${weekName(meter.week)}`,
    checked && `Last checked ${dayName(checked.slice(0, 10))}, ${checked.slice(11, 16)} UTC`,
  ].filter(Boolean).join(" · ");
  return (
    <section className="news-meter" aria-labelledby="news-meter">
      <h2 id="news-meter">News and the {limits.name} price</h2>
      <p className="section-date">
        {/* The night's run reads GDELT's files, so the meter is late like any other section (SectionDate.tsx). */}
        {late && <><strong>{STATES.late[0]}</strong> {STATES.late[1]} </>}
        {dates}
      </p>
      {meter.state === "shown" ? <>
        <p className="meter-sentence">{meter.sentence}</p>
        <dl className="meter-marks">
          {([["News attention", meter.attention], ["Price movement", meter.movement]] as const).map(([name, mark]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>
                <span className="meter-track" aria-hidden="true"><span style={{ left: `${mark.percentile}%` }} /></span>
                {mark.percentile} of 100, {mark.level}
              </dd>
            </div>
          ))}
        </dl>
        <p>{change(meter.price)}</p>
        <p>Compared with {meter.compared} earlier complete weeks. {missing(meter.missing_of_last_12)}</p>
      </> : (
        <p>
          The meter starts once {meter.needed} complete weeks are saved, so that a week can be compared with at least{" "}
          {meter.needed - 1} before it. There {meter.complete_weeks === 1 ? "is" : "are"} {meter.complete_weeks} so far.
        </p>
      )}
      <p className="credit">
        It measures news that mentions {limits.mentions}, not only news about {limits.them}, in English only.{" "}
        {limits.relevance && `${limits.relevance} `}
        {meter.state === "shown" && `News did not necessarily cause the move, and the meter does not say that anyone overreacted. ${meter.method} `}
        News figures: <a href="https://www.gdeltproject.org/">The GDELT Project</a>.
        {meter.state === "shown" && ` ${meter.credit}.`}
      </p>
    </section>
  );
}
