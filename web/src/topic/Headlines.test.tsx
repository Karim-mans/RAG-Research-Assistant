// The strip of other outlets' headlines on the topic pages, from the file that the web server hands out beside the
// publications (scripts/headlines/strip.py).
import { act, render, screen, waitFor, within } from "@testing-library/react";
import { openPublication } from "../publication";
import { Site } from "../Site";

const FIXTURES = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" }) as Record<string, object>;
const NAME = "Headlines from other outlets";

const CARBON = { id: "carbon", outlet: "Carbon Brief", time: "published", refreshed_at: "2026-12-20T03:31:00Z",
  credit: "Carbon Brief, published under CC BY-NC-ND 4.0.",
  headlines: [{ title: "What the pledge means for <b>forests</b>", url: "https://www.carbonbrief.org/pledge", at: "2026-12-18T12:10:52Z" }] };
const GOVUK = { id: "desnz", outlet: "GOV.UK", time: "updated", refreshed_at: "2026-12-20T03:31:00Z",
  credit: "Contains public sector information licensed under the Open Government Licence v3.0.",
  headlines: [{ title: "Energy reforms", url: "https://www.gov.uk/government/news/energy-reforms", at: "2026-12-18T14:00:41Z" }] };

/** The web server, with these outlets in the strip's file, or no such file. */
function serve(outlets: object[] | null) {
  const asked: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    asked.push(url);
    const name = url.split("/").at(-1)!;
    const found = url === "/api/headlines.json" ? outlets && { format: "headlines/1", outlets } :
      name === "current.json" ? { version: "one" } :
      url.startsWith("/api/forecasts/") ? FIXTURES[`../forecast/fixtures/${name}`] : { available: false };
    return found ? Response.json(found) : new Response(null, { status: 404 });
  });
  openPublication();
  return asked;
}
beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-20T09:00:00Z") }));
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

test.each(["/gas", "/electricity", "/renewables"])("%s ends with the headlines: title, outlet, time and a link to the outlet", async path => {
  serve([CARBON, GOVUK]);
  render(<Site path={path} />);
  const strip = await screen.findByRole("region", { name: NAME });
  expect(strip).toHaveTextContent("Not checked by this site, and not used in its answers.");
  // Newest first, whichever the outlet, and a title is text, never markup.
  expect(within(strip).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "GOV.UKEnergy reforms ↗Updated 18 December 2026, 14:00 UTC",
    "Carbon BriefWhat the pledge means for <b>forests</b> ↗18 December 2026, 12:10 UTC"]);
  expect(within(strip).getAllByRole("link").map(link => link.getAttribute("href")))
    .toEqual([GOVUK.headlines[0].url, CARBON.headlines[0].url]);
  for (const { credit } of [CARBON, GOVUK]) expect(strip).toHaveTextContent(credit);
  expect(screen.getByRole("main").querySelector(".chart-page")!.lastElementChild).toBe(strip);
});

test("an outlet last read more than three days ago is hidden, and with none left so is the strip", async () => {
  serve([{ ...CARBON, refreshed_at: "2026-12-17T08:59:00Z" }, { ...GOVUK, refreshed_at: "2026-12-17T09:01:00Z" }]);
  const { unmount } = render(<Site path="/gas" />);
  const strip = await screen.findByRole("region", { name: NAME });
  expect(strip).toHaveTextContent("GOV.UK");
  expect(strip).not.toHaveTextContent("Carbon Brief");
  expect(strip).toHaveTextContent("Last checked 17 December 2026, 09:01 UTC");
  unmount();
  vi.setSystemTime(new Date("2026-12-20T09:02:00Z"));
  openPublication();
  await expectNoStrip();
});

test.each([["no outlet switched on", []], ["no such file", null], ["a file of another form", [{ id: "carbon" }]]])(
  "with %s the page has no strip and no error", async (_, outlets) => {
    serve(outlets);
    await expectNoStrip();
  });

async function expectNoStrip() {
  render(<Site path="/gas" />);
  await screen.findAllByRole("region", { name: /^Forecast accuracy/ });
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
}

/** The tab goes out of view and comes back `minutes` later. */
function comeBack(minutes: number) {
  vi.setSystemTime(Date.now() + minutes * 60 * 1000);
  for (const state of ["hidden", "visible"]) {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue(state as DocumentVisibilityState);
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
  }
}

test("a page left open drops an outlet switched off since when its tab comes back, without blinking", async () => {
  serve([CARBON, GOVUK]);
  render(<Site path="/gas" />);
  const strip = await screen.findByRole("region", { name: NAME });
  expect(strip).toHaveTextContent("Carbon Brief");
  const working = fetch;
  let answer = () => {};
  const asked: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    asked.push(url);
    if (url !== "/api/headlines.json") return working(url);
    await new Promise<void>(resolve => { answer = resolve; });
    return Response.json({ format: "headlines/1", outlets: [GOVUK] });
  });
  comeBack(0.5);
  expect(asked).not.toContain("/api/headlines.json");  // read less than a minute ago
  comeBack(2);
  await waitFor(() => expect(asked).toContain("/api/headlines.json"));
  expect(strip).toBeInTheDocument();
  expect(strip).toHaveTextContent("Carbon Brief");
  await act(async () => answer());
  await waitFor(() => expect(strip).not.toHaveTextContent("Carbon Brief"));
  expect(strip).toHaveTextContent("GOV.UK");
});

test("the strip goes when its file was deleted since, as when nothing may be shown", async () => {
  serve([CARBON]);
  render(<Site path="/gas" />);
  const strip = await screen.findByRole("region", { name: NAME });
  const working = fetch;
  vi.stubGlobal("fetch", async (url: string) => url === "/api/headlines.json" ? new Response(null, { status: 404 }) : working(url));
  comeBack(2);
  await waitFor(() => expect(strip).not.toBeInTheDocument());
});

test("no page but the topic pages reads the headlines", async () => {
  const asked = serve([CARBON]);
  render(<Site path="/latest" />);
  await screen.findByRole("heading", { level: 1 });
  expect(asked).not.toContain("/api/headlines.json");
});
