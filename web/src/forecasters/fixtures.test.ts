// The invented sample the Compare forecasters page is built against, read as the types describe it. The figures come from
// tests/forecaster_sample.py, which holds the file to the published format.
import file from "./fixtures/forecasters.json";
import type { ForecastersFile } from "./types";

const { prices } = file as ForecastersFile;
const brent = prices.find((p) => p.id === "brent")!;
const editions = (series: string) => brent.forecasters.find((f) => f.series_id === series)!.editions;

describe("the forecasters sample", () => {
  it("counts every forecaster but the IMF", () => {
    expect(brent.forecasters.filter((f) => !f.counted).map((f) => f.series_id)).toEqual(["IMF_WEO_OIL"]);
  });

  it("holds a corrected figure beside its first copy, known only from a later day", () => {
    const april = editions("WB_BRENT").find((e) => e.edition === "2026-04")!;
    const [first, corrected] = april.figures.filter((f) => f.year === "2027");
    expect([first.value, first.available_from]).toEqual([70, april.published_on]);
    expect([corrected.value, corrected.corrected]).toEqual([71, true]);
    expect(corrected.available_from > april.published_on).toBe(true);
  });

  it("has editions that no longer cover a year their forecaster once did", () => {
    const covers = (edition: string) => editions("ECB_SPF_BRENT").find((e) => e.edition === edition)!.figures.map((f) => f.year);
    expect(covers("2025-10")).toContain("2026");
    expect(covers("2026-01")).not.toContain("2026");
  });

  it("has real prices for the finished years only, and one re-issued EIA edition", () => {
    expect(brent.real!.years.map((y) => y.year)).toEqual(["2025", "2026"]);
    expect(editions("BREPUUS").filter((e) => e.reissued)).toHaveLength(1);
  });
});
