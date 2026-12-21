// The fixture files the Explorer pages are built against, read as the forecast file types describe them.
import index from "./fixtures/index.json";
import henryHub from "./fixtures/NGHHUUS.json";
import type { ForecastIndex, ForecastSeriesFile } from "./types";

const files = index as ForecastIndex;
const series = henryHub as ForecastSeriesFile;

describe("forecast fixture files", () => {
  it("list the tracked series and the editions in order", () => {
    expect(files.series.map((s) => s.file)).toEqual([
      "NGHHUUS.json", "BREPUUS.json", "WTIPUUS.json", "TSEOTWH.json", "RTEPGEN_US.json", "NGWGPUS.json", "ELCOTWH.json",
    ]);
    expect(files.editions.map((e) => e.edition)).toEqual(["2026-01", "2026-02", "2026-03", "2026-04"]);
    expect(files.newest_edition).toBe("2026-04");
  });

  it("let an outcome be looked up as a value with its cell", () => {
    const outcome = series.outcomes.find((o) => o.period === "2025-12")!;
    const edition = series.editions.find((e) => e.edition === outcome.latest.edition)!;
    const value = edition.values.find((v) => v.period === outcome.period)!;
    expect(value.value).toBe(outcome.latest.value);
    expect(value.cell).toMatch(/^[A-Z]+8$/);
    expect(outcome.first_reported.edition).toBe("2026-01"); // March's edition corrected December 2025
  });

  it("list each edition's report passages for the series, from that edition's report", () => {
    const january = series.editions.find((e) => e.edition === "2026-01")!;
    expect(january.passages[0]).toEqual({
      ref: "P2213.page-5.1", locator: "PDF p. 5", url: "https://www.eia.gov/outlooks/steo/archives/jan26.pdf",
    });
    expect(new Set(january.passages.map((p) => p.url))).toEqual(new Set([january.report_url]));
  });
});
