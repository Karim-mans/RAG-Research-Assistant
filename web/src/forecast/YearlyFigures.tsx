import { useState } from "react";
import { monthName } from "../chart/model";
import type { ForecastSeriesFile, SeriesEdition } from "./types";

export function YearlyFigures({ file, edition, range, format }: {
  file: ForecastSeriesFile; edition: SeriesEdition;
  range: { from: string; through: string }; format: (value: number) => string;
}) {
  const [open, setOpen] = useState(false);
  const figures = file.yearly.filter(row => row.edition === edition.edition &&
    row.year >= range.from.slice(0, 4) && row.year <= range.through.slice(0, 4));
  if (!figures.length) return null;
  const cells = new Map(edition.values.map(value => [value.period, value]));
  return (
    <details className="annual" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>Yearly figures</summary>
      {open && <>
        <p>{monthName(edition.edition)} outlook · {file.series.yearly_label} · {file.series.unit}</p>
        {figures.map(row => (
          <section key={row.year}>
            <strong>{row.year} · {row.value === null ? "Incomplete" : format(row.value)}</strong>
            {row.reported && <a href={row.reported.url}>
              EIA reported {row.reported.value} {row.reported.unit} ({row.reported.locator})
            </a>}
            {row.missing.length > 0 && <p>Missing {row.missing.map(period => monthName(period)).join(", ")}</p>}
            {row.months.length > 0 && <details>
              <summary>Show {row.year} workbook cells</summary>
              <a href={edition.url}>{edition.file_name}</a>
              <ul>{row.months.map(period => {
                const cell = cells.get(period);
                return cell && <li key={period}>{monthName(period)} · {edition.sheet}!{cell.cell} · {cell.value}</li>;
              })}</ul>
            </details>}
          </section>
        ))}
      </>}
    </details>
  );
}
