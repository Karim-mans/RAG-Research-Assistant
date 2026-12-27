// How far off each forecaster was, as a visitor reads it on the Compare forecasters page, on the invented sample of
// forecasters.json ("as if read in April 2027": real prices for 2025 and 2026, editions from 2025 on).
import { cleanup, render, screen, within } from "@testing-library/react";
import { CompareForecastersPage } from "./CompareForecastersPage";
import sample from "./fixtures/forecasters.json";
import { NotPublished } from "../publication";
import type { ForecastersFile } from "./types";

const serve = (file: object = structuredClone(sample)) => (name: string) =>
  name === "forecasters.json" ? Promise.resolve(file) : Promise.reject(new NotPublished(name));

beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T10:00:00Z") }));
afterEach(() => { vi.useRealTimers(); history.replaceState(null, "", "/"); });

const open = async (address: string, file?: object) => {
  history.replaceState(null, "", address);
  render(<CompareForecastersPage load={serve(file)} />);
  return screen.findByRole("region", { name: "How far off the forecasts were" });
};
const cells = (row: HTMLElement) => [within(row).getByRole("rowheader").textContent,
  ...within(row).getAllByRole("cell").map((cell) => cell.textContent)];

test("a finished year shows the real average and each counted forecaster's last forecast before it, beside its day", async () => {
  const scores = await open("/forecasts/compare?price=brent&year=2026");
  expect(scores).toHaveTextContent("The real average for 2026 was $94.37 per barrel");
  expect(within(scores).getByRole("link", { name: "EIA’s April 2027 edition" })).toHaveAttribute("href", "https://example.org/outlook-2027-04.xlsx");
  const table = within(scores).getByRole("table", { name: "Brent crude oil: each forecaster’s last forecast before 2026 against the real average, dollars per barrel" });
  const rows = within(table).getAllByRole("row").slice(1);
  // In the registry's order, never by how far off.
  expect(rows.map(cells)).toEqual([
    ["EIA", "December 2025", "9 December 2025", "$55.08", "$94.37", "Too low by $39.29 (41.6%)", "Report"],
    ["World Bank", "October 2025", "29 October 2025", "$60.00", "$94.37", "Too low by $34.37 (36.4%)", "Report"],
    ["ECB survey", "Fourth quarter of 2025", "31 October 2025", "$64.40", "$94.37", "Too low by $29.97 (31.8%)", "Report"],
    ["Australia", "December 2025", "18 December 2025", "$58.00", "$94.37", "Too low by $36.37 (38.5%)", "Report"],
  ]);
  expect(within(rows[1]).getByRole("link", { name: "Report" })).toHaveAttribute("href", "https://example.org/wb_brent-2025-10");
});

test("the scores say which forecast is used, that the days differ, and name no one as the most accurate", async () => {
  const scores = await open("/forecasts/compare?price=brent&year=2026");
  expect(scores).toHaveTextContent("Each forecaster is scored on its last forecast published before 1 January 2026. One made during the year is never used.");
  expect(scores).toHaveTextContent("The forecasts were published on different days, and an earlier one knew less, so each stands beside its day. One year is not enough to call any forecaster more accurate than another.");
  expect(scores.textContent).not.toMatch(/most accurate|best|winner|closest/i);
});

const MISMATCH = "The World Bank says, since its October 2026 edition, that its Brent forecast is of front-month futures prices, while the real price here is EIA’s Brent spot price, so the two are not quite the same price.";

test("beside Brent's scores, the World Bank's futures price is told apart from the spot price; not for gas", async () => {
  const brent = await open("/forecasts/compare?price=brent&year=2026");
  expect(brent).toHaveTextContent(MISMATCH);
  cleanup();
  const gas = await open("/forecasts/compare?price=us_gas&year=2026");
  expect(gas).toHaveTextContent("The real average for 2026 was $3.41 per million Btu");
  expect(gas.textContent).not.toMatch(/futures/);
});

test("a forecaster that is not counted is left out of the scores and says why", async () => {
  const scores = await open("/forecasts/compare?price=brent&year=2026");
  expect(within(scores).queryByRole("rowheader", { name: "IMF" })).toBeNull();
  expect(scores).toHaveTextContent("IMF is not counted, so it is not scored. The average of several crude oils, not Brent alone, so it is shown but not counted.");
});

test("a counted forecaster that published nothing for the year before it began is named as not scored", async () => {
  // The sample's editions start in 2025, so for 2025 every forecast was made during the year.
  const scores = await open("/forecasts/compare?price=brent&year=2025");
  expect(scores).toHaveTextContent("The real average for 2025 was $69.04 per barrel");
  expect(within(scores).queryByRole("table")).toBeNull();
  expect(scores).toHaveTextContent("EIA, World Bank and Australia published nothing for 2025 before it began, so they are not scored.");
  expect(scores.textContent).not.toMatch(/ECB survey/);
});

test("a year still under way says so, with no figure that looks like a result", async () => {
  const scores = await open("/forecasts/compare?price=brent&year=2027");
  expect(scores).toHaveTextContent("2027 is not over yet, so there is no real average for it and no forecaster is scored.");
  expect(within(scores).queryByRole("table")).toBeNull();
  expect(scores.textContent).not.toMatch(/\$/);
});

test("a year that is over but not yet recorded in full says so", async () => {
  vi.setSystemTime(new Date("2027-01-15T10:00:00Z"));
  const file = structuredClone(sample) as ForecastersFile;
  file.prices[0].real!.years = file.prices[0].real!.years.filter((y) => y.year !== "2026");
  const scores = await open("/forecasts/compare?price=brent&year=2026", file);
  expect(scores).toHaveTextContent("EIA has not recorded all twelve months of 2026 yet, so there is no real average for it and no forecaster is scored.");
  expect(within(scores).queryByRole("table")).toBeNull();
  expect(scores.textContent).not.toMatch(/\$/);
});

test("with EIA's Brent off there is no real price and no score, and the page says why", async () => {
  // Publishing leaves EIA's line out and the real price null; the other forecasters stay.
  const file = structuredClone(sample) as ForecastersFile;
  file.prices[0].forecasters = file.prices[0].forecasters.filter((f) => f.series_id !== "BREPUUS");
  file.prices[0].real = null;
  const scores = await open("/forecasts/compare?price=brent&year=2026", file);
  expect(scores).toHaveTextContent("The real price comes from EIA’s figures for Brent crude oil, which are not shown on this site at present, so there is no real average for 2026 and no forecaster is scored.");
  expect(within(scores).queryByRole("table")).toBeNull();
  expect(scores.textContent).not.toMatch(/\$/);
  expect(screen.getAllByRole("button", { name: /^World Bank, / }).length).toBeGreaterThan(0);
});

test("whatever the year, the page says that only 2026 can be scored at first", async () => {
  const FIRST = "Only 2026 can be scored at first: the forecasts here start with the editions of 2025, so 2026 is the first year forecast before it began. It is scored once EIA has recorded all twelve of its months.";
  for (const year of ["2025", "2026", "2028"]) {
    expect(await open(`/forecasts/compare?price=brent&year=${year}`)).toHaveTextContent(FIRST);
    cleanup();
  }
});
