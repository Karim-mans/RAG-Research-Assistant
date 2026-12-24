import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Site } from "../Site";
import { LatestBriefing } from "./LatestBriefing";
import type { Briefing } from "./briefing";

// Two published briefings (fixtures/, invented), served by day as the web server serves the public copy
// (scripts/briefing/published.py). Every other address of the API answers as a stopped API does.
const FIXTURES = import.meta.glob("./fixtures/*.json", { eager: true, import: "default" }) as Record<string, Briefing>;
const BRIEFINGS = Object.values(FIXTURES).sort((a, b) => b.date.localeCompare(a.date));
const LIST = BRIEFINGS.map(b => ({ date: b.date, published_at: b.published_at, items: b.items.length,
  topics: [...new Set(b.items.flatMap(item => item.topics))].sort() }));

const status = (state: string, checked_at: string) =>
  ({ format: "section-status/1", sections: { briefing: { state, checked_at, changed_at: null } } });
const NOW = new Date().toISOString();

/** The site with briefings published (listed and served) or with none ever published (an empty list, no day's file).
 * Turning publishing off later leaves the published ones, so `on: false` is the state before the first. */
function serve({ on = true, run = status("updated", NOW) as object | null } = {}) {
  const request = vi.fn(async (url: string) => {
    if (url === "/api/briefings/index.json") return Response.json({ format: "briefings/1", briefings: on ? LIST : [] });
    const day = url.match(/^\/api\/briefings\/(\d{4}-\d\d-\d\d)\.json$/)?.[1];
    const briefing = on && BRIEFINGS.find(b => b.date === day);
    if (briefing) return Response.json(briefing);
    if (url.startsWith("/api/briefings/")) return new Response(null, { status: 404 });
    if (url === "/api/status.json" && run) return Response.json(run);
    return new Response(null, { status: 502 }); // the API is stopped
  });
  vi.stubGlobal("fetch", request);
  return request;
}
afterEach(() => { sessionStorage.clear(); vi.unstubAllGlobals(); });

/** Wait until the page has read the list and drawn what it read: a briefing that never appears is then known absent. */
async function listRead(request: ReturnType<typeof serve>) {
  await waitFor(() => expect(request).toHaveBeenCalledWith("/api/briefings/index.json"));
  await act(() => new Promise(resolve => setTimeout(resolve, 0)));
}

const briefingRegion = (name: RegExp | string = /energy briefing/i) => screen.findByRole("region", { name });

test("while none has been published, Home and the topic pages show no briefing, the list is empty, and a briefing's address reads as a day that never had one", async () => {
  const request = serve({ on: false });
  const home = render(<Site path="/" />);
  await screen.findByRole("heading", { level: 1 });
  await listRead(request);
  expect(screen.queryByRole("region", { name: /briefing/i })).toBeNull();
  home.unmount();
  const gas = render(<Site path="/gas" />);
  await screen.findByRole("heading", { level: 1, name: "Gas" });
  await listRead(request);
  expect(screen.queryByRole("region", { name: /briefing/i })).toBeNull();
  gas.unmount();
  const list = render(<Site path="/briefings" />);
  expect(await screen.findByText("No briefing has been published yet.")).toBeInTheDocument();
  // Nothing yet is not a dead end: the newest changes are a click away.
  expect(screen.getByRole("link", { name: "See the latest changes" })).toHaveAttribute("href", "/latest");
  list.unmount();
  const published = render(<Site path="/briefings/2026-04-08" />);
  await screen.findByRole("heading", { level: 1, name: "No briefing for this day" });
  expect(screen.getByRole("link", { name: "See the latest changes" })).toHaveAttribute("href", "/latest");
  const shown = screen.getByRole("main").outerHTML;
  published.unmount();
  render(<Site path="/briefings/1999-01-01" />);
  await screen.findByRole("heading", { level: 1, name: "No briefing for this day" });
  expect(screen.getByRole("main").outerHTML).toBe(shown); // nothing tells a briefing kept back from a day without one
});

test.each([
  ["an error", () => new Response(null, { status: 500 })],
  ["no answer at all", () => Promise.reject(new TypeError("Failed to fetch"))],
  ["something that is not a list", () => new Response("<html>")],
])("when the briefing list gives %s, Home and the topic pages say nothing of a briefing nobody may have published", async (_, answer) => {
  const request = vi.fn(async (url: string) => url === "/api/briefings/index.json" ? answer() : new Response(null, { status: 404 }));
  vi.stubGlobal("fetch", request);
  for (const path of ["/", "/gas"]) {
    const page = render(<Site path={path} />);
    await screen.findByRole("heading", { level: 1 });
    await listRead(request);
    expect(screen.queryByRole("region", { name: /briefing/i })).toBeNull();
    expect(screen.queryByText(/could not load the briefing/i)).toBeNull();
    page.unmount();
    request.mockClear();
  }
});

test("a briefing that the list names but whose file fails is said to have failed", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url === "/api/briefings/index.json"
    ? Response.json({ format: "briefings/1", briefings: LIST }) : new Response(null, { status: 500 })));
  render(<LatestBriefing />);
  expect(within(await briefingRegion()).getByText("Could not load the briefing. Please try again later.")).toBeInTheDocument();
});

test("Home shows the last briefing's items with their labels, day, sources, quotes and links, and says what wrote it", async () => {
  serve();
  render(<Site path="/" />);
  const briefing = within(await briefingRegion("Energy briefing"));
  expect(briefing.getByText("Briefing of 8 April 2026")).toBeInTheDocument();
  expect(briefing.getByText(/Written by AI from checked sources/)).toHaveTextContent("Not financial advice.");
  const items = briefing.getAllByRole("article");
  expect(items).toHaveLength(3);
  const storage = within(items[0]);
  expect(storage.getByText("Gas · US · 7 April 2026")).toBeInTheDocument();
  expect(items[0]).toHaveTextContent("US natural gas storage ended the winter above its five-year average, EIA reported on 7 April 2026. "
    + "That leaves more gas in reserve going into the injection season.");
  expect(storage.getByText("“Storage ended winter above average.”")).toBeInTheDocument();
  expect(storage.getAllByRole("link", { name: "Storage ended winter above average" })[0])
    .toHaveAttribute("href", "https://www.eia.gov/todayinenergy/detail.php?id=1");
  expect(items[0]).toHaveTextContent("EIA · Today in Energy");
  expect(items[1]).toHaveTextContent("Checked figure · Daily Henry Hub natural gas spot price (RNGWHHD) for 2026-04-02: 3.05 $/MMBTU");
  expect(within(items[2]).getByText("Electricity · Gas · UK · 1 April 2026")).toBeInTheDocument();
  expect(briefing.getByRole("link", { name: "Open this briefing’s own page" })).toHaveAttribute("href", "/briefings/2026-04-08");
  expect(briefing.queryByText(/This is the last briefing/)).toBeNull(); // tonight's
});

test("a topic page shows only the items about it, from the newest briefing that has any", async () => {
  const request = serve();
  const electricity = render(<LatestBriefing topic="electricity" />);
  let items = within(await briefingRegion("From the energy briefing")).getAllByRole("article");
  expect(items.map(item => item.getAttribute("aria-label"))).toEqual([
    "Electricity · Gas · UK: Ofgem's price cap for April to June 2026 is lower than the cap before it."]);
  electricity.unmount();
  const renewables = render(<LatestBriefing topic="renewables" />);
  const region = within(await briefingRegion("From the energy briefing"));
  items = region.getAllByRole("article");
  expect(items).toHaveLength(1);
  expect(region.getByText("Briefing of 1 April 2026")).toBeInTheDocument();
  expect(region.getByText("The last briefing with an item about renewables is from 1 April 2026.")).toBeInTheDocument();
  renewables.unmount();
  request.mockClear();
  render(<LatestBriefing topic="oil" />);
  await listRead(request);
  expect(screen.queryByRole("region")).toBeNull();
});

test.each([
  ["nothing_new", NOW, /^Sources were checked on .* and nothing important was new\. This is the last briefing, from 8 April 2026\.$/],
  ["failed", NOW, /^The last update of the briefing failed\. This is the last briefing, from 8 April 2026\.$/],
  // Held on purpose (publishing off, or no models switched on): neither "failed" nor "nothing important was new".
  ["held", NOW, /^No new briefing was written on \d+ \w+ \d{4}\. This is the last briefing, from 8 April 2026\.$/],
  ["updated", new Date(Date.now() - 3 * 24 * 3600 * 1000).toISOString(),
    /^The briefing is late: its sources have not been checked for more than 36 hours\. This is the last briefing, from 8 April 2026\.$/],
])("on a %s night the last real briefing stays, with its day and the right notice", async (state, checked, said) => {
  serve({ run: status(state, checked) });
  render(<LatestBriefing />);
  const briefing = within(await briefingRegion());
  expect(await briefing.findByText(said)).toBeInTheDocument();
  expect(briefing.getAllByRole("article")).toHaveLength(3);
});

test("a briefing's own page opens from its files alone, with every source shown and a link to share", async () => {
  const request = serve({ run: null });
  render(<Site path="/briefings/2026-04-08" />);
  expect(await screen.findByRole("heading", { level: 1, name: "Energy briefing, 8 April 2026" })).toBeInTheDocument();
  const main = within(screen.getByRole("main"));
  expect(main.getByText(/Published 8 April 2026, 04:10 UTC/)).toBeInTheDocument();
  expect(main.getByText(/Written by AI from checked sources/)).toBeInTheDocument();
  expect(main.getByText("“The price cap for April to June is lower than the previous cap.”")).toBeVisible();
  expect(main.getByRole("link", { name: `${window.location.origin}/briefings/2026-04-08` })).toHaveAttribute("href", "/briefings/2026-04-08");
  expect(within(screen.getByRole("contentinfo")).getByText(/not financial advice/i)).toBeInTheDocument();
  // Nothing but the briefing's own file was needed: every other address answered as a stopped API.
  expect(request.mock.calls.map(([url]) => url)).toContain("/api/briefings/2026-04-08.json");
});

test("the list names every published briefing, newest first, each linking to its own page", async () => {
  serve();
  render(<Site path="/briefings" />);
  const links = await screen.findAllByRole("link", { name: /April 2026$/ });
  expect(links.map(link => [link.textContent, link.getAttribute("href")])).toEqual([
    ["8 April 2026", "/briefings/2026-04-08"], ["1 April 2026", "/briefings/2026-04-01"]]);
  expect(screen.getByText(/3 items · Electricity, Gas/)).toBeInTheDocument();
});

test("a follow-up question about an item opens in the Research Assistant", async () => {
  serve();
  const leave = vi.fn();
  render(<LatestBriefing leave={leave} />);
  const first = (await screen.findAllByRole("article"))[0];
  await userEvent.click(within(first).getByRole("button", { name: "Ask a follow-up question" }));
  const field = within(first).getByLabelText("Your follow-up question");
  expect(field).toHaveAccessibleDescription(/may appear in Shared Research\. Leave out personal details\./);
  expect(field).toHaveValue("About “US natural gas storage ended the winter above its five-year average, EIA reported on 7 April 2026.”: ");
  await userEvent.type(field, "how does that compare with last year?");
  await userEvent.click(within(first).getByRole("button", { name: "Ask in the Research Assistant" }));
  expect(leave).toHaveBeenCalledWith("/ask");
  expect(sessionStorage.getItem("question-from-home")).toMatch(/: how does that compare with last year\?$/);
});
