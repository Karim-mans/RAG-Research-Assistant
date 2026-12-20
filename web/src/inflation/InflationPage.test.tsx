import { render, screen, within } from "@testing-library/react";
import file from "../forecast/fixtures/inflation.json";
import { InflationPage } from "./InflationPage";
import type { InflationFile } from "./types";

// Made-up values, written by the site's own builder (tests/forecast_fixtures.py).
const INFLATION = file as InflationFile;
const [UK] = INFLATION.parts;
const NOTICES = [
  { id: "D7G7", label: "UK consumer price inflation", shown: true, credit: "Source: ONS, values through March 2026." },
  { id: "HMT_CPI_Q4", label: "Independent forecasts of UK inflation", shown: true, credit: "Source: HM Treasury, March 2026 edition." },
];

function open(part: Partial<typeof UK> = {}, off: string[] = []) {
  const files: Record<string, unknown> = {
    "inflation.json": { ...INFLATION, parts: [{ ...UK, ...part }] },
    "series.json": { series: NOTICES.map((n) => off.includes(n.id) ? { ...n, shown: false, credit: null } : n) },
  };
  render(<InflationPage load={(name) => name in files ? Promise.resolve(files[name]) : Promise.reject(new Error("404"))} />);
  return screen.findByRole("region", { name: "United Kingdom" });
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
  ["D7G7", { figures: null }, "UK consumer price inflation is not shown on this site at present."],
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
