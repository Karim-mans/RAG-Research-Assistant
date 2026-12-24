import { render, screen, within } from "@testing-library/react";
import file from "../forecast/fixtures/inflation.json";
import { InflationPage } from "./InflationPage";
import type { InflationFile, UkPart, UsPart } from "./types";

// Written by the site's own builder (tests/forecast_fixtures.py): made-up values, but for the Fed's projections, which are
// those of its real projection pages to March 2026.
const INFLATION = file as InflationFile;
const [UK, US] = INFLATION.parts as [UkPart, UsPart];
const NOTICES = [
  { id: "D7G7", label: "UK consumer price inflation", shown: true, credit: "Source: ONS, values through March 2026." },
  { id: "HMT_CPI_Q4", label: "Independent forecasts of UK inflation", shown: true, credit: "Source: HM Treasury, March 2026 edition." },
  { id: "CUUR0000SA0", label: "US consumer price inflation", shown: true, credit: "Source: BLS, values through February 2026." },
  { id: "CICPIUS", label: "EIA’s forecast of US consumer prices", shown: true, credit: "Source: EIA, Short-Term Energy Outlook (7 April 2026)" },
  {
    id: "DPCERG", label: "US PCE inflation", shown: true,
    credit: "Source: BEA, values through February 2026. This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified by BEA.",
  },
  { id: "FED_PCE_Q4", label: "Fed officials' projections of PCE inflation", shown: true, credit: "Source: Federal Reserve, to the meeting of 18 March 2026." },
  {
    id: "DPCCRG", label: "US PCE inflation excluding food and energy", shown: true,
    credit: "Source: BEA, excluding food and energy, values through February 2026. This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified by BEA.",
  },
];
const BEA_NOTICE = "This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified by BEA.";

function openWith(parts: unknown[], off: string[] = []) {
  const files: Record<string, unknown> = {
    "inflation.json": { ...INFLATION, parts },
    "series.json": { series: NOTICES.map((n) => off.includes(n.id) ? { ...n, shown: false, credit: null } : n) },
  };
  render(<InflationPage load={(name) => name in files ? Promise.resolve(files[name]) : Promise.reject(new Error("404"))} />);
}

function open(part: Partial<UkPart> = {}, off: string[] = []) {
  openWith([{ ...UK, ...part }], off);
  return screen.findByRole("region", { name: "United Kingdom" });
}

function openUs(part: Partial<UsPart> = {}, off: string[] = []) {
  openWith([UK, { ...US, ...part }], off);
  return screen.findByRole("region", { name: "United States" });
}

test("the latest figure comes with its month, its release day and a link to the release", async () => {
  const uk = await open();
  expect(uk).toHaveTextContent("UK consumer prices rose 2.6% in the year to March 2026");
  expect(within(uk).getByRole("link", { name: "released on 7 April 2026" }))
    .toHaveAttribute("href", "https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/march2026");
  expect(uk).toHaveTextContent(/Consumer Prices Index \(CPI\)/);
  expect(uk).toHaveTextContent("Source: ONS, values through March 2026.");
  expect(within(uk).getByRole("link", { name: "The ONS series" })).toHaveAttribute("href", UK.figures!.url);
});

test("a fall is called a fall, and a month whose release is not held links to the series", async () => {
  const last = { period: "2026-03", value: -0.1, released_on: null, url: null };
  const uk = await open({ figures: { ...UK.figures!, values: [...UK.figures!.values.slice(0, -1), last] } });
  expect(uk).toHaveTextContent("UK consumer prices fell 0.1% in the year to March 2026");
  expect(uk).not.toHaveTextContent(/released on/);
});

test("the chart runs past figures into each forecast with its range, and joins no line between forecasts", async () => {
  const uk = await open();
  const chart = within(uk).getByRole("group", { name: "UK inflation, yearly change in consumer prices, per cent" });
  expect(within(chart).getByRole("button", { name: "March 2026: 2.6%, history" })).toBeInTheDocument();
  expect(within(chart).getByRole("img", { name: "Forecast for Q4 2026: average 2.4%, lowest 1.9%, highest 3.4%" })).toBeInTheDocument();
  expect(within(chart).getByRole("img", { name: "Forecast for Q4 2027: average 2.1%, lowest 1.3%, highest 3.1%" })).toBeInTheDocument();
  expect(chart.querySelector(".forecast[d]")?.getAttribute("d") ?? "").not.toMatch(/L/);
});

test("each forecast leads to the row of the file it was read from", async () => {
  const uk = await open();
  const table = within(uk).getByRole("table", { name: /fourth quarter/ });
  expect(within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Forecast for", "Average", "Lowest", "Highest", "Read from"],
    ["October to December 2026", "2.4%", "1.9%", "3.4%", "rows 12, 14, 10"],
    ["October to December 2027", "2.1%", "1.3%", "3.1%", "rows 22, 24, 20"],
  ]);
  expect(within(uk).getByRole("link", { name: "the Treasury’s file of averages" })).toHaveAttribute("href", UK.forecasts!.url);
});

test("the page says who made the forecasts, that the group changes and that they are not the government's", async () => {
  const uk = await open();
  expect(uk).toHaveTextContent(/banks, research groups and other organisations, collected by HM Treasury in its March 2026 edition/);
  expect(uk).toHaveTextContent(/The group of forecasters changes over time/);
  expect(uk).toHaveTextContent(/not the government’s own forecasts/);
});

test("the Bank of England's report is linked and none of its forecasts shown", async () => {
  const uk = await open();
  expect(within(uk).getByRole("link", { name: "Monetary Policy Report" })).toHaveAttribute("href", expect.stringMatching(/^https:\/\/www\.bankofengland\.co\.uk\//));
  expect(uk).toHaveTextContent(/does not show the Bank of England’s forecasts/);
});

test("before any forecast was collected the figures stand alone, and the page says so", async () => {
  const uk = await open({ forecasts: null });
  expect(uk).toHaveTextContent("The forecasts have not been collected yet.");
  expect(within(uk).getByRole("group", { name: /UK inflation/ })).toBeInTheDocument();
  expect(within(uk).queryByRole("table")).toBeNull();
});

test("a forecast whose range is missing shows its average and says so", async () => {
  const [first, second] = UK.forecasts!.targets;
  const uk = await open({ forecasts: { ...UK.forecasts!, targets: [{ ...first, lowest: null, highest: null }, second] } });
  expect(within(uk).getAllByRole("cell", { name: "not given" })).toHaveLength(2);
  expect(within(uk).getByRole("img", { name: "Forecast for Q4 2026: average 2.4%" })).toBeInTheDocument();
});

test.each([
  // Publishing drops the forecasts' accuracy with D7G7: it would show what the ONS figures were.
  ["D7G7", { figures: null, forecasts: { ...UK.forecasts!, accuracy: null } }, "UK consumer price inflation is not shown on this site at present."],
  ["HMT_CPI_Q4", { forecasts: null }, "Independent forecasts of UK inflation is not shown on this site at present."],
])("%s taken off the site is named, and the other stays", async (id, part, text) => {
  const uk = await open(part, [id]);
  expect(within(uk).getByRole("status")).toHaveTextContent(text);
  expect(within(uk).queryAllByRole("table")).toHaveLength(id === "D7G7" ? 1 : 0);
  expect(uk).not.toHaveTextContent("have not been collected yet");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("without the file the page says so", async () => {
  render(<InflationPage load={() => Promise.reject(new Error("404"))} />);
  expect(screen.getByRole("heading", { level: 1, name: "Inflation" })).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent("The inflation data is not available yet. Please try again later.");
});

test("the latest official US rate comes with its month and its release", async () => {
  const us = await openUs();
  expect(us).toHaveTextContent("US consumer prices rose 3.3% in the year to February 2026");
  expect(within(us).getByRole("link", { name: "released on 11 March 2026" }))
    .toHaveAttribute("href", "https://www.bls.gov/news.release/archives/cpi_03112026.htm");
  expect(us).toHaveTextContent("Source: BLS, values through February 2026.");
  expect(us).toHaveTextContent("This site does not have the text of BLS’s newer releases, so it shows their figures only.");
});

test("the latest official rate is the last month that has one", async () => {
  const figures = US.figures!;
  const last = { period: "2026-03", value: null, released_on: null, url: null, missing: "no figure" };
  expect(await openUs({ figures: { ...figures, values: [...figures.values, last] } }))
    .toHaveTextContent("rose 3.3% in the year to February 2026");
});

test("the page says which US measure this is and that it is not the Federal Reserve's", async () => {
  const us = await openUs();
  expect(us).toHaveTextContent(/Consumer Price Index \(CPI\)/);
  expect(us).toHaveTextContent(/not the PCE measure that the Federal Reserve’s 2% target refers to/);
  expect(us).toHaveTextContent(/seasonally adjusted/);
});

test("each country has a chart of its own, and the US one draws EIA's edition alone", async () => {
  const us = await openUs();
  const chart = within(us).getByRole("group", { name: "April 2026 edition, yearly change in US consumer prices, per cent" });
  expect(within(us).getAllByRole("group", { name: /consumer prices, per cent/ })).toHaveLength(1);
  expect(within(chart).getByRole("button", { name: "February 2026: 3.3%, history" })).toBeInTheDocument();
  expect(within(chart).getByRole("button", { name: "December 2026: 3.6%, forecast" })).toBeInTheDocument();
  expect(within(chart).queryByRole("button", { name: /UK|October 2025|October 2026/ })).toBeNull();
  expect(screen.getByRole("region", { name: "United Kingdom" })).toContainElement(screen.getByRole("group", { name: /UK inflation/ }));
});

test("the line breaks at the two months without a rate, and the page says why", async () => {
  const us = await openUs();
  expect(us.querySelector("path.history")!.getAttribute("d")!.match(/M/g)).toHaveLength(2);
  expect(us).toHaveTextContent(/No rate is shown for October 2025: the Bureau of Labor Statistics published no figure for October 2025/);
  expect(us).toHaveTextContent(/No rate is shown for October 2026: it compares prices with October 2025/);
});

test("it says who forecast, when, and that the history is this edition's", async () => {
  const us = await openUs();
  expect(us).toHaveTextContent(/U\.S\. Energy Information Administration \(EIA\).*released on 7 April 2026/);
  expect(us).toHaveTextContent(/may have been revised since they were first published/);
  expect(us).toHaveTextContent("March 2026 rests on EIA’s own estimate, since this edition has no official figure for it yet.");
});

test("every US rate leads to the two cells it was worked out from", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: /Yearly change/, hidden: true });
  const rows = within(table).getAllByRole("row", { hidden: true }).map((row) => Array.from(row.children, (c) => c.textContent));
  expect(rows[0]).toEqual(["Month", "Yearly change", "In this edition", "Index (cell)", "A year earlier (cell)"]);
  expect(us).toHaveTextContent("Short-Term Energy Outlook (7 April 2026). The cells are in sheet 9atab");
  expect(rows).toContainEqual(["February 2026", "3.3%", "published figure", "3.289 (AB6)", "3.18436 (P6)"]);
  expect(rows).toContainEqual(["March 2026", "3.3%", "EIA’s estimate", "3.2984745678 (AC6)", "3.19264 (Q6)"]);
  expect(rows).toContainEqual(["December 2026", "3.6%", "forecast", "3.3879345678 (AL6)", "3.27076 (Z6)"]);
  expect(rows).toContainEqual(["October 2025", "none", "no figure", "none", "3.15204 (L6)"]);
  expect(within(us).getByRole("link", { name: "apr26_base.xlsx" })).toHaveAttribute("href", US.outlook!.url);
});

test("an edition with its own estimate of October 2025 has it labelled, not used", async () => {
  const values = US.outlook!.values.map((v) => v.period === "2025-10"
    ? { ...v, kind: "estimate" as const, index: { value: 3.2612345678, cell: "X6" } } : v);
  const us = await openUs({ outlook: { ...US.outlook!, values } });
  expect(us).toHaveTextContent(/No rate is shown for October 2025:.*EIA’s own estimate of the index for October 2025, 3\.2612345678 \(X6\), which is not a published figure/);
  const chart = within(us).getByRole("group", { name: /April 2026 edition/ });
  expect(within(chart).queryByRole("button", { name: /October 2025/ })).toBeNull();
});

test("without EIA's forecast the official rates are drawn alone", async () => {
  const us = await openUs({ outlook: null });
  const chart = within(us).getByRole("group", { name: "US inflation, yearly change in US consumer prices, per cent" });
  expect(within(chart).getByRole("button", { name: "February 2026: 3.3%, history" })).toBeInTheDocument();
  expect(us.querySelector("path.history")!.getAttribute("d")!.match(/M/g)).toHaveLength(2);
  expect(us).toHaveTextContent("EIA’s forecast has not been collected yet.");
  expect(us).toHaveTextContent(/No rate is shown for October 2025/);
});

test("without the official figures the page says so, and EIA's line stays", async () => {
  const us = await openUs({ figures: null });
  expect(us).toHaveTextContent("The official US figures have not been collected yet.");
  expect(within(us).getByRole("group", { name: /April 2026 edition/ })).toBeInTheDocument();
});

test.each([
  ["CUUR0000SA0", { figures: null }, "US consumer price inflation is not shown on this site at present."],
  ["CICPIUS", { outlook: null }, "EIA’s forecast of US consumer prices is not shown on this site at present."],
])("%s taken off the site is named, and the other US series stays", async (id, part, text) => {
  const us = await openUs(part, [id]);
  expect(within(us).getByRole("status")).toHaveTextContent(text);
  expect(within(us).getByRole("group", { name: /US consumer prices/ })).toBeInTheDocument();
  expect(us).not.toHaveTextContent("collected yet");
});

test("a country the file lacks says so and leaves the other alone", async () => {
  openWith([US]);
  const uk = await screen.findByRole("region", { name: "United Kingdom" });
  expect(uk).toHaveTextContent("The official UK figures have not been collected yet.");
  expect(screen.getByRole("region", { name: "United States" })).toHaveTextContent("rose 3.3%");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("PCE inflation has a chart of its own, apart from consumer prices, saying what it is", async () => {
  const us = await openUs();
  const chart = within(us).getByRole("group", { name: "US PCE inflation, yearly change in US PCE prices, per cent" });
  // BEA published October 2025, so PCE has a rate for it where the consumer price index has none.
  expect(within(chart).getByRole("button", { name: "October 2025: 2.7%, history" })).toBeInTheDocument();
  expect(within(chart).getByRole("button", { name: "February 2026: 2.8%, history" })).toBeInTheDocument();
  const prices = within(us).getByRole("group", { name: /April 2026 edition, yearly change in US consumer prices/ });
  expect(within(prices).queryByRole("button", { name: /2\.8%/ })).toBeNull();
  expect(us).toHaveTextContent("PCE prices rose 2.8% in the year to February 2026.");
  expect(us).toHaveTextContent(/measure that the Federal Reserve’s 2% target and its projections refer to/);
  expect(us).toHaveTextContent(/not always what was known at the time/);
});

test("each year's fourth quarter on the fourth quarter before is given with the day it was first held", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: /^Rise in PCE prices in the fourth quarter.*Fed’s projections/ });
  expect(within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Year", "Latest", "First held by this site"],
    ["October to December 2024", "2.5% (held since 27 February 2026)", "the same"],
    ["October to December 2025", "2.7% (held since 27 February 2026)", "the same"],
    ["October to December 2026", "none: the site holds no figure for October 2026", "the same"],
  ]);
});

test("a month BEA revised shows the figure first held beside the latest, each with its day", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: /^PCE price index \(2017 = 100\): the figure first held and the latest/, hidden: true });
  expect(within(table).getAllByRole("row", { hidden: true }).map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Month", "First held", "Latest"],
    ["January 2026", "126.3 (held since 27 February 2026)", "128.845 (held since 27 March 2026)"],
  ]);
});

test("BEA's notice stands right under the PCE chart", async () => {
  const us = await openUs();
  expect(us).toHaveTextContent(`Source: BEA, values through February 2026. ${BEA_NOTICE} BEA’s PCE price index`);
  const chart = within(us).getByRole("group", { name: /^US PCE inflation, / });
  const notice = within(us).getAllByText((_, element) => element?.className === "credit" && element.textContent!.includes(BEA_NOTICE))[0];
  const table = within(us).getByRole("table", { name: /^Rise in PCE prices in the fourth quarter/ });
  expect(chart.compareDocumentPosition(notice) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(notice.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("BEA's notice stays when no credit is given", async () => {
  render(<InflationPage load={(name) => Promise.resolve(name === "series.json" ? { series: [] } : { ...INFLATION, parts: [UK, US] })} />);
  expect(await screen.findByRole("region", { name: "United States" })).toHaveTextContent(`${BEA_NOTICE} BEA’s PCE price index`);
});

test("PCE without food and energy has a chart of its own under the all-items one, with its own fourth-quarter rates", async () => {
  const us = await openUs();
  const all = within(us).getByRole("group", { name: "US PCE inflation, yearly change in US PCE prices, per cent" });
  const core = within(us).getByRole("group", {
    name: "US PCE inflation excluding food and energy, yearly change in US PCE prices excluding food and energy, per cent",
  });
  expect(all.compareDocumentPosition(core) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(core).getByRole("button", { name: "February 2026: 3.0%, history" })).toBeInTheDocument();
  expect(us).toHaveTextContent("PCE prices excluding food and energy rose 3.0% in the year to February 2026.");
  expect(us).toHaveTextContent(`Source: BEA, excluding food and energy, values through February 2026. ${BEA_NOTICE}`);
  const table = within(us).getByRole("table", { name: /^Rise in PCE prices excluding food and energy in the fourth quarter/ });
  expect(within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Year", "Latest", "First held by this site"],
    ["October to December 2024", "2.9% (held since 27 February 2026)", "the same"],
    ["October to December 2025", "2.8% (held since 27 February 2026)", "the same"],
    ["October to December 2026", "none: the site holds no figure for October 2026", "the same"],
  ]);
  const revised = within(us).getByRole("table", { name: /^PCE price index excluding food and energy/, hidden: true });
  expect(within(revised).getAllByRole("row", { hidden: true })[1]).toHaveTextContent(
    "January 2026128.1 (held since 27 February 2026)128.27 (held since 27 March 2026)");
});

test("each PCE measure is taken off alone", async () => {
  const us = await openUs({ pce_core: null }, ["DPCCRG"]);
  expect(within(us).getByRole("status")).toHaveTextContent("US PCE inflation excluding food and energy is not shown on this site at present.");
  expect(within(us).queryByRole("group", { name: /excluding food and energy/ })).toBeNull();
  expect(within(us).getByRole("group", { name: /^US PCE inflation, / })).toBeInTheDocument();
});

test("PCE taken off the site is named, and consumer prices stay", async () => {
  const us = await openUs({ pce: null, pce_core: null }, ["DPCERG", "DPCCRG"]);
  expect(within(us).getAllByRole("status")[0]).toHaveTextContent("US PCE inflation is not shown on this site at present.");
  expect(within(us).queryByRole("group", { name: /PCE/ })).toBeNull();
  expect(within(us).getByRole("group", { name: /US consumer prices/ })).toBeInTheDocument();
  expect(us).not.toHaveTextContent(BEA_NOTICE);
});

test("before PCE is collected the page says so", async () => {
  const us = await openUs({ pce: null, pce_core: null });
  expect(us).toHaveTextContent("The PCE figures have not been collected yet.");
  expect(us).toHaveTextContent("The PCE figures excluding food and energy have not been collected yet.");
});

test("the Fed's PCE projections are a table of their own, by meeting, with each meeting's page", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: "Median projection of PCE inflation, fourth quarter on fourth quarter" });
  expect(within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent))).toEqual([
    ["Meeting", "Q4 2025", "Q4 2026", "Q4 2027", "Q4 2028", "Source"],
    ["19 March 2025", "2.7%", "2.2%", "2.0%", "not given", "Table 1, 19 March 2025"],
    ["18 June 2025", "3.0%", "2.4%", "2.1%", "not given", "Table 1, 18 June 2025"],
    ["17 September 2025", "3.0%", "2.6%", "2.1%", "2.0%", "Table 1, 17 September 2025"],
    ["10 December 2025", "2.9%", "2.4%", "2.1%", "2.0%", "Table 1, 10 December 2025"],
    ["18 March 2026", "not given", "2.7%", "2.2%", "2.0%", "Table 1, 18 March 2026"],
  ]);
  expect(within(table).getByRole("link", { name: "Table 1, 18 March 2026" }))
    .toHaveAttribute("href", "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20260318.htm");
  expect(us).toHaveTextContent(/PCE is a different measure from the consumer price index \(CPI\) above, so the two are never drawn together/);
  expect(us).toHaveTextContent("Source: Federal Reserve, to the meeting of 18 March 2026.");
});

test("PCE is never drawn on the consumer price chart", async () => {
  const us = await openUs();
  const charts = within(us).getAllByRole("group", { name: /consumer prices, per cent/ });
  expect(charts).toHaveLength(1);
  expect(charts[0].getAttribute("aria-label")).toMatch(/US consumer prices/);
  // None of the projections' figures or years is a mark on it: its marks are months of the CPI rate alone.
  expect(within(charts[0]).queryAllByRole("img", { name: /Forecast for/ })).toHaveLength(0);
  expect(within(charts[0]).queryByText(/PCE|Q4/)).toBeNull();
  const marks = within(charts[0]).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent);
  expect(marks.every((name) => /^[A-Z][a-z]+ \d{4}: /.test(name ?? ""))).toBe(true);
});

test("without published PCE figures the projections come without outcomes or accuracy, and the page says so", async () => {
  const why = "This site holds no published PCE figures, so the projections cannot be compared with what followed.";
  const accuracy = { ...US.projections!.accuracy!, scored: false, why_not_scored: why, bands: [] };
  const us = await openUs({ pce: null, projections: { ...US.projections!, accuracy } });
  expect(us).toHaveTextContent(`How past Fed PCE inflation projections didNo accuracy figure is given. ${why}`);
  expect(us).toHaveTextContent(/defines the figure as “PCE inflation; projections for both measures of inflation are percent changes from the fourth quarter/);
  expect(us).toHaveTextContent(/compared with published PCE inflation on the same basis, fourth quarter on fourth quarter, in percentage points\./);
  const table = within(us).getByRole("table", { name: "Median projection of PCE inflation, fourth quarter on fourth quarter" });
  expect(within(table).queryByRole("row", { name: /Middle|outcome|published/i })).toBeNull();
  expect(within(us).queryByRole("table", { name: /How past Fed PCE/ })).toBeNull();
});

test("a file from before the projections, or with them taken off, says so and keeps the CPI figures", async () => {
  const { projections: _, ...before } = US;
  openWith([UK, before]);
  let us = await screen.findByRole("region", { name: "United States" });
  expect(us).toHaveTextContent("The Fed’s projections have not been collected yet.");
  expect(us).toHaveTextContent("rose 3.3%");
  document.body.innerHTML = "";
  us = await openUs({ projections: null }, ["FED_PCE_Q4"]);
  expect(within(us).getByRole("status")).toHaveTextContent("Fed officials' projections of PCE inflation is not shown on this site at present.");
  expect(within(us).getByRole("group", { name: /US consumer prices/ })).toBeInTheDocument();
});

test("the Fed's PCE projections are scored against BEA's latest figures and the first this site held, side by side", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: "How past Fed PCE inflation projections did, by lead time" });
  expect(Array.from(within(table).getAllByRole("row")[0].children, (c) => c.textContent)).toEqual([
    "Lead time", "Forecasts", "Target periods", "Years", "Bias against BEA's latest figures",
    "Average size of error against BEA's latest figures", "Bias against the first figures this site held",
    "Average size of error against the first figures this site held",
  ]);
  expect(us).toHaveTextContent(/compared with published PCE inflation on the same basis, fourth quarter on fourth quarter\. Its error is the forecast minus that outcome, in percentage points/);
});

test("EIA's monthly forecasts are scored by months ahead, and those needing October 2025 are counted missing", async () => {
  const us = await openUs();
  const table = within(us).getByRole("table", { name: "How past EIA forecasts of US consumer price inflation did, by lead time" });
  const rows = within(table).getAllByRole("row").map((row) => Array.from(row.children, (c) => c.textContent));
  expect(rows.map((r) => r[0])).toEqual(["Lead time", "0 to 3 months", "4 to 6 months", "7 to 12 months", "13 months or more"]);
  expect(rows[1].slice(1, 4)).toEqual(["3", "2", "1 (2026), few"]);
  // Monthly targets keep the energy pages' limit: few, but the average is still shown.
  expect(rows[1][4]).toMatch(/^[−+]?\d\.\d\d$/);
  expect(us).toHaveTextContent("A band resting on fewer than 12 target months is marked as few.");
  expect(us).toHaveTextContent(/4 to 6 months: 1 target period was left out and counted as missing, as it compares prices with October 2025, and the Bureau of Labor Statistics published no figure for October 2025/);
});

test("the Treasury's inflation forecasts are compared with the ONS's official fourth-quarter figure", async () => {
  const uk = await open();
  expect(uk).toHaveTextContent(
    "Each forecast is compared with the ONS's official figure for UK consumer price inflation in the fourth quarter, as series D7G7 gives it");
  expect(within(uk).getByRole("table", { name: "How past independent forecasts of UK inflation did, by lead time" })).toBeInTheDocument();
  expect(uk).not.toHaveTextContent(/to be settled/);
});

test("without a reading the Treasury's inflation forecasts say why they have no accuracy figure", async () => {
  const why = "Whether the outcome is the quarter's index against a year earlier or the average of the quarter's three monthly rates is to be settled before any comparison.";
  const accuracy = { ...UK.forecasts!.accuracy!, scored: false, why_not_scored: why, bands: [] };
  const uk = await open({ forecasts: { ...UK.forecasts!, accuracy } });
  expect(uk).toHaveTextContent(`How past independent forecasts of UK inflation didNo accuracy figure is given. ${why}`);
});
