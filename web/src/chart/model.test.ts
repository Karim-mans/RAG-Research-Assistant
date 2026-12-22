import { estimates, kind, lines } from "./model";

const points = ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01"].map((month) => ({ month, value: 1, cell: "A1" }));
const months = (list: { month: string }[]) => list.map((p) => p.month);

test("a month already over that the edition does not record is an estimate, with a line between history and forecast", () => {
  const edition = { id: "2026-12", name: "December 2026", lastHistory: "2026-09", points };
  expect(points.map((p) => kind(edition, p.month))).toEqual(["history", "history", "estimate", "estimate", "forecast", "forecast"]);
  expect(months(lines(edition).history)).toEqual(["2026-08", "2026-09"]);
  expect(months(lines(edition).estimate)).toEqual(["2026-09", "2026-10", "2026-11"]);
  expect(months(lines(edition).ahead)).toEqual(["2026-11", "2026-12", "2027-01"]);
});

test("an edition that records every month before its own estimates none", () => {
  const edition = { id: "2026-12", name: "December 2026", lastHistory: "2026-11", points };
  expect(estimates(edition)).toEqual([]);
  expect(lines(edition).estimate).toEqual([]);
  expect(months(lines(edition).ahead)).toEqual(["2026-11", "2026-12", "2027-01"]);
});
