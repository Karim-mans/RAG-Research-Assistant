// Each section of Home, Latest changes and the Explorer says when it last changed, when its sources were last checked and
// how the last nightly run went for it. The dates come with the publication the page reads, the rest from the status file.
import { render, screen, waitFor, within } from "@testing-library/react";
import { act } from "react";
import { openPublication } from "./publication";
import { Site } from "./Site";

const INDEX = import.meta.glob("./forecast/fixtures/*.json", { eager: true, import: "default" }) as Record<string, object>;
const CHANGED = "2026-12-14T04:40:00Z";
const CHECKED = "2026-12-20T03:52:00Z";
const FILES: Record<string, object> = {
  "cards.json": { format: "steo-cards/1", built_at: "2026-12-20T04:30:00Z", cards: [] },
  "documents.json": { format: "new-documents/1", collected_on: "2026-12-20", publishers: [] },
};

/** The web server: `state` is what the last run left for every section, or null before there was a status file;
 * `changed` are the dates in the publication, or null in one from before there were any. */
function serve(state: object | null, changed: string | null = CHANGED, open = true) {
  const entry = { state: "nothing_new", checked_at: CHECKED, changed_at: CHANGED, ...state };
  const all = <T,>(value: T) => ({ explorer: value, forecast_changes: value, new_documents: value });
  vi.stubGlobal("fetch", async (url: string) => {
    const name = url.split("/").at(-1)!;
    const found = url === "/api/status.json" ? state && { format: "section-status/1", sections: { ...all(entry), later_section: entry } } :
      name === "current.json" ? { version: "one" } :
      name === "sections.json" ? changed && { format: "section-dates/1", changed: all(changed) } :
      url.startsWith("/api/forecasts/") ? FILES[name] ?? INDEX[`./forecast/fixtures/${name}`] : { available: false };
    return found ? Response.json(found) : new Response(null, { status: 404 });
  });
  if (open) openPublication();
}
beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-20T09:00:00Z") }));
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); history.replaceState(null, "", "/"); });

const section = async (name: string) => within((await screen.findByRole("heading", { name })).closest("section")!);

test("each section of Latest changes shows its own dates and state", async () => {
  serve({});
  render(<Site path="/latest" />);
  for (const name of ["Forecast changes", "New documents"]) {
    const line = await (await section(name)).findByText(/Last change/);
    expect(line).toHaveTextContent("Nothing new Last change 14 December 2026 · Last checked 20 December 2026, 03:52 UTC");
  }
});

test.each(["/", "/forecasts"])("%s shows its section's date and state, and no build date", async path => {
  serve({ state: "updated", changed_at: CHECKED }, CHECKED);
  history.replaceState(null, "", path);
  render(<Site path={path} />);
  expect(await screen.findByText(/Last change/)).toHaveTextContent(
    "Updated Last change 20 December 2026 · Last checked 20 December 2026, 03:52 UTC");
  expect(screen.queryByText(/Data built/)).toBeNull();
});

test.each([
  ["partly_updated", "Partly updated Some of its sources could not be checked."],
  ["partly_checked", "Partly checked Nothing new in the sources read; some could not be checked."],
  ["failed", "Update failed This is the last good version."],
])("a section that was %s says what that means", async (state, text) => {
  serve({ state });
  render(<Site path="/latest" />);
  expect(await (await section("New documents")).findByText(/Last change/)).toHaveTextContent(text);
});

test.each([
  ["2026-12-18T21:00:00Z", "Nothing new"], // exactly 36 hours
  ["2026-12-18T20:59:00Z", "Late"],
])("a section last checked at %s is: %s", async (checked_at, label) => {
  serve({ checked_at });
  render(<Site path="/latest" />);
  const line = await (await section("New documents")).findByText(/Last change/);
  expect(within(line).getByText(label)).toBeVisible();
});

test("after a rollback the section shows the date of the data served, not of the run that was undone", async () => {
  serve({ state: "updated", changed_at: CHECKED }, CHANGED);
  render(<Site path="/latest" />);
  const line = await (await section("Forecast changes")).findByText(/Last change/);
  expect(line).toHaveTextContent("Earlier version Last change 14 December 2026 · Last checked 20 December 2026, 03:52 UTC");
});

test("data newer than the last status, as after a run killed once it had switched, is not called failed or unchanged", async () => {
  serve({ state: "failed", checked_at: "2026-12-19T03:52:00Z" }, "2026-12-20T04:40:00Z");
  render(<Site path="/latest" />);
  const line = await (await section("Forecast changes")).findByText(/Last change/);
  expect(line).toHaveTextContent("Updated Last change 20 December 2026 · Last checked 19 December 2026, 03:52 UTC");
});

test("without a status file or change dates, the section shows the date its file was built", async () => {
  serve(null, null);
  render(<Site path="/latest" />);
  const line = await (await section("Forecast changes")).findByText(/Last change/);
  expect(line).toHaveTextContent(/^Last change 20 December 2026$/);
});

test.each([["/inflation", "inflation"], ["/interest-rates", "rates"]])("%s says under each country how its own sources went", async (path, page) => {
  const uk = { state: "failed", checked_at: "2026-12-18T20:00:00Z", changed_at: "2026-11-19T04:40:00Z" };
  const us = { state: "updated", checked_at: CHECKED, changed_at: CHECKED };
  const whole = { state: "partly_updated", checked_at: CHECKED, changed_at: CHECKED };
  const dates = (runs: Record<string, typeof uk>) => Object.fromEntries(Object.entries(runs).map(([name, run]) => [name, run.changed_at]));
  const open = async (runs: Record<string, typeof uk>) => {
    vi.stubGlobal("fetch", async (url: string) => {
      const name = url.split("/").at(-1)!;
      const found = url === "/api/status.json" ? { format: "section-status/1", sections: runs } :
        name === "current.json" ? { version: "one" } :
        name === "sections.json" ? { format: "section-dates/1", changed: dates(runs) } :
        name === `${page}.json` ? INDEX[`./forecast/fixtures/${name}`] : null;
      return found ? Response.json(found) : new Response(null, { status: 404 });
    });
    openPublication();
    const shown = render(<Site path={path} />);
    const lines = [];
    for (const name of ["United Kingdom", "United States"]) lines.push((await (await section(name)).findByText(/Last change/)).textContent);
    shown.unmount();
    return lines;
  };
  expect(await open({ [page]: whole, [`${page}_uk`]: uk, [`${page}_us`]: us })).toEqual([
    "Late Its sources have not been checked for more than 36 hours. Last change 19 November 2026 · Last checked 18 December 2026, 20:00 UTC",
    "Updated Last change 20 December 2026 · Last checked 20 December 2026, 03:52 UTC"]);
  // Files from before each country had its own entry: both show the page's.
  const both = "Partly updated Some of its sources could not be checked. Last change 20 December 2026 · Last checked 20 December 2026, 03:52 UTC";
  expect(await open({ [page]: whole })).toEqual([both, both]);
});

/** The tab goes out of view and comes back `minutes` later. */
function comeBack(minutes: number) {
  vi.setSystemTime(Date.now() + minutes * 60 * 1000);
  for (const state of ["hidden", "visible"]) {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue(state as DocumentVisibilityState);
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
  }
}

test("a page left open reads the status again when its tab comes back, and keeps its data", async () => {
  serve({ state: "nothing_new" });
  render(<Site path="/latest" />);
  expect(await (await section("New documents")).findByText(/Last change/)).toHaveTextContent("Nothing new");
  serve({ state: "updated", checked_at: "2026-12-21T03:52:00Z" }, CHANGED, false);  // the next night's run
  const asked = vi.fn(fetch);
  vi.stubGlobal("fetch", asked);
  comeBack(23 * 60);
  expect(await (await section("New documents")).findByText(/Last checked 21 December 2026/)).toHaveTextContent("Updated");
  expect(asked.mock.calls.map(([url]) => url)).toEqual(["/api/status.json"]);
});

test("a status that could not be read is read again when the tab comes back", async () => {
  serve({ state: "updated" });
  const working = fetch;
  vi.stubGlobal("fetch", async (url: string) => url === "/api/status.json" ? new Response(null, { status: 502 }) : working(url));
  render(<Site path="/latest" />);
  expect(await (await section("New documents")).findByText(/Last change/)).not.toHaveTextContent("Updated");
  vi.stubGlobal("fetch", working);
  comeBack(0);
  const documents = await section("New documents");
  await waitFor(() => expect(documents.getByText(/Last change/)).toHaveTextContent(/^Updated Last change/));
});
