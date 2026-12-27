// The summary above the Compare forecasters chart, as a visitor sees it, given the invented sample of forecasters.json.
// Every expected figure is read off the sample by hand (web/src/forecasters/fixtures/forecasters.json).
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CompareForecastersPage } from "./CompareForecastersPage";
import sample from "./fixtures/forecasters.json";
import { NotPublished } from "../publication";
import type { ForecastersFile } from "./types";

const serve = (file: object = structuredClone(sample)) => (name: string) =>
  name === "forecasters.json" ? Promise.resolve(file) : Promise.reject(new NotPublished(name));

// The visitor's clock, as in the page's own tests: late in 2026.
beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T10:00:00Z") }));
afterEach(() => { vi.useRealTimers(); history.replaceState(null, "", "/"); });

const open = async (address: string, file?: object) => {
  history.replaceState(null, "", address);
  render(<CompareForecastersPage load={serve(file)} />);
  return screen.findByRole("region", { name: /^The forecasts on / });
};
/** The lowest, the highest or the gap, with what is said under it. */
const stat = (summary: HTMLElement, name: string) => within(summary).getByText(name, { selector: "dt" }).closest("div")!;
/** A forecaster's row in the summary's list. */
const row = (summary: HTMLElement, name: string) => within(summary).getByRole("rowheader", { name }).closest("tr")!;
const cells = (tr: HTMLElement) => within(tr).getAllByRole("cell").map((cell) => cell.textContent);

test("at the latest date the summary gives the lowest and the highest forecast and the gap between them", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026");
  expect(summary).toHaveAccessibleName("The forecasts on 27 December 2026");
  // EIA December 2026 $95.80, World Bank October 2026 $91.00, Australia December 2026 $96.00.
  expect(stat(summary, "Lowest")).toHaveTextContent("Lowest $91.00 World Bank");
  expect(stat(summary, "Highest")).toHaveTextContent("Highest $96.00 Australia");
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $5.00");
});

/** A made-up forecaster with one edition, published on 1 December 2026, giving `value` for 2026. */
const madeUp = (series_id: string, name: string, counted: boolean, value: number) => ({
  series_id, name, publication: `${name} Outlook`, counted, note: null, read_on: "2026-12-26",
  editions: [{ edition: "2026-12", name: "December 2026", published_on: "2026-12-01", url: `https://example.org/${series_id}`,
    figures: [{ year: "2026", value, locator: "A1", available_from: "2026-12-01" }] }],
});

test("only the forecasters marked as counted enter the lowest, the highest and the gap", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  file.prices[0].forecasters = [madeUp("X_LOW", "Low Counted", true, 50), madeUp("X_TINY", "Tiny Uncounted", false, 10),
    madeUp("X_HIGH", "High Counted", true, 70), madeUp("X_HUGE", "Huge Uncounted", false, 100)];
  const summary = await open("/forecasts/compare?price=brent&year=2026", file);
  expect(stat(summary, "Lowest")).toHaveTextContent("Lowest $50.00 Low Counted");
  expect(stat(summary, "Highest")).toHaveTextContent("Highest $70.00 High Counted");
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $20.00");
  // Shown with their figures, but marked as not counted.
  expect(row(summary, "Tiny Uncounted")).toHaveTextContent("$10.00");
  expect(row(summary, "Tiny Uncounted")).toHaveTextContent("Not counted");
  expect(row(summary, "Huge Uncounted")).toHaveTextContent("Not counted");
  expect(row(summary, "High Counted")).not.toHaveTextContent("Not counted");
});

test("each forecaster's figure comes with its edition, publication day, age and latest change", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026");
  expect(cells(row(summary, "EIA"))).toEqual(
    ["$95.80", "December 2026", "9 December 2026", "18 days", "Up $0.95 from the November 2026 edition"]);
  expect(cells(row(summary, "World Bank"))).toEqual(
    ["$91.00", "October 2026", "28 October 2026", "60 days", "Up $5.00 from the April 2026 edition"]);
  expect(cells(row(summary, "Australia"))).toEqual(
    ["$96.00", "December 2026", "21 December 2026", "6 days", "Up $3.00 from the June 2026 edition"]);
  expect(cells(row(summary, "IMF"))).toEqual(
    ["$95.70 Not counted", "October 2026", "13 October 2026", "75 days", "Up $13.50 from the April 2026 edition"]);
});

test("a forecaster whose newest edition no longer covers the year, or with none by then, is named and left out", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  // Its only edition comes out after the visitor's today.
  const later = madeUp("X_LATER", "Later Bank", true, 40);
  later.editions[0].published_on = later.editions[0].figures[0].available_from = "2027-01-15";
  file.prices[0].forecasters.push(later);
  const summary = await open("/forecasts/compare?price=brent&year=2026", file);
  // The survey's fourth-quarter 2026 round asks about 2027 and 2028 only; its older rounds' figures for 2026 are not used.
  expect(within(summary).queryByRole("rowheader", { name: "ECB survey" })).toBeNull();
  expect(summary).toHaveTextContent(
    "ECB survey is left out: its newest edition by 27 December 2026, Fourth quarter of 2026, has no figure for 2026.");
  expect(within(summary).queryByRole("rowheader", { name: "Later Bank" })).toBeNull();
  expect(summary).toHaveTextContent("Later Bank is left out: it had published nothing by 27 December 2026.");
  expect(stat(summary, "Lowest")).toHaveTextContent("Lowest $91.00 World Bank");
});

const dateChoice = (name: RegExp) => screen.getByRole("radio", { name });

test("the visitor chooses the date: latest, the start of the year, or three or six months before it", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026");
  const chooser = within(summary).getByRole("radiogroup", { name: "Compare at" });
  expect(within(chooser).getAllByRole("radio").map((r) => r.closest("label")!.textContent)).toEqual([
    "Latest 27 December 2026", "Start of 2026 1 January 2026", "3 months before 1 October 2025", "6 months before 1 July 2025"]);
  expect(dateChoice(/^Latest/)).toBeChecked();
  await userEvent.click(dateChoice(/^Start of 2026/));
  expect(screen.getByRole("region", { name: "The forecasts on 1 January 2026" })).toBeInTheDocument();
  // EIA December 2025 $55.08, World Bank October 2025 $60.00, ECB survey fourth quarter of 2025 $64.40, Australia December 2025 $58.00.
  expect(stat(summary, "Lowest")).toHaveTextContent("Lowest $55.08 EIA");
  expect(stat(summary, "Highest")).toHaveTextContent("Highest $64.40 ECB survey");
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $9.32");
  expect(cells(row(summary, "World Bank"))).toEqual(
    ["$60.00", "October 2025", "29 October 2025", "64 days", "Unchanged from the April 2025 edition"]);
  await waitFor(() => expect(new URLSearchParams(location.search).get("date")).toBe("start"));
});

test("the address holds the chosen date, and the latest is left out of it", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026&date=6m");
  expect(summary).toHaveAccessibleName("The forecasts on 1 July 2025");
  expect(dateChoice(/^6 months before/)).toBeChecked();
  await userEvent.click(dateChoice(/^3 months before/));
  await waitFor(() => expect(location.search).toBe("?price=brent&year=2026&date=3m"));
  await userEvent.click(dateChoice(/^Latest/));
  await waitFor(() => expect(location.search).toBe("?price=brent&year=2026"));
});

test("a date still to come can't be chosen, and an address asking for one opens at the latest", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2027&date=start");
  expect(summary).toHaveAccessibleName("The forecasts on 27 December 2026");
  expect(dateChoice(/^Start of 2027/)).toBeDisabled();
  expect(dateChoice(/^Start of 2027/)).toHaveAccessibleName("Start of 2027 1 January 2027, still to come");
  expect(dateChoice(/^Latest/)).toBeChecked();
  expect(dateChoice(/^3 months before/)).toBeEnabled();
  await waitFor(() => expect(location.search).toBe("?price=brent&year=2027"));
});

test("once the year is over, the latest is its last day", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2025");
  expect(summary).toHaveAccessibleName("The forecasts on 31 December 2025");
  // EIA's December 2025 edition, not its January 2026 one, which has no figure for 2025 anyway.
  expect(cells(row(summary, "EIA"))).toEqual(
    ["$68.91", "December 2025", "9 December 2025", "22 days", "Up $0.49 from the November 2025 edition"]);
});

test("a corrected figure counts only from the day it was collected", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  const april = file.prices[0].forecasters.find((f) => f.series_id === "WB_BRENT")!.editions.find((e) => e.edition === "2026-04")!;
  // The World Bank's April 2026 edition gave $70.00 for 2027; a corrected $71.00 was collected on 15 July 2026.
  april.figures.find((f) => f.corrected)!.available_from = "2026-07-15";
  const summary = await open("/forecasts/compare?price=brent&year=2027&date=6m", file);
  expect(cells(row(summary, "World Bank"))).toEqual(
    ["$70.00", "April 2026", "28 April 2026", "64 days", "Up $5.00 from the October 2025 edition"]);
  await userEvent.click(dateChoice(/^3 months before/));
  expect(cells(row(summary, "World Bank"))).toEqual(
    ["$71.00", "April 2026", "28 April 2026, corrected 15 July 2026", "156 days", "Up $1.00 from its first copy"]);
});

test("the change in the gap is against three months earlier, over the same forecasters", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026");
  // On 27 September 2026: EIA September 2026 $92.94, World Bank April 2026 $86.00, Australia June 2026 $93.00, a gap of $7.00.
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $5.00 Down $2.00 since 27 September 2026, over the same 3 forecasters.");
  await userEvent.click(dateChoice(/^Start of 2026/));
  // On 1 October 2025: EIA $58.18, World Bank $60.00, ECB survey $65.10, Australia $60.00, a gap of $6.92.
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $9.32 Up $2.40 since 1 October 2025, over the same 4 forecasters.");
});

test("when not every forecaster had a figure three months earlier, the change is over those that had", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  const june = file.prices[0].forecasters.find((f) => f.series_id === "AU_REQ_BRENT")!.editions.find((e) => e.edition === "2026-06")!;
  june.figures = june.figures.filter((f) => f.year !== "2026");
  const summary = await open("/forecasts/compare?price=brent&year=2026", file);
  // Now EIA $95.80 and World Bank $91.00, $4.80 apart; on 27 September 2026 $92.94 and $86.00, $6.94 apart.
  expect(stat(summary, "Gap")).toHaveTextContent(
    "Gap $5.00 Over EIA and World Bank, the 2 with a figure on both days: down $2.14 since 27 September 2026.");
});

test("with fewer than two forecasters at both dates there is no change in the gap", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2028");
  // World Bank $70.00, ECB survey $74.10, Australia $71.00; on 27 September 2026 only the ECB survey had a figure for 2028.
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $4.10");
  expect(stat(summary, "Gap")).not.toHaveTextContent(/since/);
  expect(summary).toHaveTextContent("No change in the gap can be given: fewer than two of them had a figure on 27 September 2026.");
});

test("the number of forecasters counted is stated, and there is no median", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026");
  expect(summary).toHaveTextContent("3 forecasters counted: EIA, World Bank and Australia.");
  expect(summary).not.toHaveTextContent(/median/i);
});

test("with fewer than two forecasters counted there is no gap", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  file.prices[0].forecasters = file.prices[0].forecasters.filter((f) => ["BREPUUS", "WB_BRENT", "IMF_WEO_OIL"].includes(f.series_id));
  // For 2028 on 27 December 2026 only the World Bank's October 2026 edition has a figure.
  const summary = await open("/forecasts/compare?price=brent&year=2028", file);
  expect(summary).toHaveTextContent("1 forecaster counted: World Bank. With fewer than two there is no lowest, highest or gap.");
  expect(within(summary).queryByText("Gap", { selector: "dt" })).toBeNull();
  expect(cells(row(summary, "World Bank"))[0]).toBe("$70.00");
});

test("hiding a line on the chart doesn’t change the summary, and the page says so", async () => {
  const summary = await open("/forecasts/compare?price=brent&year=2026");
  expect(summary).toHaveTextContent("Hiding a line on the chart doesn’t change this summary.");
  await userEvent.click(screen.getByRole("checkbox", { name: /^World Bank/ }));
  expect(screen.queryAllByRole("button", { name: /^World Bank, / })).toHaveLength(0);
  expect(stat(summary, "Lowest")).toHaveTextContent("Lowest $91.00 World Bank");
  expect(row(summary, "World Bank")).toHaveTextContent("$91.00");
});

test("a forecaster taken off the site is in no number of the summary", async () => {
  // Publishing leaves a series that may not be shown out of the file.
  const file = structuredClone(sample) as ForecastersFile;
  file.prices[0].forecasters = file.prices[0].forecasters.filter((f) => f.series_id !== "WB_BRENT");
  const summary = await open("/forecasts/compare?price=brent&year=2026", file);
  // EIA $95.80 and Australia $96.00; on 27 September 2026 $92.94 and $93.00.
  expect(stat(summary, "Lowest")).toHaveTextContent("Lowest $95.80 EIA");
  expect(stat(summary, "Highest")).toHaveTextContent("Highest $96.00 Australia");
  expect(stat(summary, "Gap")).toHaveTextContent("Gap $0.20 Up $0.14 since 27 September 2026, over the same 2 forecasters.");
  expect(summary).toHaveTextContent("2 forecasters counted: EIA and Australia.");
  expect(summary).not.toHaveTextContent("World Bank");
});

test("an edition whose figure was not yet known on the chosen date gives way to the edition before", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  const december = file.prices[0].forecasters.find((f) => f.series_id === "BREPUUS")!.editions.find((e) => e.edition === "2026-12")!;
  // Its kept copy could first be known after the visitor's today, as a re-issued edition's can be.
  for (const figure of december.figures) figure.available_from = "2026-12-30";
  const summary = await open("/forecasts/compare?price=brent&year=2026", file);
  expect(cells(row(summary, "EIA"))).toEqual(
    ["$94.85", "November 2026", "9 November 2026", "48 days", "Up $0.96 from the October 2026 edition"]);
  expect(summary).not.toHaveTextContent("EIA is left out");
});
