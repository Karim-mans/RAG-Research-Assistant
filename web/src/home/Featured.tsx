// Home's featured change: the first Latest changes card, which is the biggest move in the newest outlook (the card
// builder orders them), told in steps beside a larger chart. It follows each new edition by itself.
import { useState } from "react";
import { ChartKey } from "../chart/ChartKey";
import { ForecastChart } from "../chart/ForecastChart";
import { dayName, monthName } from "../chart/model";
import { asChartEdition, unitFormat } from "../forecast/display";
import { Explanation } from "../latest/Explanation";
import { caption, CardLinks, type Card } from "../latest/LatestPage";

// What the yearly figure is, by the series' yearly rule.
const FIGURES = { mean: "on average for", sum: "in total for", december: "at the end of" };

type Step = { title: string; text: string; focus: 0 | 1; point: string | null };

// The older outlook, the newer one, then the month that moved most (the one the card's investigation is about).
function steps(card: Card): Step[] {
  const { format } = unitFormat(card.unit);
  const yearly = (value: number) => `${format(value)} ${card.yearly_rule ? FIGURES[card.yearly_rule] : "for"} ${card.year}`;
  const month = card.investigation?.target_period;
  const [before, after] = card.chart.map((line) => line.points.find((p) => p.period === month)?.value);
  return [
    { title: `${monthName(card.from_edition)} outlook`, text: yearly(card.from_value), focus: 0, point: null },
    { title: `${monthName(card.to_edition)} outlook`, text: yearly(card.to_value), focus: 1, point: null },
    ...(month && before !== undefined && after !== undefined ? [{
      title: `${monthName(month)} moved most`, text: `From ${format(before)} to ${format(after)}`, focus: 1 as const, point: month,
    }] : []),
  ];
}

export function Featured({ card, live }: { card: Card; live: boolean }) {
  // Opens on the newer outlook, so both lines show before anyone presses a step.
  const [current, setCurrent] = useState(1);
  const [point, select] = useState<string | null>(null);
  const units = unitFormat(card.unit);
  const editions = card.chart.map((line) => asChartEdition({ ...line, values: line.points }));
  const story = steps(card);
  const { focus } = story[current];
  const recorded = editions[focus].lastHistory?.startsWith(card.year);
  return (
    <section className="latest featured" aria-labelledby="featured-heading">
      <p className="stamp">Biggest change in the {monthName(card.to_edition)} outlook · Released {dayName(card.released_on)}</p>
      <h2 id="featured-heading">{card.headline}</h2>
      <ol className="story">
        {story.map((step, i) => (
          <li key={step.title}>
            <button type="button" aria-pressed={i === current} onClick={() => { setCurrent(i); select(step.point); }}>
              <b>{step.title}</b> <span>{step.text}</span>
            </button>
          </li>
        ))}
      </ol>
      <ForecastChart height={320} editions={editions} focus={focus} overlays={focus ? [0] : []} showOutcome={false}
        range={{ from: card.year + "-01", through: card.year + "-12" }}
        unit={`${card.headline}, ${card.unit}`} selected={point} onSelect={select} format={units.format} axis={units.axis} />
      <p className="chart-caption">{caption(card)}</p>
      <ChartKey marks={[...(recorded ? ["history" as const] : []), "forecast", ...(focus ? ["earlier" as const] : [])]} />
      <Explanation card={card} live={live} />
      <CardLinks card={card} point={point} />
    </section>
  );
}
