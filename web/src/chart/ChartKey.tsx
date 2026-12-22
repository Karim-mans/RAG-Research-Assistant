// The legend under a chart: a short sample of each mark drawn, with its name (docs/design-system.md, Charts).
const NAMES = {
  history: "History",
  estimate: "EIA’s estimate of past months",
  forecast: "Forecast",
  earlier: "Earlier editions",
  outcome: "What happened",
  observed: "Latest observed (provisional)",
  "period-forecast": "Average forecast, with the lowest and highest",
  daily: "Daily values",
  "edition-marker": "Edition’s last month of history",
};

export type Mark = keyof typeof NAMES;

/** `names` replaces the usual name of a mark where this chart needs a more exact one. */
export function ChartKey({ marks, names = {} }: { marks: Mark[]; names?: Partial<Record<Mark, string>> }) {
  return (
    <ul className="chart-key">
      {marks.map((mark) => (
        <li key={mark}>
          <svg width="28" height={mark === "edition-marker" ? 16 : 10} aria-hidden="true">
            {mark === "observed" ? (
              <path className="observed" d="M14,1l4,4l-4,4l-4,-4z" />
            ) : mark === "period-forecast" ? (
              <g className="period-forecast"><path d="M4,1v8m0,-4h20m0,-4v8" /><circle cx="14" cy="5" r="3.5" /></g>
            ) : mark === "edition-marker" ? (
              <line className={mark} x1="14" x2="14" y1="1" y2="16" />
            ) : (
              <line className={mark} x1="0" x2="28" y1="5" y2="5" />
            )}
          </svg>
          {names[mark] ?? NAMES[mark]}
        </li>
      ))}
    </ul>
  );
}
