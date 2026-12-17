import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { LatestPage } from "./LatestPage";

const today = new Date().toISOString().slice(0, 10);
const investigation = { series_id: "NGHHUUS", target_period: "2027-01", kind: "revision",
  from_edition: "2026-03", to_edition: "2026-04" };
const card = {
  ...investigation, investigation, year: "2027", id: "a", unit: "dollars per million Btu", new_today: true,
  headline: "Gas price 2027 average up 5%", from_value: 4, to_value: 4.2, released_on: "2026-04-07",
  explorer: "/forecasts?series=NGHHUUS", chart: ["2026-03", "2026-04"].map((edition, i) => ({
    edition, history_through: "2026-03", points: [{ period: "2027-01", value: 4 + i * 0.2, cell: "B1" }],
  })),
};
const answer = { id: "saved", claims: [{ statement: "Demand rose.", citations: [
  { title: "April report", ref: "P1", url: "https://www.eia.gov/report" },
] }] };

function openPage(ref: string | null, result = { id: "saved", reused: true }, status = 200) {
  const request = vi.fn(async (url: string, _options?: RequestInit) => {
    if (url.endsWith("cards.json")) return Response.json({
      format: "steo-cards/1", built_at: today + "T03:00:00Z", cards: [{ ...card, explanation_ref: ref }],
    }, { headers: { "X-Investigations": "available" } });
    if (url.endsWith("documents.json")) return new Response(null, { status: 404 });
    if (url === "/api/investigations") return Response.json(result, { status });
    if (url.endsWith("/events")) return new Response('event: end\ndata: {"status":"finished","kind":"answer"}\n\n');
    if (url === "/api/answers/saved") return Response.json(answer);
    return new Response(null, { status: 404 });
  });
  vi.stubGlobal("fetch", request);
  render(<LatestPage />);
  return request;
}
afterEach(() => vi.unstubAllGlobals());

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

test.each([true, false])("explicit click sends monthly IDs only and follows a run unless reused (%s)", async reused => {
  const request = openPage("missing", { id: "saved", reused }, reused ? 200 : 202);
  const button = await screen.findByRole("button", { name: /Investigate the January 2027 revision/ });
  expect(request.mock.calls.some(([url]) => url === "/api/investigations")).toBe(false);
  await userEvent.click(button);
  expect(await screen.findByText("Demand rose.")).toBeVisible();
  expect(screen.getByText("January 2027 revision")).toBeVisible();
  const posts = request.mock.calls.filter(([, init]) => init?.method === "POST");
  expect(posts).toHaveLength(1);
  expect(JSON.parse(String(posts[0][1]?.body))).toEqual(investigation);
  expect(request.mock.calls.some(([url]) => url === "/api/runs/saved/events")).toBe(!reused);
});

test("a limit leaves the Explorer available", async () => {
  openPage(null, { id: "", reused: false }, 429);
  await userEvent.click(await screen.findByRole("button", { name: /Investigate/ }));
  expect(await screen.findByText(/investigation is unavailable/)).toBeVisible();
  expect(screen.getByRole("link", { name: /Explore both/ })).toHaveAttribute("href", card.explorer);
});

test("a broken forecast feed leaves dated documents readable without a stale badge", async () => {
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("cards.json") ? Response.json({}, { status: 500 }) :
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
