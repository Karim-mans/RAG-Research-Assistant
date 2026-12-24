import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { openPublication } from "../publication";
import { LatestPage } from "./LatestPage";

const today = new Date().toISOString().slice(0, 10);
const cells = [4, 4.2].map((value, i) => ({ released_on: i ? "2026-04-07" : "2026-03-10",
  file_name: i ? "apr26_base.xlsx" : "mar26_base.xlsx", sheet: "2tab", cell: "B1", value }));
const investigation = { series_id: "NGHHUUS", target_period: "2027-01", kind: "revision",
  from_edition: "2026-03", to_edition: "2026-04", expected_cutoff: "2026-04-07", expected_cells: cells };
const card = {
  ...investigation, investigation, year: "2027", id: "a", unit: "dollars per million Btu", new_today: true,
  headline: "Gas price 2027 average up 5%", from_value: 4, to_value: 4.2,
  parts: { revision: 0.2, realisation: 0, correction: 0 }, released_on: "2026-04-07",
  explorer: "/forecasts?series=NGHHUUS", chart: ["2026-03", "2026-04"].map((edition, i) => ({
    edition, history_through: "2026-03", points: [{ period: "2027-01", value: 4 + i * 0.2, cell: "B1" }],
  })),
};
const answer = { id: "saved", claims: [{ statement: "Demand rose.", citations: [
  { title: "April report", ref: "P1", url: "https://www.eia.gov/report" },
] }] };
const stream = (...events: [string, unknown][]) =>
  new Response(events.map(([event, data]) => "event: " + event + "\ndata: " + JSON.stringify(data) + "\n\n").join(""));
const cited = () => stream(["progress", { step: "start" }], ["progress", { step: "check" }],
  ["answer", { kind: "answer", question: "Why?", claims: [] }], ["claim", answer.claims[0]],
  ["end", { status: "finished", kind: "answer" }]);

function openPage(ref: string | null, result: object = { id: "saved", reused: true }, status = 200,
  events: () => Response = cited, shown: object = card, found: string | null = null,
  availability: () => Response = () => Response.json({ available: true })) {
  const request = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/current.json")) return Response.json({ version: "one" });
    if (url.endsWith("cards.json")) return Response.json({
      format: "steo-cards/1", built_at: today + "T03:00:00Z", cards: [{ ...shown, explanation_ref: ref }],
    });
    if (url === "/api/investigations" && !options?.method) return availability();
    if (url.endsWith("documents.json")) return new Response(null, { status: 404 });
    if (url === "/api/investigations/saved") return Response.json({ id: found });
    if (url === "/api/investigations") return Response.json(result, { status });
    if (url.endsWith("/events")) return events();
    if (url === "/api/answers/saved") return Response.json(answer);
    return new Response(null, { status: 404 });
  });
  vi.stubGlobal("fetch", request);
  render(<LatestPage />);
  return request;
}
afterEach(() => { sessionStorage.clear(); vi.unstubAllGlobals(); });

test("prepared claims show the source and open the shared investigation with no POST", async () => {
  const request = openPage("saved");
  expect(await screen.findByText("Demand rose.")).toBeVisible();
  expect(screen.getByText("January 2027 revision")).toBeVisible();
  expect(screen.getByRole("link", { name: "April report" })).toHaveAttribute("href", "https://www.eia.gov/report");
  expect(screen.getByRole("link", { name: /full investigation/ })).toHaveAttribute("href", "/answers/saved");
  expect(screen.getByText("New today")).toBeVisible();
  expect(document.querySelector(".edition-marker")).toBeNull();
  expect(request.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
});

test("a card of one oil price names the other's move", async () => {
  openPage(null, undefined, 200, undefined, { ...card, headline: "Brent 2027 average up 2.4%",
    pair: { series_id: "WTIPUUS", percent: -0.9, headline: "WTI 2027 average down 0.9%" } });
  const move = await screen.findByRole("article", { name: "Brent 2027 average up 2.4%" });
  expect(move).toHaveTextContent("In the same outlook: WTI 2027 average down 0.9%.");
});

test.each([true, false])("explicit click says it uses a question, sends the card's figures and shows the claim (%s)", async reused => {
  const request = openPage("missing", { id: "saved", reused }, reused ? 200 : 202);
  const button = await screen.findByRole("button", { name: /Investigate the January 2027 revision/ });
  expect(screen.getByText(/A new investigation uses one daily question/)).toBeVisible();
  expect(screen.getByText(/Evidence through 7 April 2026/)).toBeVisible();
  expect(request.mock.calls.some(([url, options]) => url === "/api/investigations" && options?.method === "POST")).toBe(false);
  await userEvent.click(button);
  expect(await screen.findByText("Demand rose.")).toBeVisible();
  expect(screen.getByText("January 2027 revision")).toBeVisible();
  expect(screen.getByRole("link", { name: /full investigation/ })).toHaveAttribute("href", "/answers/saved");
  const posts = request.mock.calls.filter(([url, init]) => init?.method === "POST" && !url.endsWith("/saved"));
  expect(posts).toHaveLength(1);
  // The card's own figures go with the request, so the server turns it away if the archive now differs.
  expect(JSON.parse(String(posts[0][1]?.body))).toEqual(investigation);
  expect(screen.queryByLabelText("Follow-up question")).toBeNull();
});

test("a card without a prepared explanation shows one a visitor has already saved, with no button", async () => {
  const request = openPage(null, undefined, 200, undefined, card, "saved");
  expect(await screen.findByText("Demand rose.")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Investigate/ })).toBeNull();
  expect(request.mock.calls.some(([url, options]) => url === "/api/investigations" && options?.method === "POST")).toBe(false);
});

test.each(["saved", null])("while a data series is off a card keeps its chart and says why it has no explanation (%s)", async ref => {
  const message = "Investigations are paused while a data series is not shown on this site.";
  openPage(ref, undefined, 200, undefined, ref ? card : { ...card, investigation: null }, null,
    () => Response.json({ available: false, message }));
  expect(await screen.findByText(message)).toHaveAttribute("role", "status");
  expect(screen.queryByText("Demand rose.")).toBeNull();
  expect(screen.getByRole("group", { name: /edition, / })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Investigate/ })).toBeNull();
});

test("a live investigation shows its progress steps", async () => {
  let finish: (response: Response) => void = () => {};
  openPage(null, { id: "saved", reused: false }, 202, () => new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode('event: progress\ndata: {"step":"check"}\n\n'));
      finish = () => controller.close();
    },
  })));
  await userEvent.click(await screen.findByRole("button", { name: /Investigate/ }));
  expect(await screen.findByText("Checking the quotes against the sources")).toBeVisible();
  finish(new Response());
});

test.each([
  [429, "You have used today's questions."],
  [409, "This edition has changed. Reload the Explorer."],
])("a refused request (%s) shows the server's reason and leaves the Explorer available", async (status, message) => {
  openPage(null, { message }, status);
  await userEvent.click(await screen.findByRole("button", { name: /Investigate/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getByRole("link", { name: /Explore this change/ })).toHaveAttribute("href", card.explorer + "&point=2027-01");
});

test("a run that fails says why, not that no explanation exists", async () => {
  openPage(null, { id: "run", reused: false }, 202, () => stream(
    ["end", { status: "failed", message: "The language model the assistant relies on is not answering right now." }]));
  await userEvent.click(await screen.findByRole("button", { name: /Investigate/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("not answering right now");
  expect(screen.queryByText(/No cited explanation/)).toBeNull();
});

test("an archive with no explanation shows the refusal and what it lacks", async () => {
  openPage(null, { id: "run", reused: false }, 202, () => stream(
    ["answer", { kind: "refusal", question: "Why?", claims: [], message: "No report before 7 April explains it." }],
    ["end", { status: "finished", kind: "refusal" }]));
  await userEvent.click(await screen.findByRole("button", { name: /Investigate/ }));
  expect(await screen.findByText("No verified answer in the archive")).toBeVisible();
  expect(screen.getByText("No report before 7 April explains it.")).toBeVisible();
});

test("a card file without the card's figures offers no live investigation", async () => {
  const { expected_cutoff: _cutoff, expected_cells: _cells, ...older } = investigation;
  openPage(null, undefined, 200, undefined, { ...card, investigation: older });
  expect(await screen.findByText("Gas price 2027 average up 5%")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Investigate/ })).toBeNull();
});

test("a yearly total's card says its chart shows monthly values over the whole year", async () => {
  openPage("saved", undefined, 200, undefined, { ...card, unit: "billion kilowatthours", yearly_rule: "sum",
    headline: "US electricity consumption 2027 total up 17.0%" });
  expect(await screen.findByText(
    "Monthly values in billion kilowatthours, January to December 2027. The yearly total adds them up.")).toBeVisible();
});

test("one link opens the explained month, or the month picked on the card", async () => {
  const chart = card.chart.map(line => ({ ...line, points: [...line.points, { period: "2027-02", value: 4.5, cell: "B2" }] }));
  openPage("saved", undefined, 200, undefined, { ...card, chart });
  const link = await screen.findByRole("link", { name: /Explore this change/ });
  expect(link).toHaveAttribute("href", "/forecasts?series=NGHHUUS&point=2027-01");
  await userEvent.click(screen.getByRole("button", { name: /^February 2027: / }));
  expect(link).toHaveAttribute("href", "/forecasts?series=NGHHUUS&point=2027-02");
  expect(screen.queryByRole("link", { name: /Inspect|both editions/ })).toBeNull();
});

test.each([
  ["Henry Hub's 2026 in November 2026", { revision: -0.1009410833, realisation: -0.01309758333, correction: 0 },
    "Revision −$0.10, months now recorded −$0.01"],
  ["all three kinds", { revision: 0.25, realisation: -0.05, correction: 0.02 },
    "Revision +$0.25, months now recorded −$0.05, correction +$0.02"],
  ["a part too small to show", { revision: 0.1458333333, realisation: 0.001166666667, correction: 0 }, null],
  ["one kind alone", { revision: 0.2, realisation: 0, correction: 0 }, null],
])("the card splits its change where more than one kind played a part: %s", async (_, parts, line) => {
  openPage("saved", undefined, 200, undefined, { ...card, parts });
  await screen.findByText(card.headline);
  if (line) expect(screen.getByText(line)).toBeVisible();
  else expect(screen.queryByText(/^Revision [+−]/)).toBeNull();
});

test("the Explorer link is a valid address whatever the card's Explorer link", async () => {
  openPage("saved", undefined, 200, undefined, { ...card, explorer: "https://elsewhere.example/" });
  expect(await screen.findByRole("link", { name: /Explore this change/ })).toHaveAttribute("href", "/forecasts?point=2027-01");
});

test.each([true, false])("documents left out are named, and no page says that there were none (others: %s)", async others => {
  const run = { state: "updated", checked_at: today + "T03:30:00Z", changed_at: today + "T04:00:00Z" };
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("/current.json") ? Response.json({ version: "one" }) :
    url.endsWith("/status.json") ? Response.json({ format: "section-status/1", sections: { new_documents: run } }) :
    url.endsWith("/sections.json") ? Response.json({ format: "section-dates/1", changed: { new_documents: run.changed_at } }) :
    url.endsWith("/documents.json") ? Response.json({ format: "new-documents/1", collected_on: today, withheld: ["EIA"],
      publishers: others ? [{ id: "ofgem", publisher: "Ofgem", credit: "Ofgem", documents: [
        { title: "Price cap", published_on: null, url: "https://www.ofgem.gov.uk/a", summary: null }] }] : [] }) :
    new Response(null, { status: 404 }));
  openPublication();
  render(<LatestPage />);
  expect(await screen.findByText("New documents from EIA are not shown on this site at present.")).toBeVisible();
  expect(screen.queryByText("No new documents in this run.")).toBeNull();
  expect(screen.queryAllByRole("link", { name: /Price cap/ })).toHaveLength(others ? 1 : 0);
  const date = await screen.findByText(/Last checked/);
  // The last change was of a list this page does not show.
  if (others) expect(date).toHaveTextContent(/Updated.*Last change/);
  else expect(date).not.toHaveTextContent(/Updated|Last change/);
});

test.each([
  ["nothing_new", 0, "No new documents in this run."],
  ["failed", 0, "No new documents in the last update that worked."],
  ["nothing_new", 40, "No new documents in the last update that worked."],
])("an empty list after an update that is %s, checked %s hours ago", async (state, hours, words) => {
  const run = { state, checked_at: new Date(Date.now() - hours * 3600_000).toISOString(), changed_at: null };
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("/current.json") ? Response.json({ version: "one" }) :
    url.endsWith("/status.json") ? Response.json({ format: "section-status/1", sections: { new_documents: run } }) :
    url.endsWith("/documents.json") ? Response.json({ format: "new-documents/1", collected_on: today, publishers: [] }) :
    new Response(null, { status: 404 }));
  openPublication();
  render(<LatestPage />);
  expect(await screen.findByText(/Last checked/)).toBeVisible();
  expect(screen.getByText(/^No new documents/)).toHaveTextContent(words);
});

test("a broken forecast feed leaves dated documents readable without a stale badge", async () => {
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("/current.json") ? Response.json({ version: "one" }) :
    url.endsWith("cards.json") ? Response.json({}, { status: 500 }) :
    Response.json({ format: "new-documents/1", collected_on: "2025-04-07", publishers: [{
      id: "eia_news", publisher: "EIA", credit: "Source EIA", documents: [
        { title: "Gas stocks", published_on: "2025-04-06", url: "https://www.eia.gov/", summary: "Storage fell." },
      ],
    }] }));
  render(<LatestPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("forecast changes");
  expect(await screen.findByText(/Storage fell/)).toBeVisible();
  expect(screen.getByText(/Published 6 April 2025/)).toBeVisible();
  expect(screen.queryByText("New today")).toBeNull();
  expect(screen.getByText("Source EIA")).toBeVisible();
});

const paused = { status: "paused", message: "This part of the site is paused for the nightly update. It should be back at about 05:05 UTC." };

test.each([null, "saved"])("during the nightly update the card keeps its chart and says its explanation is paused (%s)", async ref => {
  const request = vi.fn(async (url: string, _options?: RequestInit) => url.endsWith("/current.json") ? Response.json({ version: "one" }) : url.endsWith("cards.json")
    ? Response.json({ format: "steo-cards/1", built_at: today + "T03:00:00Z", cards: [{ ...card, explanation_ref: ref }] })
    : url.startsWith("/api/forecasts/") ? new Response(null, { status: 404 }) : Response.json(paused, { status: 503 }));
  vi.stubGlobal("fetch", request);
  render(<LatestPage />);
  expect(await screen.findByText(paused.message)).toHaveAttribute("role", "status");
  expect(screen.getByRole("group", { name: /Gas price 2027/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Investigate/ })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("an API that fails at any other time is an error, not a pause", async () => {
  openPage(null, {}, 200, cited, card, null, () => new Response(null, { status: 502 }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Investigations cannot be reached right now. Please try again later.");
  expect(screen.queryByText(/nightly update/)).toBeNull();
});
