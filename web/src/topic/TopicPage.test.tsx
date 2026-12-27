import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ForecastIndex, ForecastSeriesFile, ObservationFile, SeriesEdition } from "../forecast/types";
import sample from "../forecasters/fixtures/forecasters.json";
import { NotPublished, openPublication } from "../publication";
import { summary } from "./summary";
import { TopicLayout } from "./TopicLayout";
import { TopicPage } from "./TopicPage";
import { TOPICS } from "./topics";

// The Explorer's fixture files, served by name as the site serves the real ones (made-up values: docs/forecast-files.md).
const FILES = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" });
const fromFixtures = (name: string) => Promise.resolve(FILES[`../forecast/fixtures/${name}`]);

// The notices a publication adds to them (scripts/deploy/permitted.py).
const DAILY = { id: "RNGWHHD", label: "Daily Henry Hub natural gas spot price", explorer_series: "NGHHUUS", shown: true, download: false,
  credit: "Source: U.S. Energy Information Administration (EIA), daily values through 2 April 2026" };
const WEEKLY = { id: "NW2_EPG0_SWO_R48_BCF", label: "Weekly working gas in storage, Lower 48 states", explorer_series: "NGWGPUS", shown: true,
  download: true, credit: "Source: U.S. Energy Information Administration (EIA), weekly values through 3 April 2026" };
const published = (...series: object[]) => (name: string) => name === "series.json" ? Promise.resolve({ series }) : fromFixtures(name);

/** The same files with the daily prices' own file changed. */
const withDaily = (change: object) => (name: string) => name === "RNGWHHD.json"
  ? Promise.resolve({ ...FILES["../forecast/fixtures/RNGWHHD.json"] as object, ...change }) : published(DAILY, WEEKLY)(name);

const HENRY_HUB = "Henry Hub natural gas spot price";
const STORAGE = "Working natural gas in storage, end of month";

test.each([
  ["/oil", "Oil", ["Brent crude oil spot price, dollars per barrel", "WTI crude oil spot price, dollars per barrel"]],
  ["/gas", "Gas", [`${HENRY_HUB}, dollars per million Btu`, `${STORAGE}, billion cubic feet`]],
  ["/electricity", "Electricity", ["Total US electricity generation, billion kilowatthours", "US electricity consumption, billion kilowatthours"]],
  ["/renewables", "Renewables", ["Renewable generation in the power sector, billion kilowatthours"]],
])("%s charts its series from the newest edition, history running into EIA's forecast", async (path, title, series) => {
  render(<TopicPage topic={TOPICS[path]} load={fromFixtures} />);
  expect(screen.getByRole("heading", { level: 1, name: title })).toBeInTheDocument();
  await screen.findAllByRole("group", { name: /edition, / });
  expect(screen.getAllByRole("group", { name: /edition, / }).map((chart) => chart.getAttribute("aria-label")))
    .toEqual(series.map((name) => `April 2026 edition, ${name}`));
  // March is over, but only the prices have a real figure for it.
  const prices = series.filter((name) => name.includes("spot price")).length;
  expect(screen.queryAllByRole("button", { name: /^March 2026: .*, history$/ })).toHaveLength(prices);
  expect(screen.queryAllByRole("button", { name: /^March 2026: .*, estimate$/ })).toHaveLength(series.length - prices);
  expect(screen.getAllByRole("button", { name: /^January 2026: .*, history$/ })).toHaveLength(series.length);
  expect(screen.queryAllByText(/^February 2026 and March 2026 are EIA’s own estimates, made before the real figures were out/))
    .toHaveLength(series.length - prices);
  expect(screen.getAllByRole("button", { name: /^April 2026: .*, forecast$/ })).toHaveLength(series.length);
});

test("the Oil page draws WTI's monthly forecast before its daily prices are collected, and the daily prices once they are", async () => {
  const brent = { id: "RBRTE", label: "Daily Brent crude oil spot price", explorer_series: "BREPUUS", shown: true, download: false,
    credit: "Source: U.S. Energy Information Administration (EIA), daily values through 1 April 2026" };
  const wti = { ...brent, id: "RWTC", label: "Daily WTI crude oil spot price", explorer_series: "WTIPUUS" };
  const files = published(brent, { ...wti, credit: null });
  const before = render(<TopicPage topic={TOPICS["/oil"]} load={(name) =>
    name === "RWTC.json" ? Promise.reject(new Error("404")) : files(name)} />);
  expect(await screen.findAllByRole("group", { name: /^April 2026 edition, / })).toHaveLength(2);
  expect(screen.getAllByRole("img", { name: /^Daily values/ })).toHaveLength(1);
  expect(screen.queryByText(/not shown on this site/)).toBeNull();
  expect(screen.getByRole("region", { name: "WTI crude oil spot price" }))
    .toHaveTextContent("Daily WTI crude oil spot price: not collected yet, so this chart has monthly values only.");
  expect(screen.getAllByText(/not collected yet/)).toHaveLength(1);
  expect(screen.queryByRole("alert")).toBeNull();
  before.unmount();
  render(<TopicPage topic={TOPICS["/oil"]} load={published(brent, wti)} />);
  const own = await screen.findByRole("region", { name: "WTI crude oil spot price" });
  expect(within(own).getByRole("img", { name: /^Daily values/ })).toBeInTheDocument();
  expect(screen.queryByText(/not collected yet/)).toBeNull();
});

test("a chart credits EIA with the edition's date and opens the same view in the Explorer, with the month picked", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={fromFixtures} />);
  const price = await screen.findByRole("region", { name: HENRY_HUB });
  expect(price).toHaveTextContent("Source: EIA, Short-Term Energy Outlook, April 2026 edition, released 7 April 2026");
  expect(within(price).getByRole("link", { name: /April 2026 edition/ }))
    .toHaveAttribute("href", "https://www.eia.gov/outlooks/steo/archives/apr26_base.xlsx");
  const explorer = within(price).getByRole("link", { name: `Open ${HENRY_HUB} in the Forecast Explorer` });
  expect(explorer).toHaveAttribute("href", "/forecasts?series=NGHHUUS&edition=2026-04&from=2025&to=2027");
  await userEvent.click(within(price).getByRole("button", { name: "April 2026: $3.62, forecast" }));
  expect(explorer).toHaveAttribute("href", "/forecasts?series=NGHHUUS&edition=2026-04&from=2025&to=2027&point=2026-04");
});

test("daily prices run beside the monthly forecast, with their dates and EIA's credit, and nothing to download", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={published(DAILY, WEEKLY)} />);
  const price = await screen.findByRole("region", { name: HENRY_HUB });
  expect(within(price).getByRole("img", { name: "Daily values, 3 January 2025 to 2 April 2026" })).toBeInTheDocument();
  expect(within(price).getAllByRole("listitem").map((mark) => mark.textContent))
    .toEqual(["Daily values", "Completed months", "EIA’s monthly forecast", "Forecast published"]);
  expect(price).toHaveTextContent("Newest daily value: $3.05 for 2 April 2026, published by EIA on or before 8 April 2026.");
  expect(price).toHaveTextContent(DAILY.credit);
  expect(price).toHaveTextContent("Published 7 April 2026"); // the marker on the chart
  expect(price.querySelector("[download]")).toBeNull();
  expect(within(price).queryByText(/download/i)).toBeNull();
});

test("weekly storage is labelled as the Lower 48, apart from the outlook's US total", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={published(DAILY, WEEKLY)} />);
  const storage = await screen.findByRole("region", { name: STORAGE });
  expect(within(storage).getByRole("img", { name: "Weekly values, Lower 48 states, 3 January 2025 to 3 April 2026" })).toBeInTheDocument();
  expect(within(storage).getAllByRole("listitem").map((mark) => mark.textContent))
    .toEqual(["Weekly values, Lower 48 states", "Completed months, US total", "EIA’s estimate of past months", "EIA’s monthly forecast, US total", "Forecast published"]);
  expect(storage).toHaveTextContent("Newest weekly value, Lower 48 states: 1,834 Bcf for 3 April 2026");
  expect(storage).toHaveTextContent("EIA’s weekly storage covers the Lower 48 states; the outlook’s end-of-month figure is the US total");
});

test.each([
  ["/gas", STORAGE, "Latest weekly figure, Lower 48 states: 1,834 Bcf on 3 April 2026. EIA’s April 2026 outlook has 3,893 Bcf at the end of 2027, against 3,685 Bcf at the end of 2026 (US total)."],
  ["/oil", "WTI crude oil spot price", "EIA’s April 2026 outlook averages $68.76 per barrel for 2027, against $65.15 for 2026."],
  ["/electricity", "US electricity consumption", "EIA’s April 2026 outlook adds up to 4,525 billion kWh for 2027, against 4,233.2 billion kWh for 2026."],
])("%s says above the chart of %s where it stands and what the outlook has for next year", async (path, name, line) => {
  render(<TopicPage topic={TOPICS[path]} load={published(DAILY, WEEKLY)} />);
  expect(within(await screen.findByRole("region", { name })).getByText(line)).toBeInTheDocument();
});

test("the line gives a daily price its unit and its day", () => {
  expect(summary(FILES["../forecast/fixtures/NGHHUUS.json"] as ForecastSeriesFile, { edition: "2026-04" } as SeriesEdition,
    FILES["../forecast/fixtures/RNGWHHD.json"] as ObservationFile))
    .toBe("Latest daily price: $3.05 per million Btu on 2 April 2026. EIA’s April 2026 outlook averages $3.93 for 2027, against $3.68 for 2026.");
});

test("the first chart leaves out that line, since the page's headline gives its figures", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={published(DAILY, WEEKLY)} />);
  expect(await screen.findByRole("region", { name: HENRY_HUB })).not.toHaveTextContent(/Latest daily price|outlook averages/);
  expect(screen.getByRole("banner")).toHaveTextContent("Latest daily price, 2 April$3.052026 average$3.682027 average, forecast$3.93");
});

test("a year the outlook does not cover is left out of the line, never guessed", async () => {
  const short = async (name: string) => {
    const file = await fromFixtures(name);
    return name === "WTIPUUS.json" ? { ...file as object, yearly: [] } : file;
  };
  render(<TopicPage topic={TOPICS["/oil"]} load={short} />);
  const wti = await screen.findByRole("region", { name: "WTI crude oil spot price" });
  expect(wti).not.toHaveTextContent(/outlook (averages|adds|has)/);
  expect(wti).not.toHaveTextContent(/NaN|null|undefined/);
});

test("the page says once when its figures last changed, and that they are late when no check has run", async () => {
  vi.stubGlobal("fetch", async (url: string) => url !== "/api/status.json" ? new Response(null, { status: 404 }) : Response.json({
    format: "section-status/1", sections: { explorer: { state: "nothing_new", checked_at: "2026-04-08T05:00:00Z", changed_at: null } } }));
  openPublication();
  render(<TopicPage topic={TOPICS["/gas"]} load={fromFixtures} />);
  const late = await screen.findByText(/have not been checked for more than 36 hours/);
  expect(late).toHaveTextContent("Last checked 8 April 2026, 05:00 UTC");
  expect(late.compareDocumentPosition(screen.getByRole("region", { name: HENRY_HUB })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  vi.unstubAllGlobals();
  openPublication();
});

test("a chart can show monthly values only", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={published(DAILY, WEEKLY)} />);
  const price = await screen.findByRole("region", { name: HENRY_HUB });
  await userEvent.click(within(price).getByRole("checkbox", { name: "Monthly values only" }));
  expect(within(price).queryByRole("img", { name: /^Daily values/ })).toBeNull();
  expect(price).not.toHaveTextContent(/daily value/i);
  expect(within(price).getByRole("button", { name: "April 2026: $3.62, forecast" })).toBeInTheDocument();
  // The other chart keeps its weekly line.
  expect(screen.getByRole("img", { name: /^Weekly values/ })).toBeInTheDocument();
});

const NOT_COLLECTED = `${DAILY.label}: not collected yet, so this chart has monthly values only.`;
const UNAVAILABLE = `${DAILY.label}: not available at the moment, so this chart has monthly values only.`;

test.each([
  ["were taken off the site", published({ ...DAILY, shown: false, credit: null }, WEEKLY), `${DAILY.label} is not shown on this site at present.`],
  ["have no credit to show beside them", published({ ...DAILY, credit: null }, WEEKLY), NOT_COLLECTED],
  ["have a file without values", withDaily({ values: undefined }), UNAVAILABLE],
  ["have a file with no value in it", withDaily({ values: [] }), UNAVAILABLE],
  ["have a file with values in another form", withDaily({ values: [3.05] }), UNAVAILABLE],
  ["have a file that does not name its series", withDaily({ series: undefined }), UNAVAILABLE],
  ["have a file with its series in another form", withDaily({ series: "RNGWHHD" }), UNAVAILABLE],
  ["have no file", (name: string) => name === "RNGWHHD.json" ? Promise.reject(new Error("404")) : published(DAILY, WEEKLY)(name), UNAVAILABLE],
])("the page works without daily prices that %s", async (_why, load, said) => {
  render(<TopicPage topic={TOPICS["/gas"]} load={load} />);
  const price = await screen.findByRole("region", { name: HENRY_HUB });
  expect(within(price).getByRole("button", { name: "April 2026: $3.62, forecast" })).toBeInTheDocument();
  expect(within(price).queryByRole("img")).toBeNull();
  expect(within(price).queryByRole("checkbox")).toBeNull();
  expect(price).not.toHaveTextContent("Newest daily value");
  expect(within(price).queryAllByRole("status").map((each) => each.textContent)).toEqual([said]);
  expect(screen.getByRole("img", { name: /^Weekly values/ })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("only Electricity carries the note that its figures are not the live grid", async () => {
  const note = "These are monthly national figures, not the live state of the grid.";
  const { unmount } = render(<TopicPage topic={TOPICS["/electricity"]} load={fromFixtures} />);
  expect(await screen.findByText(note)).toBeVisible();
  unmount();
  render(<TopicPage topic={TOPICS["/gas"]} load={fromFixtures} />);
  await screen.findByRole("region", { name: HENRY_HUB });
  expect(screen.queryByText(note)).toBeNull();
});

test("each series has the Explorer's accuracy figures and its warning where months are few, scored on either outcome", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={fromFixtures} />);
  const price = await screen.findByRole("region", { name: `Forecast accuracy: ${HENRY_HUB}` });
  const storage = screen.getByRole("region", { name: `Forecast accuracy: ${STORAGE}` });
  expect(price).toHaveTextContent("6 forecasts from 3 editions");
  expect(price).toHaveTextContent("Limited coverage means fewer than 12 distinct months.");
  expect(within(storage).getAllByText("Limited coverage")).toHaveLength(4);
  // Each panel has its own choice.
  await userEvent.selectOptions(within(price).getByLabelText("Score accuracy against"), "first");
  expect(within(storage).getByLabelText("Score accuracy against")).toHaveValue("latest");
});

test("a series the site does not have is reported, and the rest of the page still works", async () => {
  const index = FILES["../forecast/fixtures/index.json"] as ForecastIndex;
  const withoutPrices = (name: string) => name === "index.json"
    ? Promise.resolve({ ...index, series: index.series.filter((s) => s.id !== "NGHHUUS") }) : fromFixtures(name);
  render(<TopicPage topic={TOPICS["/gas"]} load={withoutPrices} />);
  expect(await screen.findByRole("region", { name: STORAGE })).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Some of this page’s figures are not available at the moment.");
  expect(screen.queryByRole("alert")).toBeNull();
});

test.each([["/gas", 1], ["/renewables", 0]])("%s says which series was taken off the site and keeps the others", async (path, charts) => {
  const off = path === "/gas" ? ["NGHHUUS", HENRY_HUB] : ["RTEPGEN_US", "Renewable generation in the power sector"];
  const load = (name: string) => name === "series.json"
    ? Promise.resolve({ series: [{ id: off[0], label: off[1], shown: false }] }) : fromFixtures(name);
  render(<TopicPage topic={TOPICS[path]} load={load} />);
  expect(await screen.findByRole("status")).toHaveTextContent(`${off[1]} is not shown on this site at present.`);
  expect(screen.queryAllByRole("group", { name: /edition, / })).toHaveLength(charts);
  expect(screen.queryByRole("alert")).toBeNull();
});

test("without any forecast files the page says so", async () => {
  render(<TopicPage topic={TOPICS["/gas"]} load={() => Promise.reject(new Error("404"))} />);
  expect(screen.getByText("Loading the forecast data…")).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent("The forecast data is not available yet. Please try again later.");
  expect(screen.queryByText(/^Loading/)).toBeNull();
});

test("the layout keeps one order, with places for the briefing, news and headlines", () => {
  const part = (name: string) => <p>{name}</p>;
  render(<TopicLayout topic={TOPICS["/gas"]} headlines={part("headlines")} accuracy={part("accuracy")}
    news={part("news")} briefing={part("briefing")} charts={part("charts")} />);
  expect(screen.getAllByText(/^(charts|briefing|news|accuracy|headlines)$/).map((p) => p.textContent))
    .toEqual(["charts", "briefing", "news", "accuracy", "headlines"]);
});

test("the Oil page opens Brent's replay and the Gas page Henry Hub's, and no other series has one", async () => {
  for (const [path, replay] of [["/oil", "/replay?series=BREPUUS"], ["/gas", "/replay?series=NGHHUUS"], ["/electricity", null]] as const) {
    const { unmount } = render(<TopicPage topic={TOPICS[path]} load={fromFixtures} />);
    await screen.findAllByRole("group", { name: /^April 2026 edition, / });
    expect(screen.queryAllByRole("link", { name: /^Replay / }).map((link) => link.getAttribute("href"))).toEqual(replay ? [replay] : []);
    unmount();
  }
});

// The invented sample of forecasters.json (tests/forecaster_sample.py): EIA, the World Bank, the ECB survey and Australia
// count for Brent, EIA and the World Bank for US natural gas.
const withForecasters = (file: unknown) => (name: string) =>
  name === "forecasters.json" ? (file instanceof Error ? Promise.reject(file) : Promise.resolve(structuredClone(file))) : fromFixtures(name);
const compareLinks = () => screen.queryAllByRole("link", { name: /^Compare forecasters/ })
  .map((link) => [link.textContent, link.getAttribute("href")]);

test("the Oil page links to the forecasters compared on Brent and the Gas page on Henry Hub, beside the price's chart", async () => {
  for (const [path, chart, link] of [
    ["/oil", "Brent crude oil spot price", ["Compare forecasters of Brent crude oil", "/forecasts/compare?price=brent"]],
    ["/gas", HENRY_HUB, ["Compare forecasters of US natural gas (Henry Hub)", "/forecasts/compare?price=us_gas"]],
  ] as const) {
    const { unmount } = render(<TopicPage topic={TOPICS[path]} load={withForecasters(sample)} />);
    const region = await screen.findByRole("region", { name: chart });
    expect(await within(region).findByRole("link", { name: link[0] })).toHaveAttribute("href", link[1]);
    expect(compareLinks()).toEqual([link]);
    unmount();
  }
});

test("there is no link to the forecasters compared until two that count have figures for the page's price", async () => {
  // Brent kept to EIA and the IMF, which is not counted; US natural gas left as it is.
  const brentAlone = structuredClone(sample);
  brentAlone.prices[0].forecasters = brentAlone.prices[0].forecasters.filter((f) => ["BREPUUS", "IMF_WEO_OIL"].includes(f.series_id));
  for (const [path, file] of [["/oil", brentAlone], ["/oil", new NotPublished("forecasters.json")], ["/gas", new Error("503")],
    ["/gas", { format: "forecaster-figures/0" }], ["/gas", { format: "forecaster-figures/1", prices: [{ id: "us_gas" }] }],
    ["/electricity", sample]] as const) {
    const { unmount } = render(<TopicPage topic={TOPICS[path]} load={withForecasters(file)} />);
    await screen.findAllByRole("group", { name: /^April 2026 edition, / });
    await screen.findAllByRole("link", { name: /^Open .* in the Forecast Explorer$/ });
    expect(compareLinks()).toEqual([]);
    // A damaged file takes away the link only, never the chart beside it.
    expect(screen.queryByRole("alert"), `${path} ${JSON.stringify(file)}`).toBeNull();
    unmount();
  }
});
