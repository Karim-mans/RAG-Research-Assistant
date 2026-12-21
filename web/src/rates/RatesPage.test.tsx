import { render, screen, within } from "@testing-library/react";
import file from "../forecast/fixtures/rates.json";
import { RatesPage } from "./RatesPage";
import type { RatesFile, RatesUkPart } from "./types";

// Made-up values, written by the site's own builder (tests/forecast_fixtures.py): Bank Rate from January 2025 with its
// last change on 19 March 2026, and the Treasury's March 2026 edition.
const RATES = file as RatesFile;
const [UK] = RATES.parts as [RatesUkPart];
const NOTICES = [
  { id: "IUDBEDR", label: "UK Bank Rate", shown: true, credit: "Source: Bank of England Database, as read on 7 April 2026." },
  { id: "HMT_BANK_RATE_Q4", label: "Independent forecasts of UK Bank Rate", shown: true, credit: "Source: HM Treasury, March 2026 edition." },
];
const YEAR_2026 = UK.rate!.values.at(-1)!.url;


function open(part: Partial<RatesUkPart> = {}, off: string[] = []) {
  const files: Record<string, unknown> = {
    "rates.json": { ...RATES, parts: [{ ...UK, ...part }] },
    "series.json": { series: NOTICES.map((n) => off.includes(n.id) ? { ...n, shown: false, credit: null } : n) },
  };
  render(<RatesPage load={(name) => name in files ? Promise.resolve(files[name]) : Promise.reject(new Error("404"))} />);
  return screen.findByRole("region", { name: "United Kingdom" });
}

test("Bank Rate comes with the day it last changed, which leads to the Database's figures", async () => {
  const uk = await open();
  expect(uk).toHaveTextContent("Bank Rate is 3.50%, since it changed on 19 March 2026, as the Bank of England Database gave it on 7 April 2026.");
  expect(within(uk).getByRole("link", { name: "changed on 19 March 2026" })).toHaveAttribute("href", YEAR_2026);
  expect(uk).toHaveTextContent("Source: Bank of England Database, as read on 7 April 2026.");
  expect(within(uk).getByRole("link", { name: "The Bank of England Database" })).toHaveAttribute("href", UK.rate!.url);
});

test("every change held is listed with the year of the Database it was read from", async () => {
  const uk = await open();
  const rows = within(within(uk).getByRole("table", { name: /each day it changed/ })).getAllByRole("row").slice(1);
  expect(rows.map((row) => row.textContent)).toEqual([
    "2 January 2025 (first day held)4.75%Bank of England Database, 2025", "6 February 20254.50%Bank of England Database, 2025",
    "8 May 20254.25%Bank of England Database, 2025", "7 August 20254.00%Bank of England Database, 2025",
    "18 December 20253.75%Bank of England Database, 2025", "19 March 20263.50%Bank of England Database, 2026",
  ]);
  expect(within(rows[5]).getByRole("link")).toHaveAttribute("href", YEAR_2026);
});

test("a rate that has not changed since the first day held says so", async () => {
  const first = { day: "2026-01-02", value: 3.75, url: YEAR_2026, changed: false };
  const uk = await open({ rate: { ...UK.rate!, values: [first] } });
  expect(uk).toHaveTextContent("Bank Rate is 3.75%, unchanged since at least 2 January 2026, the first day this site holds, as");
  expect(uk).not.toHaveTextContent(/changed on/);
});

test("the chart runs the rate at each month's end, to the last month over when it was read, into each forecast", async () => {
  const uk = await open();
  const chart = within(uk).getByRole("group", { name: "UK Bank Rate, Bank Rate at the end of each month, per cent" });
  expect(within(chart).getByRole("button", { name: /^March 2026: 3\.50%, history/ })).toBeInTheDocument();
  expect(within(chart).getByRole("button", { name: /^February 2026: 3\.75%, history/ })).toBeInTheDocument();
  expect(within(chart).queryByRole("button", { name: /^April 2026/ })).toBeNull(); // read on 7 April: unknown after
  // However late the page is opened: a collection that stopped draws no months it did not see.
  expect(UK.rate!.read_on).toBe("2026-04-07");
  expect(within(chart).getByRole("img", { name: "Forecast for Q4 2026: average 3.31%, lowest 3.00%, highest 3.75%" })).toBeInTheDocument();
  expect(within(chart).getByRole("img", { name: "Forecast for Q4 2027: average 3.19%, lowest 2.50%, highest 3.75%" })).toBeInTheDocument();
});

test("the forecasts say who made them, lead to their rows and give the publication's own words for the figure", async () => {
  const uk = await open();
  expect(uk).toHaveTextContent(/collected by HM Treasury in its March 2026 edition\. They are not the government’s own forecasts/);
  expect(uk).toHaveTextContent(/The group of forecasters changes over time/);
  const rows = within(within(uk).getByRole("table", { name: "Expected Bank Rate in the fourth quarter" })).getAllByRole("row");
  expect(rows[1]).toHaveTextContent("October to December 20263.31%3.00%3.75%rows 32, 34, 30");
  expect(within(uk).getByRole("link", { name: "the Treasury’s file of averages" })).toHaveAttribute("href", UK.forecasts!.url);
  // The rule is not settled, so the page says why and compares nothing.
  expect(uk).toHaveTextContent("The Treasury’s publication calls this figure “Official Bank rate (level in Q4, %)”.");
  expect(uk).toHaveTextContent(/whether the level in the fourth quarter is the rate at the end of the quarter or its average/);
  expect(uk).not.toHaveTextContent(/bias|size of error|percentage points? (too )?(high|low)/i);
});

test("the Bank of England's report is linked and none of its forecasts or minutes shown", async () => {
  const uk = await open();
  expect(within(uk).getByRole("link", { name: "Monetary Policy Report" }))
    .toHaveAttribute("href", "https://www.bankofengland.co.uk/monetary-policy-report/monetary-policy-report");
  expect(uk).toHaveTextContent("This site does not show the Bank of England’s own forecasts or the minutes of its decisions.");
});

test("a series taken off the site says so, and one not collected yet says that", async () => {
  let uk = await open({ rate: null, forecasts: null }, ["IUDBEDR"]);
  expect(within(uk).getByRole("status")).toHaveTextContent("UK Bank Rate is not shown on this site at present");
  expect(uk).toHaveTextContent("The forecasts have not been collected yet.");
  document.body.innerHTML = "";
  uk = await open({ rate: null }, []);
  expect(uk).toHaveTextContent("Bank Rate has not been collected yet.");
  expect(within(uk).getByRole("table", { name: "Expected Bank Rate in the fourth quarter" })).toBeInTheDocument();
});

test("the page is about the UK alone until US rates are added", async () => {
  await open();
  expect(screen.getByRole("heading", { level: 1, name: "Interest rates" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "United States" })).toBeNull();
});

test("without the file the page says so", async () => {
  render(<RatesPage load={() => Promise.reject(new Error("404"))} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The interest rate data is not available yet.");
});
