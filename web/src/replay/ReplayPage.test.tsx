import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ForecastSeriesFile } from "../forecast/types";
import type { Load } from "../publication";
import { BRENT, INDEX, MONTH } from "./invented";
import { ReplayPage } from "./ReplayPage";

const FILES = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" });
const fromFixtures: Load = (name) => Promise.resolve(FILES[`../forecast/fixtures/${name}`]);

const invented = (files: Record<string, unknown> = {}): Load => (name) => {
  const all: Record<string, unknown> = { "index.json": INDEX, "BREPUUS.json": BRENT, ...files };
  return name in all ? Promise.resolve(all[name]) : Promise.reject(new Error("404"));
};

async function open(search = "", load = invented()) {
  history.replaceState(null, "", "/replay" + search);
  const page = render(<ReplayPage load={load} />);
  await screen.findByRole("heading", { level: 2 });
  return page;
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const step = () => screen.getByRole("status", { name: "Current step" });
const reached = () => within(screen.getByRole("list", { name: "Steps so far" })).getAllByRole("listitem");
// The page writes its address in an effect, which can run a moment after a load-driven render is on the screen.
const address = () => Object.fromEntries(new URLSearchParams(location.search));

beforeEach(() => history.replaceState(null, "", "/replay"));
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

test("opens on Brent for October 2026 at its first step", async () => {
  await open("", fromFixtures);
  expect(screen.getByLabelText("Series")).toHaveDisplayValue("Brent crude oil spot price");
  expect(screen.getByLabelText("Month")).toHaveDisplayValue("October 2026");
  expect(within(screen.getByLabelText("Series")).getAllByRole("option")).toHaveLength(2);
  expect(step()).toHaveTextContent(/^January 2026 edition: \$\d+\.\d\d$/);
  await waitFor(() => expect(address()).toEqual({ series: "BREPUUS", month: "2026-10", step: "2026-01", view: "normal" }));
});

test("at every step nothing published later is on the page, in any text, label or attribute", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03");
  // Each step's value and edition; then what only the outcome, the later editions and the daily values say.
  const order = [["60.11", "October 2025"], ["65.22", "November 2025"], ["53.33", "January 2026"],
    ["90.55", "March 2026 edition"], ["71.44", "February 2026"]];
  const never = ["120.66", "124.77", "133.88", "April 2026", "May 2026 edition", "2026-04_", "2026-05", "8 May"];
  for (let at = 0; at < order.length; at++) {
    // The page's whole markup and the tab's title. The reachable months are the same at every step.
    const everything = container.innerHTML + document.title;
    for (const [value] of order.slice(0, at + 1)) expect(everything).toContain(value);
    for (const [value, edition] of order.slice(at + 1)) {
      expect(everything).not.toContain(value);
      expect(everything).not.toContain(edition);
    }
    for (const later of at === 4 ? never.filter(words => words !== "April 2026") : never) expect(everything).not.toContain(later);
    expect(everything).not.toMatch(/\bof 5\b|5 steps|outcome|recorded/i);
    expect(reached()).toHaveLength(at + 1);
    expect(screen.queryByRole("button", { name: /what happened/ }) !== null).toBe(at === 4);
    if (at < 4) await userEvent.click(button("Next"));
  }
});

// The highest label on the value axis, in dollars.
const highest = (container: HTMLElement) =>
  Math.max(...[...container.querySelectorAll(".grid text")].map(t => Number(t.textContent!.replace("$", ""))));
const lastPoint = (container: HTMLElement) => Number([...container.querySelectorAll("circle")].at(-1)!.getAttribute("cx"));

test("the value axis covers only the steps reached, and the time axis does not tell of a later release", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03");
  expect(highest(container)).toBeLessThanOrEqual(70);
  const first = lastPoint(container);
  for (let i = 0; i < 2; i++) await userEvent.click(button("Next"));
  expect(highest(container)).toBeLessThanOrEqual(70);
  // The January point is well short of the end: the axis runs to the end of March, whatever comes.
  const width = Number(container.querySelector(".grid line")!.getAttribute("x2"));
  expect(lastPoint(container)).toBeGreaterThan(first);
  expect(lastPoint(container)).toBeLessThan(width * 0.6);
  await userEvent.click(button("Next"));
  expect(highest(container)).toBeGreaterThanOrEqual(90);
  const march = lastPoint(container);
  await userEvent.click(button("Next"));
  // The re-issue of 20 April is past the end of March, so the axis grows only now and March's point moves left.
  const points = [...container.querySelectorAll("circle")].map(c => Number(c.getAttribute("cx")));
  expect(points[3]).toBeLessThan(march);
});

test("each step gives its edition, release day, value, move and workbook cell, and says what lies between", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-01");
  expect(step()).toHaveTextContent("January 2026 edition: $53.33, down $11.89 from the November 2025 edition");
  const current = reached()[2];
  expect(current).toHaveTextContent("released 13 January 2026");
  expect(current).toHaveTextContent("The December 2025 edition, released between them, does not give this month.");
  const panel = screen.getByRole("region", { name: "This step" });
  expect(panel).toHaveTextContent("Released 13 January 2026");
  expect(panel).toHaveTextContent("The December 2025 edition, released between them, does not give this month.");
  expect(panel).toHaveTextContent("Cell F8");
  expect(within(panel).getByRole("link", { name: "2026-01_base.xlsx" })).toHaveAttribute("href", "https://example.org/2026-01_base.xlsx");
  expect(reached()[0]).not.toHaveTextContent(/up|down|from/);
});

test("a re-issued edition is marked and stands at its own date, after the edition it precedes", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-02");
  expect(step()).toHaveTextContent("February 2026 edition, re-issued: $71.44, down $19.11 from the March 2026 edition");
  expect(reached()[4]).toHaveTextContent("February 2026 edition, re-issued, released 20 April 2026");
  expect(reached()[3]).toHaveTextContent(/^March 2026 edition, released 10 March 2026/);
});

test("the outcome shows only when asked for, with its edition, the first-reported value and each step's error, and hides on going back", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-02");
  expect(document.body).not.toHaveTextContent("124.77");
  await userEvent.click(button("Reveal what happened"));
  const outcome = screen.getByRole("status", { name: "What happened" });
  expect(outcome).toHaveTextContent("March 2026 came in at $124.77, as the May 2026 edition records it.");
  expect(outcome).toHaveTextContent("It was first reported as $120.66, in the April 2026 edition.");
  expect(reached()[0]).toHaveTextContent("Error −$64.66 (−51.8%); against first reported −$60.55 (−50.2%)");
  expect(screen.getByRole("img", { name: "What happened: $124.77" })).toBeInTheDocument();
  expect(address()).toMatchObject({ step: "2026-02", reveal: "1" });
  expect(button("Hide what happened")).toHaveFocus();
  expect(document.body).not.toHaveTextContent("133.88");  // a daily value is never an outcome

  await userEvent.click(button("Previous"));
  expect(document.body).not.toHaveTextContent(/124\.77|120\.66|Error/);
  expect(address()).not.toHaveProperty("reveal");
  await userEvent.click(button("Next"));
  expect(document.body).not.toHaveTextContent("124.77");
  expect(button("Reveal what happened")).toBeInTheDocument();
});

test("a month first recorded with the same value names no first-reported one", async () => {
  const same = { ...BRENT, outcomes: BRENT.outcomes.map(o => ({ ...o, first_reported: { edition: "2026-04", value: 124.77 } })) };
  await open("?series=BREPUUS&month=2026-03&step=2026-02&reveal=1", invented({ "BREPUUS.json": same }));
  expect(screen.getByRole("status", { name: "What happened" })).toHaveTextContent("$124.77");
  expect(document.body).not.toHaveTextContent("first reported");
});

test("a month no edition records yet says so only once asked", async () => {
  await open("?series=BREPUUS&month=2026-06&step=2026-05");
  expect(document.body).not.toHaveTextContent(/no edition/i);
  await userEvent.click(button("Reveal what happened"));
  expect(screen.getByRole("status", { name: "What happened" })).toHaveTextContent("No edition records June 2026 yet, so there is no outcome to show.");
  expect(document.body).not.toHaveTextContent("133.88");
});

test("a shared address opens the same step, and reveals only if it says so", async () => {
  const { unmount } = await open("?series=BREPUUS&month=2026-03&step=2026-02&view=normal&reveal=1");
  expect(document.body).toHaveTextContent("124.77");
  unmount();
  const again = await open("?series=BREPUUS&month=2026-03&step=2026-02&view=normal");
  expect(reached()).toHaveLength(5);
  expect(document.body).not.toHaveTextContent("124.77");
  again.unmount();
  await open("?series=BREPUUS&month=2026-03&step=2025-11&reveal=1");
  expect(reached()).toHaveLength(2);
  expect(document.body).not.toHaveTextContent("124.77");
  await waitFor(() => expect(address()).toEqual({ series: "BREPUUS", month: MONTH, step: "2025-11", view: "normal" }));
});

test("an address for a series that is not offered, or names none, opens the default at its first step, hidden", async () => {
  for (const series of ["series=WTIPUUS&", ""]) {
    const { unmount } = await open(`?${series}month=2026-03&step=2026-02&reveal=1`);
    expect(reached()).toHaveLength(1);
    expect(document.body).not.toHaveTextContent("124.77");
    await waitFor(() => expect(address()).toEqual({ series: "BREPUUS", month: MONTH, step: "2025-10", view: "normal" }));
    unmount();
  }
});

test("a visitor on the link button keeps the focus while the replay moves on", async () => {
  await open("?series=BREPUUS&month=2026-03");
  vi.useFakeTimers();
  fireEvent.click(button("Play"));
  button("Copy view link").focus();
  act(() => vi.advanceTimersByTime(2_000));
  expect(reached()).toHaveLength(2);
  expect(button("Copy view link")).toHaveFocus();
});

test("the key names the month's start only where the chart marks it", async () => {
  const late = { ...BRENT, editions: BRENT.editions.filter(e => ["2026-02", "2026-03"].includes(e.edition)) };
  const { unmount } = await open("?series=BREPUUS&month=2026-03", invented({ "BREPUUS.json": late }));
  expect(screen.queryByText("Start of March 2026")).toBeNull();
  unmount();
  await open("?series=BREPUUS&month=2026-03");
  expect(screen.getByText("Start of March 2026")).toBeInTheDocument();
});

test("another month or series starts at the first step, hidden", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-02&reveal=1", invented({ "NGHHUUS.json": { ...BRENT, series: { ...BRENT.series, id: "NGHHUUS" } } }));
  await userEvent.selectOptions(screen.getByLabelText("Month"), "June 2026");
  expect(reached()).toHaveLength(1);
  await userEvent.selectOptions(screen.getByLabelText("Month"), "March 2026");
  expect(reached()).toHaveLength(1);
  expect(address()).toEqual({ series: "BREPUUS", month: MONTH, step: "2025-10", view: "normal" });
  await userEvent.click(button("Next"));
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Henry Hub natural gas spot price");
  await screen.findByRole("heading", { level: 2 });
  await waitFor(() => expect(address()).toEqual({ series: "NGHHUUS", month: MONTH, step: "2025-10", view: "normal" }));
});

test("the steps work from the keyboard, and a button that can do no more keeps the focus", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-03");
  const next = button("Next");
  next.focus();
  await userEvent.keyboard("{Enter}");
  expect(reached()).toHaveLength(5);
  expect(next).toHaveFocus();
  expect(next).toHaveAttribute("aria-disabled", "true");
  await userEvent.keyboard("{Enter}");
  expect(reached()).toHaveLength(5);
  const previous = button("Previous");
  previous.focus();
  for (let i = 0; i < 6; i++) await userEvent.keyboard(" ");
  expect(reached()).toHaveLength(1);
  expect(previous).toHaveFocus();
  expect(previous).toHaveAttribute("aria-disabled", "true");
});

test("play goes one step at a time, pauses, and stops at the last step without revealing", async () => {
  await open("?series=BREPUUS&month=2026-03");
  vi.useFakeTimers();
  const wait = () => act(() => vi.advanceTimersToNextTimer());
  fireEvent.click(button("Play"));
  wait();
  expect(reached()).toHaveLength(2);
  fireEvent.click(button("Pause"));
  act(() => vi.advanceTimersByTime(60_000));
  expect(reached()).toHaveLength(2);
  fireEvent.click(button("Play"));
  for (let i = 0; i < 3; i++) wait();
  expect(reached()).toHaveLength(5);
  act(() => vi.advanceTimersByTime(60_000));
  expect(document.body).not.toHaveTextContent("124.77");
  // Nothing more to play: pressing it starts again from the first step.
  fireEvent.click(button("Play again"));
  expect(reached()).toHaveLength(1);
  // A single step takes over from the play.
  fireEvent.click(button("Next"));
  act(() => vi.advanceTimersByTime(60_000));
  expect(reached()).toHaveLength(2);
});

const investigations = (answer: object) => vi.stubGlobal("fetch", async (url: string) =>
  url === "/api/investigations" ? Response.json(answer) : new Response(null, { status: 404 }));

test("each step opens the Explorer at its edition, and a revision from the step before its investigation", async () => {
  investigations({ available: true });
  await open("?series=BREPUUS&month=2026-03&step=2025-11");
  await screen.findAllByRole("link", { name: /Investigate/ });
  const panel = screen.getByRole("region", { name: "This step" });
  expect(within(panel).getByRole("link", { name: /November 2025 edition in the Forecast Explorer/ }))
    .toHaveAttribute("href", "/forecasts?series=BREPUUS&edition=2025-11&from=2026&to=2026&point=2026-03");
  expect(within(panel).getByRole("link", { name: /Investigate/ }))
    .toHaveAttribute("href", "/forecasts?series=BREPUUS&edition=2025-11&from=2026&to=2026&point=2026-03&overlays=2025-10");
  expect(within(reached()[0]).getByRole("link")).toHaveAttribute("href", expect.stringContaining("edition=2025-10&"));
  await userEvent.click(button("Next"));
  expect(within(panel).queryByRole("link", { name: /Investigate/ })).toBeNull();
});

test.each([
  ["paused", { available: false, message: "Investigations are paused while a data series is not shown on this site." }],
  ["unreachable", null],
])("while investigations are %s, a revision's link offers the comparison it opens, not an investigation", async (_, answer) => {
  if (answer) investigations(answer);
  else vi.stubGlobal("fetch", async () => { throw new TypeError("Failed to fetch"); });
  await open("?series=BREPUUS&month=2026-03&step=2025-11");
  const panel = screen.getByRole("region", { name: "This step" });
  await waitFor(() => expect(within(panel).getByRole("link", { name: "Compare it with the October 2025 edition in the Forecast Explorer" }))
    .toHaveAttribute("href", "/forecasts?series=BREPUUS&edition=2025-11&from=2026&to=2026&point=2026-03&overlays=2025-10"));
  expect(screen.queryByRole("link", { name: /Investigate/ })).toBeNull();
});

const notice = { id: "BREPUUS", label: "Brent crude oil spot price", explorer_series: null, shown: false, download: false, credit: null };

test("a series taken off the site says so and leaves the other to choose", async () => {
  const asked: string[] = [];
  const load: Load = (name) => (asked.push(name), name === "series.json" ? Promise.resolve({ series: [notice] }) : fromFixtures(name));
  history.replaceState(null, "", "/replay?series=BREPUUS&month=2026-03");
  render(<ReplayPage load={load} />);
  expect(await screen.findByText(/Brent crude oil spot price is not shown on this site at present/)).toBeInTheDocument();
  expect(asked).not.toContain("BREPUUS.json");
  expect(screen.queryByRole("alert")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Henry Hub natural gas spot price");
  expect(await screen.findByRole("status", { name: "Current step" })).toBeInTheDocument();
});

test("without a series asked for, the page opens on the one that is shown", async () => {
  await open("", (name) => name === "series.json" ? Promise.resolve({ series: [notice] }) : fromFixtures(name));
  expect(screen.getByLabelText("Series")).toHaveDisplayValue("Henry Hub natural gas spot price");
});

test("a series file that cannot be read leaves the other to choose, and no index says the data is not available", async () => {
  history.replaceState(null, "", "/replay");
  const { unmount } = render(<ReplayPage load={(name) => name === "BREPUUS.json" ? Promise.reject(new Error("500")) : fromFixtures(name)} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Brent crude oil spot price is not available yet.");
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Henry Hub natural gas spot price");
  expect(await screen.findByRole("status", { name: "Current step" })).toBeInTheDocument();
  unmount();
  render(<ReplayPage load={() => Promise.reject(new Error("404"))} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The forecast data is not available yet.");
});

test("a file with no month two editions forecast says there is nothing to replay", async () => {
  const one: ForecastSeriesFile = { ...BRENT, editions: BRENT.editions.slice(0, 1) };
  history.replaceState(null, "", "/replay");
  render(<ReplayPage load={invented({ "BREPUUS.json": one })} />);
  expect(await screen.findByText(/No month of Brent crude oil spot price has been forecast by two editions yet/)).toBeInTheDocument();
});
