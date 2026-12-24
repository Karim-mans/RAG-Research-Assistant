// Home's featured change: the first Latest changes card, which is the biggest move in the newest outlook (the card
// builder orders them), told in steps beside a larger chart. It follows each new edition by itself.
import { useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { dayName, estimates, monthName } from "../chart/model";
import { asChartEdition, unitFormat } from "../forecast/display";
import type { Investigations } from "../forecast/investigations";
import { Explanation } from "../latest/Explanation";
import { caption, CardChart, CardLinks, Pair, Split, type Card } from "../latest/LatestPage";
import { known } from "../known";

// What the yearly figure is, by the series' yearly rule.
const FIGURES = { mean: "on average for", sum: "in total for", december: "at the end of" };

type Step = { title: string; text: string; focus: 0 | 1; point: string | null };

// The month the two outlooks differ on most, the earlier of equals. Read from the chart's lines: a storage card's
// investigation is always about December, whichever month moved most.
function biggestMove([older, newer]: Card["chart"]) {
  return newer.points.flatMap(({ period, value: after }) => {
    const before = older.points.find((p) => p.period === period)?.value;
    return before === undefined ? [] : [{ period, before, after }];
  }).reduce<{ period: string; before: number; after: number } | null>((most, move) =>
    most && Math.abs(most.after - most.before) >= Math.abs(move.after - move.before) ? most : move, null);
}

// The older outlook, the newer one, then the month that moved most.
function steps(card: Card): Step[] {
  const { format } = unitFormat(card.unit);
  const yearly = (value: number) => `${format(value)} ${card.yearly_rule ? known(FIGURES[card.yearly_rule]) : "for"} ${known(card.year)}`;
  const move = biggestMove(card.chart);
  return [
    { title: `${monthName(card.from_edition)} outlook`, text: yearly(card.from_value), focus: 0, point: null },
    { title: `${monthName(card.to_edition)} outlook`, text: yearly(card.to_value), focus: 1, point: null },
    ...(move ? [{ title: `${monthName(move.period)} moved most`,
      text: `From ${format(move.before)} to ${format(move.after)}`, focus: 1 as const, point: move.period }] : []),
  ];
}

export function Featured({ card, investigations, partial }: {
  card: Card; investigations: Investigations;
  /** Another series' changes are left out, so this may not be the biggest of all. */
  partial?: boolean;
}) {
  // Opens on the newer outlook, so both lines show before anyone presses a step.
  const [current, setCurrent] = useState(1);
  const [point, select] = useState<string | null>(null);
  const story = steps(card);
  const { focus } = story[current];
  // Picking another month by hand leaves the step about one month, for the outlook it belongs to.
  function pick(month: string) {
    select(month);
    if (story[current].point && story[current].point !== month) setCurrent(1);
  }
  const recorded = card.chart[focus].history_through?.startsWith(card.year);
  const estimated = estimates(asChartEdition({ ...card.chart[focus], values: card.chart[focus].points }))
    .some(({ month }) => month.startsWith(card.year));
  return (
    <section className="latest featured" aria-labelledby="featured-heading">
      <p className="stamp">Biggest change {partial && "shown here "}in the {monthName(card.to_edition)} outlook · Released {dayName(card.released_on)}</p>
      <h2 id="featured-heading">{known(card.headline)}</h2>
      <Split card={card} />
      <Pair card={card} />
      <ol className="story">
        {story.map((step, i) => (
          <li key={step.title}>
            <button type="button" aria-pressed={i === current} onClick={() => { setCurrent(i); select(step.point); }}>
              <b>{step.title}</b> <span>{step.text}</span>
            </button>
          </li>
        ))}
      </ol>
      <CardChart card={card} focus={focus} height={320} point={point} onSelect={pick} />
      <p className="chart-caption">{caption(card)}</p>
      <ChartKey marks={[...(recorded ? ["history" as const] : []), ...(estimated ? ["estimate" as const] : []), "forecast", ...(focus ? ["earlier" as const] : [])]} />
      <Explanation card={card} investigations={investigations} />
      <CardLinks card={card} point={point} />
    </section>
  );
}
