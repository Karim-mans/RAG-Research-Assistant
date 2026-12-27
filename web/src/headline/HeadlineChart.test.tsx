import { render, screen, waitFor, within } from "@testing-library/react";
import { HomePage } from "../home/HomePage";
import { openPublication } from "../publication";
import { TopicPage } from "../topic/TopicPage";
import { TOPICS } from "../topic/topics";

// The Explorer's fixture files, served by name as the site serves the real ones (made-up values: docs/forecast-files.md).
const FILES = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" });
const DAILY = { id: "RNGWHHD", label: "Daily Henry Hub natural gas spot price", explorer_series: "NGHHUUS", shown: true, download: false,
  credit: "Source: U.S. Energy Information Administration (EIA), daily values through 2 April 2026" };

/** The fixtures by name, some of them changed. */
const files = (changed: Record<string, unknown> = {}) => (name: string) => Promise.resolve(structuredClone(
  name in changed ? changed[name] : FILES[`../forecast/fixtures/${name}`]));
const fixture = (name: string) => structuredClone(FILES[`../forecast/fixtures/${name}`]) as any;
const band = () => screen.getByRole("banner");
const chart = () => within(band()).queryByRole("img");
const figures = () => within(band()).queryAllByRole("definition").map((d) => `${d.previousSibling?.textContent}: ${d.textContent}`);

function openHome(changed: Record<string, unknown> = {}, missing: string[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/current.json")) return Response.json({ version: "one" });
    const name = url.split("/").pop()!;
    const file = url.startsWith("/api/forecasts/one/") && !missing.includes(name) && (changed[name] ?? FILES[`../forecast/fixtures/${name}`]);
    return file ? Response.json(file) : new Response(null, { status: 404 });
  }));
  openPublication();
  return render(<HomePage />);
}
afterEach(() => vi.unstubAllGlobals());

test("a topic page's headline draws the newest forecast over every earlier one, and says in words what it shows", async () => {
  render(<TopicPage topic={TOPICS["/oil"]} load={files()} />);
  await waitFor(() => expect(chart()).toBeInTheDocument());
  expect(chart()).toHaveAccessibleName("Brent crude oil spot price, dollars per barrel: $69.36 in March 2026, and $78.93 forecast for "
    + "December 2027. The forecasts since January 2026 are drawn behind.");
  expect(chart()!.querySelectorAll(".headline-earlier")).toHaveLength(3);
  expect(chart()).toHaveTextContent("$79Dec 2027");
  expect(within(band()).getAllByRole("listitem").map((mark) => mark.textContent))
    .toEqual(["Dollars per barrel", "What happened", "Earlier forecasts", "Newest forecast"]);
});

test.each([
  ["/gas", ["Latest daily price, 2 April: $3.05", "2026 average: $3.68", "2027 average, forecast: $3.93"], DAILY.credit],
  ["/electricity", ["2026 total: 4,417.2 billion kWh", "2027 total, forecast: 4,721.8 billion kWh"],
    "Source: EIA, Short-Term Energy Outlook, April 2026 edition"],
])("%s gives the latest value and the yearly figures in its headline, with their credit", async (path, told, credit) => {
  render(<TopicPage topic={TOPICS[path]} load={files({ "series.json": { series: [DAILY] } })} />);
  await waitFor(() => expect(figures()).toEqual(told));
  expect(band()).toHaveTextContent(credit);
  expect(band()).toHaveTextContent("Yearly figures are worked out from the outlook’s months.");
});

test("a daily price without a credit, and a year the outlook does not cover, are left out", async () => {
  const gas = fixture("NGHHUUS.json");
  gas.yearly = gas.yearly.filter((y: { year: string }) => y.year !== "2027");
  render(<TopicPage topic={TOPICS["/gas"]} load={files({ "NGHHUUS.json": gas, "series.json": { series: [{ ...DAILY, credit: null }] } })} />);
  await waitFor(() => expect(figures()).toEqual(["2026 average: $3.68"]));
});

test("with a page's first series taken off the site, the headline shows the next one", async () => {
  render(<TopicPage topic={TOPICS["/oil"]} load={files({ "series.json": { series: [{ id: "BREPUUS", label: "Brent crude oil spot price", explorer_series: null, shown: false, download: false, credit: null }] } })} />);
  await waitFor(() => expect(chart()).toHaveAccessibleName(/^WTI crude oil spot price/));
  expect(band()).not.toHaveTextContent("Brent crude");
});

test("a bad value in an earlier edition costs the page its headline chart and nothing else", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const brent = fixture("BREPUUS.json");
  brent.editions[0].values.at(-1).value = null;
  render(<TopicPage topic={TOPICS["/oil"]} load={files({ "BREPUUS.json": brent })} />);
  expect(await within(band()).findByRole("alert")).toHaveTextContent("The chart of past and present forecasts cannot be shown at the moment.");
  expect(screen.getByRole("heading", { level: 1, name: "Oil" })).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "April 2026 edition, Brent crude oil spot price, dollars per barrel" })).toBeInTheDocument();
  expect(band()).not.toHaveTextContent(/NaN|null|undefined/);
});

test("the first edition ever, with none before it and no recorded month, is drawn alone", async () => {
  const brent = fixture("BREPUUS.json");
  brent.editions = [{ ...brent.editions.at(-1), history_through: null }];
  render(<TopicPage topic={TOPICS["/oil"]} load={files({ "BREPUUS.json": brent })} />);
  await waitFor(() => expect(chart()).toHaveAccessibleName(/dollars per barrel: \$78\.93 forecast for December 2027\.$/));
  expect(within(band()).getAllByRole("listitem").map((mark) => mark.textContent)).toEqual(["Dollars per barrel", "Newest forecast"]);
});

test("Home's headline draws Brent and names the outlooks it covers", async () => {
  openHome();
  await waitFor(() => expect(chart()).toHaveAccessibleName(/^Brent crude oil spot price/));
  expect(band()).toHaveTextContent("Brent crude oil spot price, as the EIA forecast it in its outlooks from January 2026 to April 2026.");
  expect(figures()).toEqual([]);
});

test.each([
  ["with Brent taken off the site", { "series.json": { series: [{ id: "BREPUUS", shown: false }] } }, []],
  ["without Brent's file", {}, ["BREPUUS.json"]],
  ["from an older version without forecast files", {}, ["index.json"]],
])("%s, Home's title stands alone", async (_when, changed, missing) => {
  openHome(changed, missing);
  expect(band().querySelector(".headline")).toBeInTheDocument(); // its place, held while the files are read
  await waitFor(() => expect(band().querySelector(".headline")).toBeNull());
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("How energy forecasts change, and why");
  expect(within(band()).queryByRole("alert")).toBeNull();
});
