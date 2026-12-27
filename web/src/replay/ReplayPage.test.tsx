import { readFileSync } from "node:fs";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ApprovedEvent, EventsFile } from "../datedEvents";
import type { ForecastSeriesFile } from "../forecast/types";
import { NotPublished, type Load } from "../publication";
// Made-up events in the published format, kept with the tests (the Python tests prove none can reach a public file).
import EVENTS from "./fixtures/invented-events.json";
import { BRENT, INDEX, MONTH } from "./invented";
import { placesOf } from "./ReplayChart";
import { ReplayPage } from "./ReplayPage";

const FILES = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" });
const fromFixtures: Load = (name) => {
  const path = `../forecast/fixtures/${name}`;
  return path in FILES ? Promise.resolve(FILES[path]) : Promise.reject(new NotPublished(name));
};

const invented = (files: Record<string, unknown> = {}): Load => (name) => {
  const all: Record<string, unknown> = { "index.json": INDEX, "BREPUUS.json": BRENT, "events.json": EVENTS, ...files };
  return name in all ? Promise.resolve(all[name]) : Promise.reject(new Error("404"));
};

async function open(search = "", load = invented()) {
  history.replaceState(null, "", "/replay" + search);
  const page = render(<ReplayPage load={load} />);
  await screen.findByRole("heading", { level: 2 });
  // The answer about investigations (below) can still be on its way: it is taken here, not in the middle of the test.
  await act(async () => {});
  return page;
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const step = () => screen.getByRole("status", { name: "Current step" });
const reached = () => within(screen.getByRole("list", { name: "Steps so far" })).getAllByRole("listitem");
// The page writes its address in an effect, which can run a moment after a load-driven render is on the screen.
const address = () => Object.fromEntries(new URLSearchParams(location.search));

const investigations = (answer: object) => vi.stubGlobal("fetch", async (url: string) =>
  url === "/api/investigations" ? Response.json(answer) : new Response(null, { status: 404 }));

// The page asks the API whether investigations can start. Every test answers it here, at once: left to the network, the
// answer came at a moment of its own and updated the page outside the test's control, once even after a fake clock was
// installed, so that Play did not move on.
// Each step is drawn at once here, as for a visitor with reduced motion; the tests of the movement ask for it.
const motion = (reduced: boolean) => vi.stubGlobal("matchMedia", (query: string) => ({ matches: reduced && query.includes("reduce") }));
beforeEach(() => {
  history.replaceState(null, "", "/replay");
  motion(true);
  investigations({ available: true });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

test("opens on Brent for October 2026 at its first step", async () => {
  await open("", fromFixtures);
  expect(screen.getByLabelText("Series")).toHaveDisplayValue("Brent crude oil spot price");
  expect(screen.getByLabelText("Month being forecast")).toHaveDisplayValue("October 2026");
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
const lastPoint = (container: HTMLElement) => Number([...container.querySelectorAll("circle.point")].at(-1)!.getAttribute("cx"));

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
  const points = [...container.querySelectorAll("circle.point")].map(c => Number(c.getAttribute("cx")));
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

test("the page says that the month chosen is the one being forecast", async () => {
  await open("?series=BREPUUS&month=2026-03");
  expect(screen.getByText("Each point is one edition (monthly report) and its forecast for March 2026.")).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("Month being forecast"), "June 2026");
  expect(screen.getByText("Each point is one edition (monthly report) and its forecast for June 2026.")).toBeInTheDocument();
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
  await userEvent.selectOptions(screen.getByLabelText("Month being forecast"), "June 2026");
  expect(reached()).toHaveLength(1);
  await userEvent.selectOptions(screen.getByLabelText("Month being forecast"), "March 2026");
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
  const wait = () => act(() => vi.advanceTimersByTime(1_800));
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

test("a view or events choice changed while the replay plays is kept by the steps after it, and the playing goes on", async () => {
  await open("?series=BREPUUS&month=2026-03");
  vi.useFakeTimers();
  fireEvent.click(button("Play"));
  act(() => vi.advanceTimersByTime(300)); // part of the way to the next step
  fireEvent.change(screen.getByRole("combobox", { name: "Events" }), { target: { value: "major" } });
  act(() => vi.advanceTimersByTime(1_800));
  expect(reached()).toHaveLength(2);
  expect(address()).toMatchObject({ step: "2025-11", view: "normal", events: "major" });
  act(() => vi.advanceTimersByTime(1_000));
  fireEvent.change(screen.getByLabelText("View"), { target: { value: "looking-back" } });
  act(() => vi.advanceTimersByTime(1_800));
  expect(reached()).toHaveLength(3);
  expect(address()).toMatchObject({ view: "looking-back", events: "major" });
  act(() => vi.advanceTimersByTime(1_800));
  expect(reached()).toHaveLength(4);
  expect(address()).toMatchObject({ view: "looking-back", events: "major" });
});

const lineEnd = (container: HTMLElement) =>
  container.querySelector("path.forecast")!.getAttribute("d")!.split("L").at(-1)!.replace("M", "").split(",").map(Number);
const ring = (container: HTMLElement) => {
  const last = [...container.querySelectorAll("circle.point")].at(-1)!;
  return [Number(last.getAttribute("cx")), Number(last.getAttribute("cy"))];
};
const resting = (container: HTMLElement) =>
  lineEnd(container).forEach((place, i) => expect(place).toBeCloseTo(ring(container)[i], 2));
const figures = (container: HTMLElement) => [...container.querySelectorAll("text.edition-label.current")].map(t => t.textContent);
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

test("while the replay plays the line never rests, and a step's point, figure and words come when the line gets there", async () => {
  motion(false);
  const { container } = await open("?series=BREPUUS&month=2026-03");
  vi.useFakeTimers();
  fireEvent.click(button("Play"));
  const ends = [lineEnd(container)[0]];
  for (let i = 1; i <= 35; i++) {
    pass(100);
    ends.push(lineEnd(container)[0]);
    const there = i < 18 ? 1 : 2;
    expect(reached(), `after ${i * 100} ms`).toHaveLength(there);
    expect(container.querySelectorAll("circle.point")).toHaveLength(there);
    expect(figures(container)).toEqual([there === 1 ? "$60.11" : "$65.22"]);
    // On its way the line tells of the next step by its shape alone.
    expect(container.innerHTML).not.toContain(there === 1 ? "65.22" : "53.33");
  }
  for (let i = 1; i < ends.length; i++) expect(ends[i], `after ${i * 100} ms`).toBeGreaterThan(ends[i - 1]);
});

test("a press of Next sends the line to the step, a second one hurries it on, and one step back draws it in again", async () => {
  motion(false);
  const { container } = await open("?series=BREPUUS&month=2026-03");
  vi.useFakeTimers();
  fireEvent.click(button("Next"));
  pass(300);
  expect(reached()).toHaveLength(1);
  fireEvent.click(button("Next"));
  expect(reached()).toHaveLength(2);
  pass(700);
  expect(reached()).toHaveLength(3);
  resting(container);
  fireEvent.click(button("Previous"));
  pass(200);
  expect(reached()).toHaveLength(2);
  expect(lineEnd(container)[0]).toBeGreaterThan(ring(container)[0]);
  expect(container.innerHTML).not.toContain("53.33");
  pass(700);
  resting(container);
});

test("a paused line goes on to the step it was near and rests there", async () => {
  motion(false);
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2026-01");
  vi.useFakeTimers();
  fireEvent.click(button("Play"));
  pass(1_000);
  expect(lineEnd(container)[0]).toBeGreaterThan(ring(container)[0]);
  fireEvent.click(button("Pause"));
  pass(700);
  expect(reached()).toHaveLength(4);
  pass(10_000);
  expect(reached()).toHaveLength(4);
  resting(container);
  expect(container.querySelector(".replay-tip")).toBeNull();
});

const popup = (container: HTMLElement) => [...container.querySelectorAll(".tooltip text")].map(t => t.textContent);
const card = (container: HTMLElement) => [...container.querySelectorAll(".event-card p")].map(p => p.textContent);
const chart = (container: HTMLElement) => container.querySelector(".replay-player svg[role=group]")!;
// jsdom has no layout: the chart is 720 px wide with its corner at 0, 0, its plot 44 px in and 64 px down.
const place = (left: number, up: number) => ({ clientX: 44 + left, clientY: 64 + up });

test("pointing at the plot shows the nearest point's price, change, edition and events since the one before, and a press keeps it until the next step", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2026-01");
  expect(popup(container)).toEqual([]);
  const [left, up] = ring(container);
  fireEvent.pointerMove(chart(container), place(left + 3, up + 3));
  expect(popup(container)).toEqual(["$53.33, down $11.89", "January 2026 edition", "Released 13 January 2026",
    "Since the November 2025 edition:", "Invented refinery upkeep"]);
  fireEvent.pointerMove(chart(container), place(5, 200));
  expect(popup(container)).toEqual(["$60.11", "October 2025 edition", "Released 7 October 2025"]);
  fireEvent.pointerLeave(chart(container));
  expect(popup(container)).toEqual([]);
  fireEvent.click(chart(container), place(5, 200));
  expect(popup(container)).toEqual(["$60.11", "October 2025 edition", "Released 7 October 2025"]);
  await userEvent.click(button("Next"));
  expect(popup(container)).toEqual([]);
});

test("pointing at an event's marker or its dotted line names it on the chart, and a press keeps it open with its source", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2026-03");
  const marker = screen.getByRole("button", { name: /Invented strait closure/ });
  const [left, up] = ["cx", "cy"].map(name => Number(marker.querySelector(".event-ring")!.getAttribute(name)));
  for (const over of [place(left + 4, up), place(left + 2, 200)]) {
    fireEvent.pointerMove(chart(container), over);
    expect(card(container)).toEqual(["Invented strait closure", "Major event 2 March 2026", `“${event("inv-strait").quote}”`]);
    expect(screen.queryByRole("region", { name: "Chosen event" })).toBeNull();
    fireEvent.pointerLeave(chart(container));
  }
  fireEvent.click(marker);
  expect(card(container)[0]).toBe("Invented strait closure");
  expect(screen.getByRole("region", { name: "Chosen event" })).toBeInTheDocument();
});

test("looking back, an event's pop-up says that it was not known at the step", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2025-11&view=looking-back");
  fireEvent.click(screen.getByRole("button", { name: /Invented strait closure/ }));
  expect(card(container)[2]).toBe("Not known at this step");
});

test("a price's pop-up stands beside its point at every step, wherever the line runs", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2026-02");
  for (const point of container.querySelectorAll("circle.point")) {
    const [left, up] = ["cx", "cy"].map(name => Number(point.getAttribute(name)));
    fireEvent.pointerMove(chart(container), place(left, up));
    const [x, y] = container.querySelector(".tooltip")!.getAttribute("transform")!.match(/-?[\d.]+/g)!.map(Number);
    const [width, height] = ["width", "height"].map(name => Number(container.querySelector(".tooltip rect")!.getAttribute(name)));
    const away = Math.hypot(Math.max(x - left, 0, left - x - width), Math.max(y - up, 0, up - y - height));
    expect(away, point.getAttribute("aria-label")!).toBeGreaterThan(6);
    expect(away, point.getAttribute("aria-label")!).toBeLessThan(16);
  }
});

test("the points are one keyboard stop, and the arrow keys move between them", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2026-01");
  const points = [...container.querySelectorAll<SVGCircleElement>("circle.point")];
  expect(points.map(p => p.getAttribute("tabindex"))).toEqual(["-1", "-1", "0"]);
  act(() => points[2].focus());
  await userEvent.keyboard("{ArrowLeft}");
  expect(points[1]).toHaveFocus();
  expect(points[1]).toHaveAccessibleName("November 2025 edition: $65.22, forecast");
});

test("the value axis slides to its new range, and with reduced motion everything stands at once", async () => {
  for (const reduced of [false, true]) {
    motion(reduced);
    const { container, unmount } = await open("?series=BREPUUS&month=2026-03&step=2026-01");
    const january = () => Number(container.querySelectorAll("circle.point")[2].getAttribute("cy"));
    const before = january();
    vi.useFakeTimers();
    fireEvent.click(button("Next"));
    pass(250);
    const during = january();
    pass(1_000);
    expect(january()).toBeGreaterThan(before);
    if (reduced) expect(during).toBe(january());
    else {
      expect(during).toBeGreaterThan(before);
      expect(during).toBeLessThan(january());
    }
    resting(container);
    vi.useRealTimers();
    unmount();
  }
});

test("another series chosen while the replay plays stays chosen, at its first step", async () => {
  await open("?series=BREPUUS&month=2026-03", invented({ "NGHHUUS.json": { ...BRENT, series: { ...BRENT.series, id: "NGHHUUS" } } }));
  vi.useFakeTimers();
  fireEvent.click(button("Play"));
  act(() => vi.advanceTimersByTime(1_800));
  fireEvent.change(screen.getByLabelText("Series"), { target: { value: "NGHHUUS" } });
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(address()).toMatchObject({ series: "NGHHUUS", step: "2025-10" });
  expect(reached()).toHaveLength(1);
});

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
  await waitFor(() => expect(within(panel).getByRole("link", { name: "Compare it with the October 2025 edition" }))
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

// The invented events of Brent, by the step from which the normal view may show them (the steps come out on 7 October
// 2025, 6 November 2025, 13 January 2026, 10 March 2026 and, re-issued, 20 April 2026); null for never. The edited one is
// dated 8 January 2026, but its sentence is only in a copy first seen on 15 March 2026, of unknown availability.
const FROM: Record<string, number | null> = {
  "inv-before": 0, "inv-quota": 1, "inv-upkeep": 2, "inv-strait": 3, "inv-reissue": 4, "inv-edited": null, "inv-later": null,
  "inv-gas": null,
};
const event = (id: string) => (EVENTS as EventsFile).events.find(e => e.id === id)!;
const eventList = () => screen.getByRole("region", { name: /^Dated events/ });
const eventItems = () => within(screen.getByRole("list", { name: "Events shown" })).getAllByRole("listitem");
const eventNames = () => eventItems().map(item => item.querySelector("strong")!.textContent);
const markers = (container: HTMLElement) => [...container.querySelectorAll("svg[role=group] .event-marker")];

test("at every step of the normal view no event first available later is on the page, in any text, label, count or marker", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03");
  for (let at = 0; at < 5; at++) {
    const everything = container.innerHTML + document.title;
    for (const [id, from] of Object.entries(FROM)) {
      const { label, quote } = event(id);
      const due = from !== null && from <= at;
      expect(everything.includes(label), `${id} at step ${at}`).toBe(due);
      expect(everything.includes(quote!), `${id}'s quote at step ${at}`).toBe(due);
    }
    // No count, and the pipeline fire before the first step has no place on the axis: the list gives it.
    expect(everything).not.toMatch(/\d+ (dated )?events?\b/i);
    expect(markers(container)).toHaveLength(Object.values(FROM).filter(from => from !== null && from >= 1 && from <= at).length);
    expect(everything).not.toMatch(/looking back adds|published later|few dated events/i);
    if (at < 4) await userEvent.click(button("Next"));
  }
});

test("looking back adds what was published later, marked with its day, and keeps the steps and the outcome hidden", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2025-11&view=looking-back");
  expect(reached()).toHaveLength(2);
  const list = eventList();
  expect(list).toHaveAccessibleName("Dated events, looking back");
  const items = eventItems();
  expect(eventNames()).toEqual(
    ["Invented pipeline fire", "Invented quota cut", "Invented refinery upkeep", "Invented tanker seizure", "Invented strait closure",
      "Invented export ban", "Invented ceasefire"]);
  expect(items[0]).not.toHaveTextContent(/Published later|Not known/);
  expect(items[2]).toHaveTextContent("Published later, on 5 December 2025.");
  expect(items[6]).toHaveTextContent("Published later, on 2 May 2026.");
  // A document edited later, with the event only in the edited copy: never known at the time.
  expect(items[3]).toHaveTextContent("Not known at the time: its availability is unknown. Published 8 January 2026.");
  expect(items[3]).toHaveTextContent("Availability unknown");
  expect(list).toHaveTextContent("Few dated events have been approved for this series so far.");
  expect(container.querySelectorAll(".event-mark.later").length).toBeGreaterThan(0);
  expect(document.body).not.toHaveTextContent("124.77");
  await waitFor(() => expect(address()).toMatchObject({ step: "2025-11", view: "looking-back" }));
  // Back to the normal view, the later ones go.
  await userEvent.selectOptions(within(list).getByLabelText("View"), "As known at this step");
  expect(eventItems()).toHaveLength(2);
  expect(document.body).not.toHaveTextContent(/Invented ceasefire|Invented tanker seizure/);
  expect(address()).toMatchObject({ view: "normal" });
});

test("the selector shows every event unless asked for major ones only, and its choice is in the address", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-01");
  expect(within(eventList()).getByLabelText("Events")).toHaveDisplayValue("All events");
  expect(within(within(eventList()).getByLabelText("Events")).getAllByRole("option").map(o => o.textContent))
    .toEqual(["Major only", "All events"]);
  expect(eventNames()).toEqual(["Invented pipeline fire", "Invented quota cut", "Invented refinery upkeep"]);
  await userEvent.selectOptions(within(eventList()).getByLabelText("Events"), "Major only");
  expect(eventNames()).toEqual(["Invented pipeline fire"]);
  // Moving on keeps the choice.
  await userEvent.click(button("Next"));
  expect(address()).toMatchObject({ step: "2026-03", events: "major" });
});

test("no major event says so without telling of later ones", async () => {
  await open("?series=BREPUUS&month=2026-03&events=major", invented({ "events.json": { ...EVENTS, events: [event("inv-strait")] } }));
  expect(eventList()).toHaveTextContent("No major dated event had been reported by this step.");
  expect(markers(document.body)).toHaveLength(0);
});

test("each event shows whether it is major, its availability in words, EIA's sentence and its document", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2025-11");
  const [fire, quota] = eventItems();
  expect(fire).toHaveTextContent("Invented pipeline fire, 14 September 2025. Major.");
  expect(fire).toHaveTextContent("Availability estimated: the archive’s copy was collected on 19 November 2026, later than its date");
  expect(quota).toHaveTextContent("Availability confirmed: the archive held this copy when it was published.");
  expect(quota).toHaveTextContent(`“${event("inv-quota").quote}”`);
  expect(quota).toHaveTextContent("Invented article 2, published 28 October 2025.");
  expect(within(quota).getByRole("link", { name: "Read it at the EIA" })).toHaveAttribute("href", event("inv-quota").url);
  expect(quota).toHaveTextContent("Invented quota cut, 20 October 2025.");
  expect(eventList()).not.toHaveTextContent(/significant/i);
  // By shape as well as colour: a diamond for a major one, a circle for any other.
  expect(fire.querySelector("polygon.event-mark.major")).not.toBeNull();
  expect(quota.querySelector("circle.event-mark")).not.toBeNull();
  expect(screen.getByRole("button", { name: "Event, 20 October 2025: Invented quota cut" })).toBeInTheDocument();
  expect(eventList()).toHaveTextContent("timing alone is not a cause");
  expect(eventList()).toHaveTextContent("collected later, often long after it was published");
});

test("a marker pressed keeps its event's card open, and the replay's buttons, a press elsewhere or Close take it away", async () => {
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2026-03");
  const chosen = () => screen.queryByRole("region", { name: "Chosen event" });
  expect(chosen()).toBeNull();
  const strait = screen.getByRole("button", { name: /Invented strait closure/ });
  await userEvent.click(strait);
  expect(strait).toHaveAttribute("aria-pressed", "true");
  expect(chosen()).toHaveTextContent("Invented strait closureMajor event 2 March 2026");
  expect(chosen()).toHaveTextContent(event("inv-strait").quote!);
  expect(within(chosen()!).getByRole("link", { name: "EIA" })).toHaveAttribute("href", event("inv-strait").url);
  await userEvent.click(within(chosen()!).getByRole("button", { name: "Close" }));
  expect(chosen()).toBeNull();
  await userEvent.click(strait);
  fireEvent.click(chart(container), place(5, 200));
  expect(chosen()).toBeNull();
  await userEvent.click(strait);
  await userEvent.click(button("Previous"));
  expect(chosen()).toBeNull();
  expect(document.body).not.toHaveTextContent("Invented strait closure");
  await userEvent.click(button("Next"));
  expect(chosen()).toBeNull();
});

test("the arrow keys move between markers, Enter opens a card and goes to it, and Escape comes back", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-03");
  const strait = screen.getByRole("button", { name: /Invented strait closure/ });
  act(() => strait.focus());
  await userEvent.keyboard("{Home}");
  const quota = screen.getByRole("button", { name: /Invented quota cut/ });
  expect(quota).toHaveFocus();
  expect(quota).toHaveAttribute("aria-pressed", "false");
  await userEvent.keyboard("{Enter}");
  expect(screen.getByRole("region", { name: "Chosen event" })).toHaveFocus();
  // One stop for the tab key, however many markers there are.
  expect(markers(document.body).filter(each => each.getAttribute("tabindex") === "0")).toEqual([quota]);
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("region", { name: "Chosen event" })).toBeNull();
  expect(quota).toHaveFocus();
});

test("a major event's name shows for a moment as the replay plays to it, and pressing a marker lets the replay rest", async () => {
  motion(false);
  const { container } = await open("?series=BREPUUS&month=2026-03&step=2025-11");
  const naming = () => container.querySelector(".event-naming")?.textContent;
  vi.useFakeTimers();
  fireEvent.click(button("Play"));
  pass(1_800); // January: the refinery's upkeep is no major event
  expect(reached()).toHaveLength(3);
  expect(naming()).toBeUndefined();
  pass(1_800);
  expect(naming()).toBe("Invented strait closure");
  fireEvent.click(screen.getByRole("button", { name: /Invented quota cut/ }));
  expect(naming()).toBeUndefined();
  pass(10_000);
  expect(button("Play again")).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Chosen event" })).toHaveTextContent("Invented quota cut");
});

test("markers close in time stand in rows apart, and the chart keeps its height as they come", async () => {
  const near = (EVENTS as EventsFile).events.filter(e => e.id === "inv-quota").flatMap(e => [1, 2].map(n => ({ ...e, id: `near-${n}`, label: `Near ${n}` })));
  const { container } = await open("?series=BREPUUS&month=2026-03", invented({ "events.json": { ...EVENTS, events: near } }));
  const height = () => container.querySelector("svg[role=group]")!.getAttribute("height");
  const before = height();
  await userEvent.click(button("Next"));
  const [one, two] = markers(container).map(each => each.querySelector("circle")!.getAttribute("cy"));
  expect(one).not.toBe(two);
  expect(height()).toBe(before);
});

test("no approved event's marker covers another or leaves the chart, whatever month and width", () => {
  const { approved } = JSON.parse(readFileSync("../scripts/dated_events/reviewed.json", "utf-8")) as { approved: ApprovedEvent[] };
  for (const series of ["BREPUUS", "NGHHUUS"]) {
    const days = approved.filter(e => e.commodities.includes(series)).map(e => Date.parse(e.day)).sort((a, b) => a - b);
    for (const [width, rows] of [[250, 4], [330, 4], [459, 4], [460, 3], [1000, 3]]) {
      for (let first = 0; first < 30; first++) for (let months = 2; months < 36; months++) {
        const [from, to] = [Date.UTC(2024, first, 8), Date.UTC(2024, first + months, 28)];
        const lefts = days.filter(day => day >= from && day <= to).map(day => (day - from) / (to - from) * width);
        const places = placesOf(lefts, rows, width + 4);
        const where = `${series} ${width} ${first} ${months}`;
        places.forEach((place, i) => {
          expect(places.some((other, j) => j > i && other.row === place.row && Math.abs(other.left - place.left) < 19.99), where).toBe(false);
          expect(place.left >= 0 && place.left <= width + 4 && Math.abs(place.left - lefts[i]) < 20, where).toBe(true);
        });
      }
    }
  }
});

test("an event is a reason for a change only with EIA's sentence saying so, shown beside the step", async () => {
  await open("?series=BREPUUS&month=2026-03&step=2026-01");
  expect(document.body).not.toHaveTextContent(/as a reason for this edition/);
  await userEvent.click(button("Next"));
  const reason = "EIA gave Invented strait closure as a reason for this edition’s change: “We raised our invented Brent forecast mainly because the invented strait closed.”";
  expect(screen.getByRole("region", { name: "This step" })).toHaveTextContent(reason);
  expect(within(screen.getByRole("region", { name: "This step" })).getByRole("link", { name: "Read it in the March 2026 report" }))
    .toHaveAttribute("href", "https://example.org/invented/report-2026-03#page=5");
  await userEvent.click(button("Next"));
  // The re-issue has no reason; the March step in the list keeps its own.
  expect(screen.getByRole("region", { name: "This step" })).not.toHaveTextContent(/as a reason for this edition/);
  expect(reached()[3]).toHaveTextContent(reason);
  // Other events near a change are only placed in time.
  expect(document.body.textContent!.match(/as a reason for this edition/g)).toHaveLength(1);
});

test("while EIA's words may not be quoted an event keeps its label and day but not the sentence or a reason", async () => {
  const withheld = { ...EVENTS, withheld: ["EIA"], events: EVENTS.events.map(e => ({ ...e, quote: null, title: null, reasons: [] })) };
  await open("?series=BREPUUS&month=2026-03&step=2026-03", invented({ "events.json": withheld }));
  expect(eventList()).toHaveTextContent("Invented strait closure");
  expect(eventList()).toHaveTextContent("The EIA’s sentence is not shown on this site at present.");
  expect(document.body).not.toHaveTextContent(/strait closed to tankers|as a reason for this edition/);
});

test("without an events file the replay still works and says why there are none", async () => {
  const { unmount } = await open("?series=BREPUUS&month=2026-03",
    (name) => name === "events.json" ? Promise.reject(new NotPublished(name)) : invented()(name));
  expect(eventList()).toHaveTextContent("No dated events are published yet.");
  expect(step()).toHaveTextContent("October 2025 edition");
  unmount();
  await open("?series=BREPUUS&month=2026-03", invented({ "events.json": { format: "something-else/9" } }));
  expect(eventList()).toHaveTextContent("The dated events could not be read.");
});

test("an event of another series is not on this one's replay", async () => {
  const gas = { ...BRENT, series: { ...BRENT.series, id: "NGHHUUS", label: "Henry Hub natural gas spot price" } };
  await open("?series=NGHHUUS&month=2026-03&step=2025-11", invented({ "NGHHUUS.json": gas }));
  expect(eventNames()).toEqual(["Invented storage leak"]);
});
