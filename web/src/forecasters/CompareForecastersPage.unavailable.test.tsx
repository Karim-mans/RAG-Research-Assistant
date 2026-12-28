// What the Compare forecasters page says when the file or the price asked for is not what it expects.
import { render, screen } from "@testing-library/react";
import { CompareForecastersPage } from "./CompareForecastersPage";
import sample from "./fixtures/forecasters.json";
import { NotPublished } from "../publication";
import type { ForecastersFile } from "./types";

const serving = (file: unknown) => (name: string) =>
  name === "forecasters.json" ? Promise.resolve(file) : Promise.reject(new NotPublished(name));
const copy = () => structuredClone(sample) as ForecastersFile;

beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T10:00:00Z") }));
afterEach(() => { vi.useRealTimers(); history.replaceState(null, "", "/"); });

test("a shared Brent address says when Brent can no longer be compared, and shows gas", async () => {
  const file = copy();
  file.prices[0].forecasters = file.prices[0].forecasters.filter((f) => f.series_id === "BREPUUS");
  history.replaceState(null, "", "/forecasts/compare?price=brent&year=2026");
  render(<CompareForecastersPage load={serving(file)} />);
  expect(await screen.findByText(
    "Brent crude oil can’t be compared at the moment, so this shows US natural gas (Henry Hub) instead.")).toBeVisible();
  expect(screen.getByLabelText("Price")).toHaveDisplayValue("US natural gas (Henry Hub)");
});

test("an address for a price that can be compared says nothing more", async () => {
  history.replaceState(null, "", "/forecasts/compare?price=us_gas&year=2026");
  render(<CompareForecastersPage load={serving(copy())} />);
  await screen.findByRole("group", { name: /^Forecasts of the 2026 average, US natural gas/ });
  expect(screen.queryByText(/can’t be compared at the moment/)).toBeNull();
});

const damaged: [string, (file: ForecastersFile) => unknown][] = [
  ["a file that is only null", () => null],
  ["a forecaster's editions that are not a list", (file) => { (file.prices[0].forecasters[1] as unknown as { editions: null }).editions = null; return file; }],
  ["a figure without a value", (file) => { delete (file.prices[0].forecasters[0].editions[0].figures[0] as { value?: number }).value; return file; }],
  ["a real price list that is not a list", (file) => { (file.prices[0].real as unknown as { years: string }).years = "2026"; return file; }],
];

test.each(damaged)("%s says the figures are not available, without breaking the page", async (_, damage) => {
  history.replaceState(null, "", "/forecasts/compare");
  render(<CompareForecastersPage load={serving(damage(copy()))} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The forecasters’ figures are not available at the moment.");
});

test("a year only one forecaster that counts gives a figure for is not offered, and a shared address for it says so", async () => {
  const file = copy();
  const ecb = file.prices[0].forecasters.find((f) => f.series_id === "ECB_SPF_BRENT")!;
  ecb.editions.at(-1)!.figures.push({ year: "2031", value: 70, locator: "made up", available_from: ecb.editions.at(-1)!.published_on });
  const imf = file.prices[0].forecasters.find((f) => f.series_id === "IMF_WEO_OIL")!;
  imf.editions.at(-1)!.figures.push({ year: "2030", value: 70, locator: "made up", available_from: imf.editions.at(-1)!.published_on });
  history.replaceState(null, "", "/forecasts/compare?price=brent&year=2031");
  render(<CompareForecastersPage load={serving(file)} />);
  expect(await screen.findByText("Fewer than two forecasters that count have a figure for 2031, so this shows 2026 instead."))
    .toBeVisible();
  expect([...(screen.getByLabelText("Year") as HTMLSelectElement).options].map((o) => o.text))
    .toEqual(["2025", "2026", "2027", "2028", "2029"]);
});

test("an address for a year that can be compared says nothing more", async () => {
  history.replaceState(null, "", "/forecasts/compare?price=brent&year=2029");
  render(<CompareForecastersPage load={serving(copy())} />);
  await screen.findByRole("group", { name: /^Forecasts of the 2029 average/ });
  expect(screen.queryByText(/Fewer than two forecasters/)).toBeNull();
});
