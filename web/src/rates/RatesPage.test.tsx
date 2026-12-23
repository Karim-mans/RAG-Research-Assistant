import { render, screen, within } from "@testing-library/react";
import file from "../forecast/fixtures/rates.json";
import { RatesPage } from "./RatesPage";
import type { RatesFile, RatesUkPart, RatesUsPart } from "./types";

// Written by the site's own builder (tests/forecast_fixtures.py): made-up Bank Rate from January 2025 with its last change
// on 19 March 2026, and the Treasury's March 2026 edition; the Fed's real statements and projection pages to March 2026.
const RATES = file as RatesFile;
const [UK, US] = RATES.parts as [RatesUkPart, RatesUsPart];
const NOTICES = [
  { id: "IUDBEDR", label: "UK Bank Rate", shown: true, credit: "Source: Bank of England Database, as read on 7 April 2026." },
  { id: "HMT_BANK_RATE_Q4", label: "Independent forecasts of UK Bank Rate", shown: true, credit: "Source: HM Treasury, March 2026 edition." },
  { id: "FED_TARGET_RANGE", label: "US federal funds target range", shown: true, credit: "Source: Federal Reserve, to the statement of 18 March 2026." },
  { id: "FED_RATE_YEAR_END", label: "Fed officials' projections of the federal funds rate", shown: true, credit: "Source: Federal Reserve, to the meeting of 18 March 2026." },
];
const STATEMENT = "https://www.federalreserve.gov/newsevents/pressreleases/monetary{}a.htm";
const YEAR_2026 = UK.rate!.values.at(-1)!.url;


function open(part: Partial<RatesUkPart> = {}, off: string[] = []) {
  openWith([{ ...UK, ...part }], off);
  return screen.findByRole("region", { name: "United Kingdom" });
}

function openUs(part: Partial<RatesUsPart> = {}, off: string[] = []) {
  openWith([UK, { ...US, ...part }], off);
  return screen.findByRole("region", { name: "United States" });
}

function openWith(parts: unknown[], off: string[]) {
  const files: Record<string, unknown> = {
    "rates.json": { ...RATES, parts },
    "series.json": { series: NOTICES.map((n) => off.includes(n.id) ? { ...n, shown: false, credit: null } : n) },
  };
  render(<RatesPage load={(name) => name in files ? Promise.resolve(files[name]) : Promise.reject(new Error("404"))} />);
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

test("the US part is headed as the Fed's projections and the rate that followed, and calls them officials' views", async () => {
  const us = await openUs();
  expect(within(us).getByRole("heading", { level: 3 })).toHaveTextContent(/^Fed projections and the rate that followed$/);
  expect(us).toHaveTextContent("These are what Fed officials thought appropriate policy, not a promise or a prediction of what the Fed would do.");
});

test("the US rate is the middle of the target range, with the day it last changed and the statements", async () => {
  const us = await openUs();
  expect(us).toHaveTextContent("The Federal Reserve’s target range for the federal funds rate is 3.50% to 3.75%, whose middle is 3.625%, "
    + "since it was lowered on 10 December 2025. The newest statement held, of 18 March 2026, kept it.");
  expect(within(us).getByRole("link", { name: "lowered on 10 December 2025" })).toHaveAttribute("href", STATEMENT.replace("{}", "20251210"));
  expect(within(us).getAllByRole("link", { name: "18 March 2026" })[0]).toHaveAttribute("href", STATEMENT.replace("{}", "20260318"));
  const rows = within(within(us).getByRole("table", { name: /as each statement set it/ })).getAllByRole("row").slice(1);
  expect(rows.map((row) => row.textContent)).toEqual([
    "29 January 2025kept4.25% to 4.50%4.375%", "19 March 2025kept4.25% to 4.50%4.375%", "7 May 2025kept4.25% to 4.50%4.375%",
    "18 June 2025kept4.25% to 4.50%4.375%", "30 July 2025kept4.25% to 4.50%4.375%", "17 September 2025lowered4.00% to 4.25%4.125%",
    "29 October 2025lowered3.75% to 4.00%3.875%", "10 December 2025lowered3.50% to 3.75%3.625%",
    "28 January 2026kept3.50% to 3.75%3.625%", "18 March 2026kept3.50% to 3.75%3.625%",
  ]);
  expect(us).toHaveTextContent("Source: Federal Reserve, to the statement of 18 March 2026.");
});

test("the US chart draws the middle at each month's end to the last month over at the newest statement, and no projection", async () => {
  const us = await openUs();
  const chart = within(us).getByRole("group", { name: "US federal funds rate, middle of the target range at the end of each month, per cent" });
  expect(within(chart).getByRole("button", { name: /^February 2026: 3\.625%, history/ })).toBeInTheDocument();
  expect(within(chart).getByRole("button", { name: /^November 2025: 3\.875%, history/ })).toBeInTheDocument();
  expect(within(chart).queryByRole("button", { name: /^March 2026/ })).toBeNull();
  expect(within(chart).queryByRole("img", { name: /^Forecast for/ })).toBeNull();
  // The two countries never share a chart.
  const uk = screen.getByRole("region", { name: "United Kingdom" });
  expect(within(uk).getAllByRole("group").map((g) => g.getAttribute("aria-label"))).not.toContain(chart.getAttribute("aria-label"));
  expect(within(chart).queryByText(/Bank Rate/)).toBeNull();
});

test("each meeting's year-end medians are listed with the meeting and its page, beside the middle at each year end known", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: "Median projection of the appropriate federal funds rate at the end of each year" });
  expect(within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Meeting", "End of 2025", "End of 2026", "End of 2027", "End of 2028", "Source"],
    ["19 March 2025", "3.9%", "3.4%", "3.1%", "not given", "Table 1, 19 March 2025"],
    ["18 June 2025", "3.9%", "3.6%", "3.4%", "not given", "Table 1, 18 June 2025"],
    ["17 September 2025", "3.6%", "3.4%", "3.1%", "3.1%", "Table 1, 17 September 2025"],
    ["10 December 2025", "3.6%", "3.4%", "3.1%", "3.1%", "Table 1, 10 December 2025"],
    ["18 March 2026", "not given", "3.4%", "3.1%", "3.1%", "Table 1, 18 March 2026"],
    ["Middle of the target range at the end of the year", "3.625%", "not known yet", "not known yet", "not known yet", ""],
  ]);
  expect(within(table).getByRole("link", { name: "Table 1, 10 December 2025" }))
    .toHaveAttribute("href", "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20251210.htm");
  expect(us).toHaveTextContent(/defines the figure as follows: “The projections for the federal funds rate are the value of the midpoint/);
  expect(us).toHaveTextContent(/compared with the middle of the target range .* at the end of the year, .*, in hundredths of a percentage point\./);
});

test("how past rate projections did is a table by lead time, with bias and size named apart and too few years saying so", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: "How past Fed rate projections did, by lead time" });
  expect(within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Lead time", "Forecasts", "Target periods", "Years",
      "Bias against the middle of the target range the statements set",
      "Average size of error against the middle of the target range the statements set"],
    // The 2025 medians of four meetings against 3.625%: one year, so counted but with no average.
    ["0 to 5 months", "2", "1", "1 (2025), few", "no average: fewer than 3 years", "no average: fewer than 3 years"],
    ["6 to 11 months", "2", "1", "1 (2025), few", "no average: fewer than 3 years", "no average: fewer than 3 years"],
    ["12 to 23 months", "0", "0", "none", "none", "none"],
    ["24 months or more", "0", "0", "none", "none", "none"],
  ]);
  expect(us).toHaveTextContent(/The bias is the average error with its sign: whether forecasts ran too high or too low\. The average size of error ignores the sign/);
  expect(us).toHaveTextContent(/does not on its own mean the forecasts were accurate/);
  expect(us).toHaveTextContent(/in hundredths of a percentage point, so a positive error means the forecast was too high\. Lead time is the months from publication to December of the target year\./);
  expect(us).toHaveTextContent("A band resting on fewer than 5 years is marked as few, and one resting on fewer than 3 years shows no average.");
});

test("scored bands show the bias with its sign and the size without", async () => {
  const accuracy = {
    ...US.projections!.accuracy!,
    bands: US.projections!.accuracy!.bands.map((band) => band.band === "6-11"
      ? { ...band, years: ["2022", "2023", "2024", "2025"], latest: { bias: -12.5, size: 27.5 } } : band),
    years_differ: true,
  };
  const us = await openUs({ projections: { ...US.projections!, accuracy } });
  const row = within(us).getByRole("row", { name: /6 to 11 months/ });
  expect(Array.from(row.children, (c) => c.textContent)).toEqual(["6 to 11 months", "2", "1", "4 (2022 to 2025), few", "−12.5", "27.5"]);
  expect(us).toHaveTextContent("The bands rest on different years, so a longer lead time is not simply worse or better.");
});

test("the Treasury's Bank Rate forecasts say why they have no accuracy figure", async () => {
  const uk = await open();
  expect(uk).toHaveTextContent(/No accuracy figure is given\. Its data definitions add only “Official Bank Rate \(Q4\)/);
  expect(within(uk).queryByRole("table", { name: /How past/ })).toBeNull();
});

test("the US blocks taken off the site say so, and the UK part stays as it was", async () => {
  let us = await openUs({ rate: null, projections: null }, ["FED_TARGET_RANGE", "FED_RATE_YEAR_END"]);
  expect(within(us).getAllByRole("status").map((s) => s.textContent)).toEqual([
    "US federal funds target range is not shown on this site at present.",
    "Fed officials' projections of the federal funds rate is not shown on this site at present.",
  ]);
  expect(screen.getByRole("region", { name: "United Kingdom" })).toHaveTextContent("Bank Rate is 3.50%");
  document.body.innerHTML = "";
  us = await openUs({ rate: null });
  expect(us).toHaveTextContent("The Federal Reserve’s statements have not been collected yet.");
  expect(within(us).queryByRole("row", { name: /Middle of the target range/ })).toBeNull();
  expect(within(us).getByRole("table", { name: "Median projection of the appropriate federal funds rate at the end of each year" })).toBeInTheDocument();
});

test("a file without a US part says the Fed's figures are yet to be collected", async () => {
  await open();
  const us = screen.getByRole("region", { name: "United States" });
  expect(us).toHaveTextContent("The Federal Reserve’s statements have not been collected yet.");
  expect(us).toHaveTextContent("The Fed’s projections have not been collected yet.");
});

test("without the file the page says so", async () => {
  render(<RatesPage load={() => Promise.reject(new Error("404"))} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The interest rate data is not available yet.");
});
