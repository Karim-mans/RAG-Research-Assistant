// How It Works' paragraph on Compare forecasters says only what the published file lets a visitor see.
import { render, screen } from "@testing-library/react";
import { CompareExplained } from "./CompareExplained";
import { NotPublished } from "../publication";
import sample from "./fixtures/forecasters.json";
import type { ForecastersFile } from "./types";

const serving = (file: unknown) => (name: string) =>
  name === "forecasters.json" ? Promise.resolve(file) : Promise.reject(new NotPublished(name));
const copy = () => structuredClone(sample) as ForecastersFile;

test("with every forecaster published, it describes the view, the notes and how each figure was read, and links to it", async () => {
  render(<CompareExplained load={serving(sample)} />);
  const told = (await screen.findByText(/inside the Forecast Explorer/)).closest("p")!;
  expect(screen.getByRole("link", { name: "Compare forecasters" })).toHaveAttribute("href", "/forecasts/compare");
  for (const text of [/one line per forecaster/, /Brent crude oil and US natural gas \(Henry Hub\)/, /lowest, highest and the gap/,
    /how far off each forecaster’s last forecast before the year was/, /ECB survey: The average of the professional forecasters/,
    /IMF: The average of several crude oils/, /figures of EIA, World Bank and ECB survey are read .* by a script, with no AI/,
    /Those of Australia and IMF were copied from their reports by hand with the help of an AI assistant/,
    /address can be shared/]) {
    expect(told).toHaveTextContent(text);
  }
});

test("it names only the forecasters, notes and prices the file holds", async () => {
  const file = copy();
  file.prices[0].forecasters = file.prices[0].forecasters.filter((f) => ["BREPUUS", "WB_BRENT"].includes(f.series_id));
  file.prices[1].forecasters = file.prices[1].forecasters.filter((f) => f.series_id === "NGHHUUS");
  render(<CompareExplained load={serving(file)} />);
  const told = (await screen.findByText(/inside the Forecast Explorer/)).closest("p")!;
  expect(told).toHaveTextContent(/average price of Brent crude oil to be/);
  expect(told).not.toHaveTextContent(/IMF|ECB|Australia|by hand|natural gas/);
});

test("with EIA's real prices off, it does not promise the real average", async () => {
  const file = copy();
  for (const price of file.prices) price.real = null;
  render(<CompareExplained load={serving(file)} />);
  const told = (await screen.findByText(/inside the Forecast Explorer/)).closest("p")!;
  expect(told).not.toHaveTextContent(/real average/);
});

test("it says nothing while no price can be compared, or the file is missing or damaged", async () => {
  const file = copy();
  for (const price of file.prices) price.forecasters = price.forecasters.filter((f) => f.series_id.startsWith("WB_"));
  for (const load of [serving(file), serving(null), serving({ format: "other" }), serving(undefined)]) {
    const { container, unmount } = render(<CompareExplained load={load} />);
    await new Promise((r) => setTimeout(r, 0));
    expect(container).toBeEmptyDOMElement();
    unmount();
  }
});
