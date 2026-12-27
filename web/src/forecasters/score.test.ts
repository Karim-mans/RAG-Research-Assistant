// How far off each forecaster was, worked out from forecasters.json, on made-up forecasters.
import { scoresFor } from "./score";
import type { Forecaster, ForecasterEdition, ForecasterFigure, ForecasterPrice } from "./types";

const figure = (year: string, value: number, available_from: string, extra: Partial<ForecasterFigure> = {}): ForecasterFigure =>
  ({ year, value, locator: "A1", available_from, ...extra });
const edition = (published_on: string, figures: ForecasterFigure[]): ForecasterEdition =>
  ({ edition: published_on.slice(0, 7), name: `Edition of ${published_on}`, published_on, url: `https://example.org/${published_on}`, figures });
const forecaster = (series_id: string, editions: ForecasterEdition[], counted = true): Forecaster =>
  ({ series_id, name: series_id, publication: `${series_id} Outlook`, counted, note: null, read_on: null, editions });
const REAL_2030 = { year: "2030", value: 80, edition: "2031-04", published_on: "2031-04-09", url: "https://example.org/real" };
const price = (forecasters: Forecaster[], real: ForecasterPrice["real"] = { series_id: "BREPUUS", years: [REAL_2030] }): ForecasterPrice =>
  ({ id: "brent", label: "Brent crude oil", unit: "dollars per barrel", real, forecasters });

test("a counted forecaster is scored on its last figure published before the year, against the real average", () => {
  const scoring = scoresFor(price([forecaster("ALPHA", [
    edition("2029-06-01", [figure("2030", 70, "2029-06-01")]),
    edition("2029-12-01", [figure("2030", 90, "2029-12-01")]),
  ])]), "2030");
  expect(scoring.kind).toBe("scored");
  if (scoring.kind !== "scored") return;
  expect(scoring.real).toEqual(REAL_2030);
  expect(scoring.scores).toHaveLength(1);
  const [score] = scoring.scores;
  expect(score.forecaster.series_id).toBe("ALPHA");
  expect(score.edition.published_on).toBe("2029-12-01");
  expect([score.day, score.value, score.difference, score.percent]).toEqual(["2029-12-01", 90, 10, 12.5]);
});

test("a forecaster that is not counted is never scored, but is named as left out", () => {
  const scoring = scoresFor(price([
    forecaster("ALPHA", [edition("2029-10-01", [figure("2030", 70, "2029-10-01")])]),
    forecaster("MIXED", [edition("2029-10-02", [figure("2030", 79, "2029-10-02")])], false),
  ]), "2030");
  if (scoring.kind !== "scored") throw new Error(scoring.kind);
  expect(scoring.scores.map((s) => s.forecaster.series_id)).toEqual(["ALPHA"]);
  expect(scoring.leftOut.map((f) => f.series_id)).toEqual(["MIXED"]);
});

test("a figure made during the year is never used, and one with only such figures is named as not scored", () => {
  const scoring = scoresFor(price([
    forecaster("ALPHA", [
      edition("2029-12-01", [figure("2030", 70, "2029-12-01")]),
      edition("2030-01-09", [figure("2030", 81, "2030-01-09")]),
    ]),
    forecaster("LATE", [edition("2030-01-01", [figure("2030", 80, "2030-01-01")])]),
    forecaster("SILENT", [edition("2029-12-01", [figure("2031", 75, "2029-12-01")])]),
  ]), "2030");
  if (scoring.kind !== "scored") throw new Error(scoring.kind);
  expect(scoring.scores.map((s) => [s.forecaster.series_id, s.value, s.difference])).toEqual([["ALPHA", 70, -10]]);
  // One with no figure for the year at all is named as missing elsewhere on the page, not here.
  expect(scoring.notBefore.map((f) => f.series_id)).toEqual(["LATE"]);
});

test("a corrected copy counts from the day it was collected: after 1 January the first copy is scored, before it the correction", () => {
  const late = scoresFor(price([forecaster("ALPHA", [edition("2029-10-01", [
    figure("2030", 70, "2029-10-01"), figure("2030", 72, "2030-01-05", { corrected: true }),
  ])])]), "2030");
  if (late.kind !== "scored") throw new Error(late.kind);
  expect(late.scores.map((s) => [s.value, s.day, s.corrected])).toEqual([[70, "2029-10-01", false]]);

  const early = scoresFor(price([forecaster("ALPHA", [edition("2029-10-01", [
    figure("2030", 70, "2029-10-01"), figure("2030", 72, "2029-11-05", { corrected: true }),
  ])])]), "2030");
  if (early.kind !== "scored") throw new Error(early.kind);
  expect(early.scores.map((s) => [s.value, s.day, s.corrected, s.edition.published_on])).toEqual([[72, "2029-11-05", true, "2029-10-01"]]);
});

test("a year EIA has not recorded in full has no real price and no scores", () => {
  const alpha = forecaster("ALPHA", [edition("2030-10-01", [figure("2031", 70, "2030-10-01")])]);
  expect(scoresFor(price([alpha]), "2031")).toEqual({ kind: "unfinished" });
});

test("with EIA's series off, the file has no real price, so nobody is scored", () => {
  const alpha = forecaster("ALPHA", [edition("2029-10-01", [figure("2030", 70, "2029-10-01")])]);
  expect(scoresFor(price([alpha], null), "2030")).toEqual({ kind: "no-real" });
});
