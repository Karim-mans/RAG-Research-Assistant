import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ForecastExplorerPage } from "./ForecastExplorerPage";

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
