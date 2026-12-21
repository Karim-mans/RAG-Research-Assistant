import fixture from "../forecast/fixtures/BREPUUS.json";
import type { ForecastSeriesFile } from "../forecast/types";
import { BRENT, INDEX, MONTH } from "./invented";
import { readReplay, replayMonths, replayPath, replaySteps, resolveReplay } from "./replay";

const steps = () => replaySteps(BRENT, INDEX.editions, MONTH);

test("the steps are the editions that forecast the month, in the order they came out", () => {
  expect(steps().map(s => [s.edition.edition, s.edition.released_on, s.value.value])).toEqual([
    ["2025-10", "2025-10-07", 60.11], ["2025-11", "2025-11-06", 65.22], ["2026-01", "2026-01-13", 53.33],
    ["2026-03", "2026-03-10", 90.55], ["2026-02", "2026-04-20", 71.44],
  ]);
});

test("two editions released on one day follow their own months", () => {
  const same = { ...BRENT, editions: BRENT.editions.map(e => e.edition === "2025-10" ? { ...e, released_on: "2025-11-06" } : e).reverse() };
  expect(replaySteps(same, [], MONTH).slice(0, 2).map(s => s.edition.edition)).toEqual(["2025-10", "2025-11"]);
});

test("a step's move is from the step before it, and names the editions between them that lack the month", () => {
  expect(steps().map(s => s.move && Number(s.move.toFixed(2)))).toEqual([null, 5.11, -11.89, 37.22, -19.11]);
  // April is between the last two and records the month: that is not said, since it would tell of an outcome.
  expect(steps().map(s => s.skipped)).toEqual([[], [], ["2025-12"], [], []]);
});

test("an edition whose workbook lacks the whole series is named as one between too", () => {
  const without = { ...BRENT, editions: BRENT.editions.filter(e => e.edition !== "2025-12") };
  expect(replaySteps(without, INDEX.editions, MONTH)[2].skipped).toEqual(["2025-12"]);
});

test("a re-issue is known by the file's mark, or by its release month in a file without marks", () => {
  expect(steps().map(s => s.reissued)).toEqual([false, false, false, false, true]);
  const marked = { ...BRENT, editions: BRENT.editions.map(e => e.edition === "2025-11" ? { ...e, reissued: true as const } : e) };
  expect(replaySteps(marked, INDEX.editions, MONTH)[1].reissued).toBe(true);
});

test("an investigation is offered only for a revision from exactly the step before", () => {
  // January to February is a revision in the file, but March's edition came out between them.
  expect(steps().map(s => s.investigable)).toEqual([false, true, false, false, false]);
});

test("a month can be replayed once two editions forecast it", () => {
  expect(replayMonths(BRENT)).toEqual(["2026-03", "2026-06"]);
  expect(replayMonths(fixture as unknown as ForecastSeriesFile).slice(0, 2)).toEqual(["2026-02", "2026-03"]);
});

const resolve = (search: string, file = BRENT) => resolveReplay(readReplay(search), file, INDEX.editions);

test("an address opens its month and step, and reveals only when it says so at the last step", () => {
  expect(resolve("?month=2026-03&step=2026-01")).toMatchObject({ month: MONTH, at: 2, revealed: false });
  expect(resolve("?month=2026-03&step=2026-02")).toMatchObject({ at: 4, revealed: false });
  expect(resolve("?month=2026-03&step=2026-02&reveal=1")).toMatchObject({ at: 4, revealed: true });
  expect(resolve("?month=2026-03&step=2026-01&reveal=1")).toMatchObject({ at: 2, revealed: false });
  expect(resolve("?month=2026-03&step=2026-02&view=unknown")).toMatchObject({ at: 4, revealed: false });
});

test("an address that names no such step or month falls back to the first step and a month that can be replayed", () => {
  for (const step of ["2026-04", "2025-12", "nonsense"]) {
    expect(resolve(`?month=2026-03&step=${step}&reveal=1`)).toMatchObject({ month: MONTH, at: 0, revealed: false });
  }
  // October 2026 is not in the file: June is forecast by all eight editions.
  expect(resolve("?month=1999-01")).toMatchObject({ month: "2026-06", at: 0 });
  expect(resolveReplay(readReplay(""), fixture as unknown as ForecastSeriesFile, [])).toMatchObject({ month: "2026-10", at: 0 });
});

test("with as many steps for several months the latest is chosen, and a file with none has no replay", () => {
  const two = (period: string) => ({ period, value: 1, cell: "A1" });
  const tied = { ...BRENT, editions: BRENT.editions.map(e => ({ ...e, values: [two("2026-06"), two("2026-07")] })) };
  expect(resolve("", tied)?.month).toBe("2026-07");
  expect(resolve("", { ...BRENT, editions: BRENT.editions.slice(0, 1) })).toBeNull();
});

test("the address of a place in the replay is read back as the same place", () => {
  const path = replayPath({ series: "BREPUUS", month: MONTH, step: "2026-02", revealed: true });
  expect(path).toBe("/replay?series=BREPUUS&month=2026-03&step=2026-02&view=normal&reveal=1");
  const normal = { lookingBack: false, visibility: "major_and_significant" };
  expect(readReplay(path.split("?")[1])).toEqual({ series: "BREPUUS", month: MONTH, step: "2026-02", revealed: true, ...normal });
  expect(replayPath({ series: "NGHHUUS" })).toBe("/replay?series=NGHHUUS");
});

test("the view and the events chosen are in the address, so a shared link shows the same events", () => {
  const place = { series: "BREPUUS", month: MONTH, step: "2026-01", revealed: false, lookingBack: true, visibility: "all" as const };
  const path = replayPath(place);
  expect(path).toBe("/replay?series=BREPUUS&month=2026-03&step=2026-01&view=looking-back&events=all");
  expect(readReplay(path.split("?")[1])).toEqual(place);
  // An unknown view is the normal one, and an unknown choice of events the default.
  expect(readReplay("?view=hindsight&events=everything")).toMatchObject({ lookingBack: false, visibility: "major_and_significant" });
});
