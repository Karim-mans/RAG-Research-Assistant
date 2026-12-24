// One bad value in one data file costs a page the part it is in, and nothing else: the menu, the question box and the
// other parts stay, and the broken part says so.
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { attempt, Part } from "./Part";
import { openPublication } from "./publication";
import { Site } from "./Site";

const FIXTURES = import.meta.glob("./forecast/fixtures/*.json", { eager: true, import: "default" }) as Record<string, object>;
const BUILT = "2026-04-08T03:30:00Z";
const SAID = /cannot be shown at the moment/;

const card = (id: string, headline: string) => ({
  id, headline, series_id: "NGHHUUS", year: "2027", from_edition: "2026-03", to_edition: "2026-04", unit: "dollars per million Btu",
  yearly_rule: "mean", from_value: 4, to_value: 4.2, total: 0.2, percent: 5, parts: { revision: 0.2, realisation: 0, correction: 0 },
  released_on: "2026-04-07", new_today: false, explanation_ref: null, investigation: null, explorer: "/forecasts?series=NGHHUUS",
  chart: ["2026-03", "2026-04"].map((edition, i) => ({ edition, history_through: "2026-02",
    points: ["2027-01", "2027-02"].map(period => ({ period, cell: "B1", value: 4 + i * 0.2 })) })),
});
const publisher = (id: string) => ({ id, publisher: id.toUpperCase(), credit: "Credit.",
  documents: [{ title: `A release from ${id}`, published_on: "2026-04-07", url: `https://example.org/${id}`, summary: null }] });
const outlet = (id: string) => ({ id, outlet: id, time: "published", refreshed_at: "2026-04-08T03:31:00Z", credit: "Credit.",
  headlines: [{ title: `A headline from ${id}`, url: `https://example.org/${id}`, at: "2026-04-07T12:00:00Z" }] });
const source = (id: string) => ({ id, publisher: id.toUpperCase(), licence: "Public domain", credit: "Credit.", terms_url: null,
  latest_release: "2026-04-07", collected_through: "2026-04-07", shown: ["headlines"] });

/** Every file the pages read here, by name, each made afresh so that a test can damage its own. */
const files = (): Record<string, any> => structuredClone({
  ...Object.fromEntries(Object.entries(FIXTURES).map(([path, file]) => [path.split("/").at(-1), file])),
  "cards.json": { format: "steo-cards/1", built_at: BUILT, cards: [card("a", "The biggest"), card("b", "The second"), card("c", "The third")] },
  "documents.json": { format: "new-documents/1", collected_on: "2026-04-08", publishers: [publisher("eia"), publisher("ons")] },
  "status.json": { format: "section-status/1", sections: { forecast_changes: { state: "updated", checked_at: BUILT, changed_at: BUILT } } },
  "headlines.json": { format: "headlines/1", outlets: [outlet("one"), outlet("two")] },
  sources: { sources: [source("eia"), source("ons")], last_run: null },
});

/** Opens a page of the site on the files as `damage` leaves them. */
function open(address: string, damage: (file: ReturnType<typeof files>) => void) {
  const served = files();
  damage(served);
  vi.stubGlobal("fetch", async (url: string) => {
    const name = url.split("/").at(-1)!;
    if (name === "current.json") return Response.json({ version: "one" });
    return name in served ? Response.json(served[name]) : new Response(null, { status: 404 });
  });
  openPublication();
  history.replaceState(null, "", address);
  return render(<Site path={location.pathname} />);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-04-08T09:00:00Z") });
  vi.spyOn(console, "error").mockImplementation(() => {}); // React reports what a part could not draw.
});
afterEach(() => { history.replaceState(null, "", "/"); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const gas = (file: any) => file["NGHHUUS.json"];

test.each<[string, string, (file: any) => void, string, string | RegExp]>([
  ["a card without its parts", "/", file => { delete file["cards.json"].cards[0].parts; }, "The biggest change", "The second"],
  ["an empty value in a card's chart", "/", file => { file["cards.json"].cards[1].chart[1].points[0].value = null; }, "This chart", "The biggest"],
  ["a number for the time of the last check", "/", file => { file["status.json"].sections.forecast_changes.checked_at = 7; }, "The date of the last update", "The biggest"],
  ["a card without its parts", "/latest", file => { delete file["cards.json"].cards[0].parts; }, "This change", "The second"],
  ["a publisher without documents", "/latest", file => { delete file["documents.json"].publishers[0].documents; }, "This publisher’s documents", /A release from ons/],
  ["an outlet without headlines", "/gas", file => { delete file["headlines.json"].outlets[0].headlines; }, "The headlines from other outlets", "Henry Hub natural gas spot price"],
  ["a series without its accuracy", "/gas", file => { delete gas(file).accuracy; }, "The accuracy of past forecasts", "Henry Hub natural gas spot price"],
  ["an empty forecast value", "/forecasts", file => { gas(file).editions.at(-1).values.at(-1).value = null; }, "This chart", "April 2026 report"],
  ["an empty rate", "/interest-rates", file => { file["rates.json"].parts[0].rate.values[0].value = null; }, "Bank Rate", "What independent forecasters expected"],
  ["a country without its list of figures", "/inflation", file => { delete file["inflation.json"].parts[0].figures.values; }, "The official UK figures", "United States"],
  ["a card without the size of one part", "/", file => { delete file["cards.json"].cards[0].parts.revision; }, "The biggest change", "The second"],
  ["a card without a headline", "/latest", file => { file["cards.json"].cards[1].headline = null; }, "This change", "The biggest"],
  ["an edition without its month", "/forecasts", file => { file["index.json"].editions[0].edition = null; }, "The choice of edition", "April 2026 report"],
  ["an accuracy figure without its count", "/gas", file => { delete gas(file).accuracy.latest[0].count; }, "The accuracy of past forecasts", "Working natural gas in storage, end of month"],
  ["an empty average, which would read as 0.0%", "/inflation", file => { file["inflation.json"].parts[0].forecasts.targets[0].average.value = null; }, "The table of forecasts", "United States"],
  ["an unreadable meeting day", "/interest-rates", file => { file["rates.json"].parts[1].projections.meetings[0].meeting = "soon"; }, "The Fed’s projections", "United Kingdom"],
  ["sources without a list", "/sources", file => { delete file.sources.sources; }, "The list of sources", /No nightly update recorded/],
])("%s on %s breaks only that part", async (_, address, damage, broken, stays) => {
  open(address, damage);
  expect((await screen.findAllByText(`${broken} cannot be shown at the moment. Please try again later.`)).length).toBeGreaterThan(0);
  expect((await screen.findAllByText(stays)).length).toBeGreaterThan(0);
  expect(screen.getByRole("main")).not.toHaveTextContent(/NaN|Invalid Date|undefined|null/);
  expect(screen.getByRole("link", { name: "Research Assistant" })).toBeInTheDocument();
  expect(screen.getByRole("contentinfo")).toHaveTextContent("Not financial advice.");
  if (address === "/") expect(screen.getByRole("textbox", { name: "Your question" })).toBeInTheDocument();
});

test("the same pages say nothing of the sort when their files are whole", async () => {
  for (const address of ["/", "/latest", "/gas", "/forecasts", "/interest-rates", "/inflation", "/sources"]) {
    const page = open(address, () => {});
    await screen.findAllByText(/The biggest|Henry Hub|United Kingdom|EIA/);
    expect(page.container).not.toHaveTextContent(SAID);
    page.unmount();
  }
});

test("a damaged series leaves a topic page its other series", async () => {
  open("/gas", file => { delete gas(file).editions; });
  expect(await screen.findByRole("heading", { name: "Working natural gas in storage, end of month" })).toBeInTheDocument();
  expect(screen.getByText("Some of this page’s figures are not available at the moment.")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Henry Hub natural gas spot price" })).toBeNull();
});

test.each([["/forecasts", "Forecast Explorer"], ["/replay?series=NGHHUUS", "Forecast replay"]])(
  "a damaged series on %s leaves the choice of another", async (address, title) => {
    open(address, file => { delete gas(file).editions; });
    expect(await screen.findByText(/^Henry Hub natural gas spot price is not available yet/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Series" }), "BREPUUS");
    expect((await screen.findAllByRole("group", { name: /Brent crude oil spot price/ })).length).toBeGreaterThan(0);
    expect(screen.queryByText(/not available yet/)).toBeNull();
  });

test("a part that was broken for one choice is drawn for another", async () => {
  open("/forecasts", file => { gas(file).editions.at(-1).values.at(-1).value = null; });
  expect(await screen.findByText(/^This chart cannot be shown/)).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Series" }), "BREPUUS");
  expect(await screen.findByRole("group", { name: /edition, Brent crude oil spot price/ })).toBeInTheDocument();
  expect(screen.queryByText(SAID)).toBeNull();
});

test("a page that cannot be drawn at all says so between the menu and the footer", async () => {
  open("/forecasts", file => { file["index.json"].series = null; });
  expect(await screen.findByText("This page cannot be shown at the moment. Please try again later.")).toBeInTheDocument();
  expect(within(screen.getByRole("main")).getByRole("link", { name: "Ask the Research Assistant" })).toHaveAttribute("href", "/ask");
  expect(screen.getByRole("link", { name: "Research Assistant" })).toBeInTheDocument();
  expect(screen.getByRole("contentinfo")).toBeInTheDocument();
});

test("a part is tried again when the page is drawn again, and stays broken while its data is", () => {
  const Value = ({ of }: { of: string | null }) => <p>{of!.toUpperCase()}</p>;
  const page = (value: string | null) => <><Part name="The value"><Value of={value} /></Part><p>beside it</p></>;
  const { rerender } = render(page(null));
  expect(screen.getByRole("alert")).toHaveTextContent("The value cannot be shown at the moment.");
  rerender(page(null));
  expect(screen.getByRole("alert")).toBeInTheDocument();
  expect(screen.getByText("beside it")).toBeInTheDocument();
  rerender(page("shown"));
  expect(screen.getByText("SHOWN")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("attempt gives what the work gives, or null when a damaged file stops it", () => {
  expect(attempt(() => 7)).toBe(7);
  expect(attempt(() => (null as unknown as string).length)).toBeNull();
});
