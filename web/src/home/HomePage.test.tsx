import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { openPublication } from "../publication";
import APRIL_8 from "../briefing/fixtures/2026-04-08.json";
import { HomePage } from "./HomePage";

// Two editions' 2027 for Henry Hub, as cards.json gives them: every month 4.00, then 4.20 but January 5.00.
const months = Array.from({ length: 12 }, (_, i) => `2027-${String(i + 1).padStart(2, "0")}`);
const card = {
  id: "a", series_id: "NGHHUUS", year: "2027", from_edition: "2026-03", to_edition: "2026-04", unit: "dollars per million Btu",
  yearly_rule: "mean", from_value: 4, to_value: 4.27, total: 0.27, parts: { revision: 0.27, realisation: 0, correction: 0 }, released_on: "2026-04-07", new_today: false,
  headline: "Henry Hub natural gas spot price 2027 average up 6.7%", explanation_ref: "saved",
  explorer: "/forecasts?series=NGHHUUS&edition=2026-04&overlays=2026-03&from=2027&to=2027",
  investigation: { series_id: "NGHHUUS", target_period: "2027-01", kind: "revision", from_edition: "2026-03", to_edition: "2026-04" },
  chart: ["2026-03", "2026-04"].map((edition, i) => ({ edition, history_through: "2026-02",
    points: months.map((period) => ({ period, cell: "B1", value: i ? (period === "2027-01" ? 5 : 4.2) : 4 })) })),
};
const smaller = (n: number) => ({ ...card, id: `s${n}`, headline: `Smaller change ${n}`, explanation_ref: null });
const answer = { id: "saved", claims: [{ statement: "Demand rose.", citations: [
  { title: "April report", ref: "P1", url: "https://www.eia.gov/report" }] }] };

// The site's API as Home reads it. `cards` is the Latest changes feed, already in its own order, biggest first.
// No briefing is published unless `briefings` answers for its files.
function openHome(cards: object[] | number, more: object = {}, briefings?: (file: string) => Promise<Response>) {
  const request = vi.fn(async (url: string, _options?: RequestInit) => {
    if (briefings && url.startsWith("/api/briefings/")) return briefings(url.slice("/api/briefings/".length));
    if (url.endsWith("/current.json")) return Response.json({ version: "one" });
    if (url.endsWith("/cards.json")) return typeof cards === "number" ? new Response(null, { status: cards }) :
      Response.json({ format: "steo-cards/1", built_at: "2026-04-08T03:00:00Z", cards, ...more });
    if (url === "/api/investigations") return Response.json({ available: true });
    if (url === "/api/answers/saved") return Response.json(answer);
    return new Response(null, { status: 404 });
  });
  vi.stubGlobal("fetch", request);
  render(<HomePage />);
  return request;
}
afterEach(() => { sessionStorage.clear(); vi.unstubAllGlobals(); });

test.each([[[card], true], [[], false]])("a series taken off the site is named, and nothing claims to be the biggest of all", async (cards, featured) => {
  openHome(cards, { withheld: ["Brent crude oil spot price"] });
  expect(await screen.findByText(/not shown on this site at present: Brent crude oil spot price/)).toBeVisible();
  expect(screen.queryByText(/No annual changes/)).toBeNull();
  expect(Boolean(screen.queryByText(/^Biggest change shown here in the/))).toBe(featured);
});

test("the biggest change of the newest outlook is featured with its saved explanation, and no model is called", async () => {
  const request = openHome([card, smaller(1)]);
  const featured = within(await screen.findByRole("region", { name: card.headline }));
  expect(featured.getByRole("group", { name: /^April 2026 edition, Henry Hub/ })).toBeVisible();
  expect(featured.getByRole("img", { name: "Forecast of the March 2026 edition" })).toBeInTheDocument();
  expect(await featured.findByText("Demand rose.")).toBeVisible();
  expect(featured.getByRole("link", { name: /Explore this change/ })).toHaveAttribute("href", card.explorer + "&point=2027-01");
  expect(request.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
});

test("the featured oil price names the other's move, as do the cards below it", async () => {
  const pair = { series_id: "WTIPUUS", percent: 0.9, headline: "WTI 2027 average up 0.9%" };
  openHome([{ ...card, pair }, { ...smaller(1), pair: { ...pair, headline: "WTI 2026 average down 0.4%" } }]);
  expect(await screen.findByRole("region", { name: card.headline })).toHaveTextContent("In the same outlook: WTI 2027 average up 0.9%.");
  expect(screen.getByRole("article", { name: "Smaller change 1" })).toHaveTextContent("In the same outlook: WTI 2026 average down 0.4%.");
});

test("the featured change is told in steps: the older outlook, the newer one, the month that moved most", async () => {
  openHome([card]);
  const featured = within(await screen.findByRole("region", { name: card.headline }));
  const step = (name: RegExp) => featured.getByRole("button", { name });
  expect(step(/April 2026 outlook \$4\.27/)).toHaveAttribute("aria-pressed", "true");

  await userEvent.click(step(/March 2026 outlook \$4\.00/));
  expect(featured.getByRole("group", { name: /^March 2026 edition/ })).toBeVisible();
  expect(featured.queryByRole("img", { name: /^Forecast of the/ })).toBeNull();

  await userEvent.click(step(/January 2027 moved most From \$4\.00 to \$5\.00/));
  expect(featured.getByRole("group", { name: /^April 2026 edition/ })).toBeVisible();
  expect(featured.getByText(/^Jan 2027: \$5\.00/)).toBeVisible();
  expect(featured.getByRole("link", { name: /Explore this change/ })).toHaveAttribute("href", card.explorer + "&point=2027-01");
});

test("for storage, the month that moved most is found from both lines, though the card is about December", async () => {
  openHome([{ ...card, yearly_rule: "december", unit: "billion cubic feet",
    investigation: { ...card.investigation, target_period: "2027-12" } }]);
  const featured = within(await screen.findByRole("region", { name: card.headline }));
  const moved = featured.getByRole("button", { name: /January 2027 moved most From 4 Bcf to 5 Bcf/ });
  await userEvent.click(moved);
  // Picking another month leaves that step, so the words and the chart never disagree.
  await userEvent.click(featured.getByRole("button", { name: /^June 2027: / }));
  expect(moved).toHaveAttribute("aria-pressed", "false");
});

test("the next three changes follow as cards, without the featured one, and lead to all of them", async () => {
  openHome([card, smaller(1), smaller(2), smaller(3), smaller(4)]);
  const latest = within(await screen.findByRole("region", { name: "Latest changes" }));
  expect(latest.getAllByRole("article").map((shown) => shown.getAttribute("aria-label")))
    .toEqual(["Smaller change 1", "Smaller change 2", "Smaller change 3"]);
  expect(latest.getByRole("link", { name: /All latest changes/ })).toHaveAttribute("href", "/latest");
});

test("an outlook with no big change says so and points to the Explorer", async () => {
  openHome([]);
  expect(await screen.findByText(/No annual changes above 2% in the newest outlook/)).toBeVisible();
  expect(screen.getByRole("link", { name: /Forecast Explorer/ })).toHaveAttribute("href", "/forecasts");
  expect(screen.queryByRole("region", { name: "Latest changes" })).toBeNull();
});

test.each([404, 500])("a site without its forecast changes (%s) still takes a question", async (status) => {
  openHome(status);
  await (status === 404 ? screen.findByText(/No forecast changes/) : screen.findByRole("alert"));
  expect(screen.getByLabelText("Your question")).toBeVisible();
  // Home hands the question over to be asked at once, so its own box says that it may be listed.
  expect(screen.getByLabelText("Your question")).toHaveAccessibleDescription(/may appear in Shared Research\. Leave out personal details\./);
  expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
});

test("Home leads to each energy page and the replay, unless the site has no forecast files", async () => {
  vi.stubGlobal("fetch", async (url: string, options?: RequestInit) => url.endsWith("/current.json") ? Response.json({ version: "one" }) :
    new Response(null, { status: options?.method === "HEAD" ? 200 : 404 }));
  openPublication();
  const { unmount } = render(<HomePage />);
  await screen.findByText(/forecast changes/);
  const links = within(screen.getByRole("navigation", { name: "Forecast pages" })).getAllByRole("link");
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["/oil", "/gas", "/electricity", "/renewables", "/replay"]);
  unmount();
  vi.stubGlobal("fetch", async () => new Response(null, { status: 404 }));
  openPublication();
  render(<HomePage />);
  await waitFor(() => expect(screen.queryByRole("navigation", { name: "Forecast pages" })).toBeNull());
});

/** Home with the briefing's files held back until `arrive` is called with a file's name, and the feed answering at once. */
function openHomeWithSlowBriefing() {
  const files: Record<string, object> = { "2026-04-08.json": APRIL_8,
    "index.json": { format: "briefings/1", briefings: [{ date: APRIL_8.date, topics: ["gas"], items: 3 }] } };
  const waiting: Record<string, () => void> = {};
  openHome([card, smaller(1)], {}, (name) =>
    new Promise(resolve => { waiting[name] = () => resolve(Response.json(files[name])); }));
  return async (name: string) => {
    await waitFor(() => expect(waiting[name]).toBeDefined());
    waiting[name]();
  };
}
const inOrder = (first: HTMLElement, second: HTMLElement) =>
  Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

test.each([["list", []], ["own file", ["index.json"]]])("a briefing %s that never answers does not keep the changes from Home", async (_, answered) => {
  const arrive = openHomeWithSlowBriefing();
  for (const name of answered) await arrive(name);
  expect(await screen.findByRole("region", { name: card.headline }, { timeout: 3000 })).toBeVisible();
  expect(screen.getByRole("article", { name: "Smaller change 1" })).toBeVisible();
  expect(screen.queryByText(/^Loading/)).toBeNull();
});

test("a briefing leads Home when it comes in time, and one that comes later goes last, below all that is being read", async () => {
  let arrive = openHomeWithSlowBriefing();
  await arrive("index.json");
  await arrive("2026-04-08.json");
  let briefing = await screen.findByRole("region", { name: "Energy briefing" });
  expect(inOrder(briefing, await screen.findByRole("region", { name: card.headline }))).toBe(true);
  cleanup();

  arrive = openHomeWithSlowBriefing();
  const changes = await screen.findByRole("region", { name: card.headline }, { timeout: 3000 });
  await arrive("index.json");
  await arrive("2026-04-08.json");
  briefing = await screen.findByRole("region", { name: "Energy briefing" });
  expect(inOrder(changes, briefing)).toBe(true);
  expect(inOrder(screen.getByRole("textbox"), briefing)).toBe(true);
  expect(changes).toBeInTheDocument(); // the same element: what is being read was not drawn again
});

test("a briefing drawn at the top stays there when the page is busy as its time runs out", async () => {
  const arrive = openHomeWithSlowBriefing();
  // As soon as the briefing is drawn, keep the page busy until the wait is over.
  const busy = new MutationObserver(() => {
    if (!screen.queryByRole("region", { name: "Energy briefing" })) return;
    busy.disconnect();
    for (const end = performance.now() + 1100; performance.now() < end;);
  });
  busy.observe(document.body, { childList: true, subtree: true });
  await arrive("index.json");
  await arrive("2026-04-08.json");
  const changes = await screen.findByRole("region", { name: card.headline }, { timeout: 3000 });
  await new Promise(resolve => setTimeout(resolve, 50));
  expect(inOrder(screen.getByRole("region", { name: "Energy briefing" }), changes)).toBe(true);
});
