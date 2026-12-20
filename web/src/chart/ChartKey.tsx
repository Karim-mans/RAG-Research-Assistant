// The legend under a chart: a short sample of each mark drawn, with its name (docs/design-system.md, Charts).
const NAMES = {
  history: "History",
  forecast: "Forecast",
  earlier: "Earlier editions",
  outcome: "What happened",
  observed: "Latest observed (provisional)",
  "period-forecast": "Average forecast, with the lowest and highest",
  "edition-marker": "Edition’s last month of history",
};

export type Mark = keyof typeof NAMES;

export function ChartKey({ marks }: { marks: Mark[] }) {
  return (
    <ul className="chart-key">
      {marks.map((mark) => (
        <li key={mark}>
          <svg width="28" height="10" aria-hidden="true">
            {mark === "observed" ? (
              <path className="observed" d="M14,1l4,4l-4,4l-4,-4z" />
            ) : mark === "period-forecast" ? (
              <g className="period-forecast"><path d="M4,1v8m0,-4h20m0,-4v8" /><circle cx="14" cy="5" r="3.5" /></g>
            ) : (
              <line className={mark} x1="0" x2="28" y1="5" y2="5" />
            )}
          </svg>
          {NAMES[mark]}
        </li>
      ))}
    </ul>
  );
}
