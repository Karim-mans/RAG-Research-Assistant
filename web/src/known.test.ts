import { dayName, dollars, monthName } from "./chart/model";
import { figure, unitFormat } from "./forecast/display";
import { finite, known } from "./known";

const bad = [null, undefined, NaN, Infinity, "abc", {}] as unknown as number[];

test("a number or a word is given back as it is, zero and nothing said included", () => {
  expect([finite(0), finite(-1.5), known(0), known(""), known("Henry Hub")]).toEqual([0, -1.5, 0, "", "Henry Hub"]);
});

test.each(bad)("%s is no number, so nothing is written for it", value => {
  for (const write of [finite, dollars, figure, unitFormat("dollars per barrel").format, unitFormat("billion cubic feet").format]) {
    expect(() => write(value)).toThrow();
  }
});

test.each([null, undefined, NaN, {}, []] as unknown as string[])("%s is no word", value => {
  expect(() => known(value)).toThrow();
});

test("a month or a day that is none is not written", () => {
  expect([monthName("2026-01"), monthName("2026-01", "short"), dayName("2026-04-01")]).toEqual(["January 2026", "Jan 2026", "1 April 2026"]);
  for (const time of [null, undefined, "soon", 7, "2026-13"] as unknown as string[]) {
    expect(() => monthName(time)).toThrow();
    expect(() => dayName(time)).toThrow();
  }
});
