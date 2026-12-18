import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ForecastExplorerPage } from "./ForecastExplorerPage";
import type { ForecastSeriesFile } from "./types";

// The fixture files, served by name as the site serves the real ones (made-up values: docs/forecast-files.md).
const FILES = import.meta.glob("./fixtures/*.json", { eager: true, import: "default" });
const fromFixtures = (name: string) => Promise.resolve(FILES[`./fixtures/${name}`]);

function chart() {
  return screen.findByRole("group", { name: /edition, / });
}

test("opens on Henry Hub's newest edition, with history and forecast told apart, and says what the data is", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  expect(await chart()).toHaveAccessibleName("April 2026 edition, Henry Hub natural gas spot price, dollars per million Btu");
  expect(screen.getByRole("button", { name: "March 2026: $3.87, history" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "April 2026: $3.62, forecast" })).toBeInTheDocument();
  expect(screen.getByLabelText("Series")).toHaveDisplayValue("Henry Hub natural gas spot price");
  expect(screen.getByText(/Data built 8 April 2026, 03:30 UTC, from the April 2026 edition \(released 7 April 2026\)/)).toBeInTheDocument();
});

test("choosing another series loads its file and shows its values in its own unit", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Working natural gas in storage, end of month");
  expect(await screen.findByRole("group", { name: /Working natural gas in storage, end of month, billion cubic feet/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "April 2026: 2,917 Bcf, forecast" })).toBeInTheDocument();
});

test("other editions' forecasts can be drawn behind the newest and taken away again", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.queryByRole("img", { name: /^Forecast of the / })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText("Compare with other editions"));
  await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "March 2026" }));
  expect(screen.getAllByRole("img", { name: /^Forecast of the / }).map((line) => line.getAttribute("aria-label"))).toEqual([
    "Forecast of the January 2026 edition", "Forecast of the March 2026 edition",
  ]);
  // The newest edition is the one in focus, so it is not offered.
  expect(screen.queryByRole("checkbox", { name: "April 2026" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
  expect(screen.getAllByRole("img", { name: /^Forecast of the / })).toHaveLength(1);
});

test("the time range narrows the chart to the years chosen", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.getByRole("button", { name: /^January 2025: / })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^December 2027: / })).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("From"), "2026");
  await userEvent.selectOptions(screen.getByLabelText("To"), "2026");
  expect(screen.queryByRole("button", { name: /^December 2025: / })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "January 2026: $4.14, history" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^December 2026: / })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^January 2027: / })).not.toBeInTheDocument();
  // A range cannot end before it starts.
  expect(screen.getByLabelText("To")).not.toHaveTextContent("2025");
});

test("tapping a point shows its value, month and edition", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: "April 2026: $3.62, forecast" }));
  expect(screen.getByText("Apr 2026: $3.62, forecast in Apr 2026 edition")).toBeInTheDocument();
});

test("reads only the index and the chosen series' file", async () => {
  const read: string[] = [];
  render(<ForecastExplorerPage load={(name) => (read.push(name), fromFixtures(name))} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Brent crude oil spot price");
  await screen.findByRole("group", { name: /Brent crude oil spot price/ });
  expect(read).toEqual(["index.json", "NGHHUUS.json", "BREPUUS.json"]);
});

test("says so when the forecast files cannot be read", async () => {
  render(<ForecastExplorerPage load={() => Promise.reject(new Error("404"))} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The forecast data is not available yet.");
});

test("a tapped point's value goes when the years chosen leave it out", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: "April 2026: $3.62, forecast" }));
  await userEvent.selectOptions(screen.getByLabelText("From"), "2027");
  expect(screen.queryByText(/^Apr 2026: \$3.62/)).not.toBeInTheDocument();
});

test("revealing what happened draws the outcomes, each labelled with its edition, and only then", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.queryByRole("img", { name: /^Outcome / })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  expect(screen.getByRole("img", { name: "Outcome for March 2026: $3.87, as the April 2026 edition records it" })).toBeInTheDocument();
  expect(screen.getByText(/What happened is each month as the April 2026 edition records it\./)).toBeInTheDocument();
  // A corrected month shows the first-reported outcome beside the latest.
  expect(
    screen.getByRole("img", {
      name: "Outcome for December 2025: $4.12, as the April 2026 edition records it; first reported as $4.07 in the January 2026 edition",
    }),
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  expect(screen.queryByRole("img", { name: /^Outcome / })).not.toBeInTheDocument();
});

test("revealing also draws the latest observations, marked provisional and kept apart from the outcomes", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.queryByRole("img", { name: /^Latest observation/ })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  expect(screen.getByRole("img", { name: "Latest observation, 1 April 2026: $3.12, provisional" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "Latest observation, 2 April 2026: $3.05, provisional" })).toBeInTheDocument();
  expect(screen.queryByRole("img", { name: /^Outcome for April 2026/ })).not.toBeInTheDocument();
  expect(screen.getByText("Latest observed (provisional)")).toBeInTheDocument();
});

function errorRows() {
  return screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => [...row.querySelectorAll("th, td")].map((cell) => cell.textContent));
}

test("revealing shows how far off each forecast of the editions drawn was, as the files give it", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  // The newest edition's forecasts have nothing to be scored against yet.
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  expect(screen.getByText(/No forecast drawn has an outcome yet/)).toBeInTheDocument();
  await userEvent.click(screen.getByText("Compare with other editions"));
  await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
  expect(screen.getByRole("table", { name: "How far off the forecasts were" })).toBeInTheDocument();
  expect(errorRows()).toEqual([
    ["January 2026 edition", "January 2026", "0", "$4.18", "$4.14, April 2026 edition", "+$0.04 (+1.0%)"],
    ["January 2026 edition", "February 2026", "1", "$4.15", "$4.07, April 2026 edition", "+$0.09 (+2.1%)"],
    ["January 2026 edition", "March 2026", "2", "$4.00", "$3.87, April 2026 edition", "+$0.13 (+3.4%)"],
  ]);
});

test("a forecast whose first-reported outcome differs shows its error against both", async () => {
  const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
  const march = file.errors.find((e) => e.edition === "2026-03" && e.period === "2026-03")!;
  march.first_reported = { edition: "2026-04", error: 0.236, percentage_error: 6.3 };
  file.outcomes.find((o) => o.period === "2026-03")!.first_reported = { edition: "2026-04", value: 3.62 };
  render(<ForecastExplorerPage load={(name) => (name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name))} />);
  await chart();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  await userEvent.click(screen.getByText("Compare with other editions"));
  await userEvent.click(screen.getByRole("checkbox", { name: "March 2026" }));
  expect(errorRows()).toEqual([
    [
      "March 2026 edition", "March 2026", "0", "$3.86",
      "$3.87, April 2026 edition; first reported $3.62, April 2026 edition",
      "−$0.01 (−0.4%); against first reported +$0.24 (+6.3%)",
    ],
  ]);
});
