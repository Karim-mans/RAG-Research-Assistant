import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { monthName } from "../chart/model";
import { ForecastExplorerPage } from "./ForecastExplorerPage";
import type { ForecastSeriesFile } from "./types";

// The fixture files, served by name as the site serves the real ones (made-up values: docs/forecast-files.md).
const FILES = import.meta.glob("./fixtures/*.json", { eager: true, import: "default" });
const fromFixtures = (name: string) => Promise.resolve(FILES[`./fixtures/${name}`]);

function chart() {
  return screen.findByRole("group", { name: /edition, / });
}

test("opens on Henry Hub's newest edition, with history and forecast told apart, and says what the data is", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  expect(await chart()).toHaveAccessibleName("April 2026 edition, Henry Hub natural gas spot price, dollars per million Btu");
  expect(screen.getByRole("button", { name: "March 2026: $3.87, history" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "April 2026: $3.62, forecast" })).toBeInTheDocument();
  expect(screen.getByLabelText("Series")).toHaveDisplayValue("Henry Hub natural gas spot price");
  expect(screen.getByText(/Newest data from the April 2026 edition \(released 7 April 2026\)/)).toBeInTheDocument();
});

test("choosing another series loads its file and shows its values in its own unit", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Working natural gas in storage, end of month");
  expect(await screen.findByRole("group", { name: /Working natural gas in storage, end of month, billion cubic feet/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "April 2026: 2,917 Bcf, forecast" })).toBeInTheDocument();
});

test("other editions' forecasts can be drawn behind the newest and taken away again", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.queryByRole("img", { name: /^Forecast of the / })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText("Compare with other editions"));
  await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "March 2026" }));
  expect(screen.getAllByRole("img", { name: /^Forecast of the / }).map((line) => line.getAttribute("aria-label"))).toEqual([
    "Forecast of the January 2026 edition", "Forecast of the March 2026 edition",
  ]);
  // The newest edition is the one in focus, so it is not offered.
  expect(screen.queryByRole("checkbox", { name: "April 2026" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
  expect(screen.getAllByRole("img", { name: /^Forecast of the / })).toHaveLength(1);
});

test("the time range narrows the chart to the years chosen", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.getByRole("button", { name: /^January 2025: / })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^December 2027: / })).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("From"), "2026");
  await userEvent.selectOptions(screen.getByLabelText("To"), "2026");
  expect(screen.queryByRole("button", { name: /^December 2025: / })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "January 2026: $4.14, history" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^December 2026: / })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^January 2027: / })).not.toBeInTheDocument();
  // A range cannot end before it starts.
  expect(screen.getByLabelText("To")).not.toHaveTextContent("2025");
});

test("tapping a point shows its value, month and edition", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: "April 2026: $3.62, forecast" }));
  expect(screen.getByText("Apr 2026: $3.62, forecast in Apr 2026 edition")).toBeInTheDocument();
});

test("reads only the index and the chosen series' file", async () => {
  const read: string[] = [];
  render(<ForecastExplorerPage load={(name) => (read.push(name), fromFixtures(name))} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Brent crude oil spot price");
  await screen.findByRole("group", { name: /Brent crude oil spot price/ });
  expect(read).toEqual(["index.json", "series.json", "NGHHUUS.json", "BREPUUS.json"]);
});

const notice = (id: string, label: string, shown: boolean, explorer_series: string | null = null) => ({ id, label, shown,
  explorer_series, download: false, credit: shown ? `Source: EIA, ${label} through 2 April 2026` : null });
const withNotices = (...series: object[]) => (name: string) =>
  name === "series.json" ? Promise.resolve({ format: "series-notices/1", series }) : fromFixtures(name);

test("a series taken off the site says so, is not asked for, and the page opens on one that is shown", async () => {
  const read: string[] = [];
  const load = withNotices(notice("NGHHUUS", "Henry Hub natural gas spot price", false));
  render(<ForecastExplorerPage load={(name) => (read.push(name), load(name))} />);
  expect(await chart()).toHaveAccessibleName(/Brent/);
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Henry Hub natural gas spot price");
  expect(await screen.findByRole("status")).toHaveTextContent("Henry Hub natural gas spot price is not shown on this site at present.");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(read).not.toContain("NGHHUUS.json");
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Brent crude oil spot price");
  expect(await chart()).toBeInTheDocument();
});

test("the daily prices carry their dated credit, and say so when they are taken off the site", async () => {
  const daily = "Daily Henry Hub natural gas spot price";
  const { unmount } = render(<ForecastExplorerPage load={withNotices(notice("RNGWHHD", daily, true, "NGHHUUS"))} />);
  await chart();
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  expect(screen.getByText(/through 2 April 2026\./)).toBeVisible();
  unmount();
  history.replaceState(null, "", "/forecasts");
  const off = withNotices(notice("RNGWHHD", daily, false, "NGHHUUS"));
  render(<ForecastExplorerPage load={async (name) => name === "NGHHUUS.json"
    ? { ...await off(name) as ForecastSeriesFile, latest_observations: [] } : off(name)} />);
  await chart();
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  expect(screen.getByText(new RegExp(`${daily} is not shown on this site at present`))).toBeVisible();
});

test("says so when the forecast files cannot be read", async () => {
  render(<ForecastExplorerPage load={() => Promise.reject(new Error("404"))} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The forecast data is not available yet.");
});

test("a series whose file cannot be read says so and leaves the other series reachable", async () => {
  const load = (name: string) => name === "BREPUUS.json" ? Promise.reject(new Error("404")) : fromFixtures(name);
  render(<ForecastExplorerPage load={load} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Brent crude oil spot price");
  expect(await screen.findByRole("alert")).toHaveTextContent("Brent crude oil spot price is not available yet.");
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Henry Hub natural gas spot price");
  expect(await chart()).toHaveAccessibleName(/^April 2026 edition, Henry Hub/);
  expect(screen.queryByRole("alert")).toBeNull();
});

test("stepping through editions keeps the earlier editions chosen for comparison", async () => {
  window.history.replaceState(null, "", "/forecasts?overlays=2026-01,2026-03");
  try {
    render(<ForecastExplorerPage load={fromFixtures} />);
    await chart();
    expect(screen.getAllByRole("img", { name: /^Forecast of the / })).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Previous edition" }));
    expect(await chart()).toHaveAccessibleName(/^March 2026 edition/);
    // March itself is now in focus, so only January can still be drawn behind it.
    expect(screen.getAllByRole("img", { name: /^Forecast of the / }).map(line => line.getAttribute("aria-label")))
      .toEqual(["Forecast of the January 2026 edition"]);
    await userEvent.click(screen.getByRole("button", { name: "Next edition" }));
    expect(screen.getAllByRole("img", { name: /^Forecast of the / })).toHaveLength(2);
    expect(location.search).toContain("overlays=2026-01%2C2026-03");
  } finally {
    window.history.replaceState(null, "", "/");
  }
});

test("a tapped point's value goes when the years chosen leave it out", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: "April 2026: $3.62, forecast" }));
  await userEvent.selectOptions(screen.getByLabelText("From"), "2027");
  expect(screen.queryByText(/^Apr 2026: \$3.62/)).not.toBeInTheDocument();
});

test("revealing what happened draws the outcomes, each labelled with its edition, and only then", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.queryByRole("img", { name: /^Outcome / })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  expect(screen.getByRole("img", { name: "Outcome for March 2026: $3.87, as the April 2026 edition records it" })).toBeInTheDocument();
  expect(screen.getByText(/What happened is each month as the April 2026 edition records it\./)).toBeInTheDocument();
  // A corrected month shows the first-reported outcome beside the latest.
  expect(
    screen.getByRole("img", {
      name: "Outcome for December 2025: $4.12, as the April 2026 edition records it; first reported as $4.07 in the January 2026 edition",
    }),
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  expect(screen.queryByRole("img", { name: /^Outcome / })).not.toBeInTheDocument();
});

test("revealing also draws the latest observations, marked provisional and kept apart from the outcomes", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(screen.queryByRole("img", { name: /^Latest observation/ })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  expect(screen.getByRole("img", { name: "Latest observation, 1 April 2026: $3.12, provisional" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "Latest observation, 2 April 2026: $3.05, provisional" })).toBeInTheDocument();
  expect(screen.queryByRole("img", { name: /^Outcome for April 2026/ })).not.toBeInTheDocument();
  expect(screen.getByText("Latest observed (provisional)")).toBeInTheDocument();
});

test("weekly storage stands at its own day beside the end-of-month figures", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Working natural gas in storage, end of month");
  await screen.findByRole("group", { name: /Working natural gas in storage/ });
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  const month = (name: RegExp) => Number(screen.getByRole("button", { name }).getAttribute("cx"));
  const [january, february] = [month(/^January 2026: /), month(/^February 2026: /)];
  const week = Number(screen.getByRole("img", { name: /^Latest observation, 27 February 2026/ }).getAttribute("d")!.match(/^M([\d.]+)/)![1]);
  // Three days before the end of February, so a tenth of a month before its point, not half a month after it.
  expect((february - week) / (february - january)).toBeCloseTo(0.1);
});

function errorRows() {
  return screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => [...row.querySelectorAll("th, td")].map((cell) => cell.textContent));
}

test("revealing shows how far off each forecast of the editions drawn was, as the files give it", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  // The newest edition's forecasts have nothing to be scored against yet.
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  expect(screen.getByText(/No forecast drawn has an outcome yet/)).toBeInTheDocument();
  await userEvent.click(screen.getByText("Compare with other editions"));
  await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
  expect(screen.getByRole("table", { name: "How far off the forecasts were" })).toBeInTheDocument();
  expect(errorRows()).toEqual([
    ["January 2026 edition", "January 2026", "0", "$4.18", "$4.14, April 2026 edition", "+$0.04 (+1.0%)"],
    ["January 2026 edition", "February 2026", "1", "$4.15", "$4.07, April 2026 edition", "+$0.09 (+2.1%)"],
    ["January 2026 edition", "March 2026", "2", "$4.00", "$3.87, April 2026 edition", "+$0.13 (+3.4%)"],
  ]);
});

test("a forecast whose first-reported outcome differs shows its error against both", async () => {
  const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
  const march = file.errors.find((e) => e.edition === "2026-03" && e.period === "2026-03")!;
  march.first_reported = { edition: "2026-04", error: 0.236, percentage_error: 6.3 };
  file.outcomes.find((o) => o.period === "2026-03")!.first_reported = { edition: "2026-04", value: 3.62 };
  render(<ForecastExplorerPage load={(name) => (name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name))} />);
  await chart();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  await userEvent.click(screen.getByText("Compare with other editions"));
  await userEvent.click(screen.getByRole("checkbox", { name: "March 2026" }));
  expect(errorRows()).toEqual([
    [
      "March 2026 edition", "March 2026", "0", "$3.86",
      "$3.87, April 2026 edition; first reported $3.62, April 2026 edition",
      "−$0.01 (−0.4%); against first reported +$0.24 (+6.3%)",
    ],
  ]);
});

test("point details show the first-reported working only when that outcome's value differs", async () => {
  window.history.replaceState(null, "", "/forecasts?edition=2026-01&point=2026-01&reveal=1");
  try {
    const first = render(<ForecastExplorerPage load={fromFixtures} />);
    await chart();
    // First reported in the February edition with the same value as the latest: one working is enough.
    const panel = screen.getByRole("region", { name: "Point details" });
    expect(panel).toHaveTextContent("Latest outcome · April 2026 edition");
    expect(panel).not.toHaveTextContent("First-reported outcome");
    first.unmount();
    const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
    file.outcomes.find(o => o.period === "2026-01")!.first_reported.value = 4.0;
    render(<ForecastExplorerPage load={name => name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name)} />);
    await chart();
    expect(screen.getByRole("region", { name: "Point details" })).toHaveTextContent("First-reported outcome · February 2026 edition");
  } finally {
    window.history.replaceState(null, "", "/");
  }
});

test("a month that was already over in the edition, which has no error, still leads to its outcome's cell", async () => {
  // The January edition's storage history ends in October 2025; November and December were over and are never scored.
  window.history.replaceState(null, "", "/forecasts?series=NGWGPUS&edition=2026-01&point=2025-12&reveal=1");
  try {
    render(<ForecastExplorerPage load={fromFixtures} />);
    await chart();
    const file = FILES["./fixtures/NGWGPUS.json"] as unknown as ForecastSeriesFile;
    const [edition, latest] = ["2026-01", file.outcomes.find(o => o.period === "2025-12")!.latest.edition]
      .map(id => file.editions.find(e => e.edition === id)!);
    expect(edition.history_through! < "2025-12").toBe(true);
    const cell = latest.values.find(v => v.period === "2025-12")!.cell;
    const panel = screen.getByRole("region", { name: "Point details" });
    expect(panel).toHaveTextContent(`Latest outcome · ${monthName(latest.edition)} edition`);
    expect(within(panel).getAllByRole("link").map(link => link.textContent)).toContainEqual(
      expect.stringContaining(`${latest.file_name} · ${latest.sheet}!${cell} · `));
  } finally {
    window.history.replaceState(null, "", "/");
  }
});

test("reveal shows archive accuracy with month coverage, even when no drawn forecast has an outcome", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  const reveal = screen.getByRole("checkbox", { name: "Reveal what happened" });
  const accuracy = () => screen.queryByRole("region", { name: "Forecast accuracy" });
  expect(accuracy()).toBeNull();
  await userEvent.click(reveal);
  const panel = accuracy();
  expect(panel).toHaveTextContent("0–3 months ahead");
  expect(panel).toHaveTextContent("$0.06 too high");
  expect(panel).toHaveTextContent("1.5%");
  expect(panel).toHaveTextContent("6 forecasts from 3 editions");
  expect(panel).toHaveTextContent("3 distinct months");
  expect(panel).toHaveTextContent("Jan 2026 to Mar 2026");
  expect(panel).toHaveTextContent("Limited coverage");
  expect(screen.getAllByText("No forecasts scored yet")).toHaveLength(3);
  await userEvent.selectOptions(screen.getByLabelText("From"), "2027");
  expect(accuracy()).toHaveTextContent("Jan 2026 to Mar 2026");
  await userEvent.click(reveal);
  expect(accuracy()).toBeNull();
});

test("switching the outcome changes the scores and explains missing percentages and different months", async () => {
  const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
  const [near, middle] = file.accuracy.first_reported;
  Object.assign(near, { mean_error: -0.35, mean_absolute_percentage_error: 22, percentage_count: 5,
    periods_differ_between_bands: true });
  Object.assign(middle, { count: 1, editions: 1, target_periods: 1, evaluation_period: { from: "2026-04", through: "2026-04" },
    mean_error: 0, periods_differ_between_bands: true });
  render(<ForecastExplorerPage load={name => name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name)} />);
  await chart();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  const basis = screen.getByLabelText("Score accuracy against");
  expect(basis).toHaveDisplayValue("Latest outcome");
  await userEvent.selectOptions(basis, "First-reported outcome");
  const panel = screen.getByRole("region", { name: "Forecast accuracy" });
  expect(panel).toHaveTextContent("$0.35 too low");
  expect(panel).toHaveTextContent("22.0%");
  expect(panel).toHaveTextContent("5 of 6 forecasts");
  expect(panel).toHaveTextContent("Unavailable");
  expect(panel).toHaveTextContent("1 forecast from 1 edition");
  expect(panel).toHaveTextContent(/different target months/);
  expect(panel).toHaveTextContent(/fewer than 12 distinct months/i);
  await userEvent.selectOptions(basis, "Latest outcome");
  expect(panel).not.toHaveTextContent(/different target months/);
  expect(panel).toHaveTextContent("$0.06 too high");
});

test("small nonzero errors retain their direction without rounding to zero", async () => {
  const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
  Object.assign(file.accuracy.latest[0], { mean_error: 0.003, mean_absolute_percentage_error: 0.04 });
  render(<ForecastExplorerPage load={name => name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name)} />);
  await chart();
  await userEvent.click(screen.getByRole("checkbox", { name: "Reveal what happened" }));
  const panel = screen.getByRole("region", { name: "Forecast accuracy" });
  expect(panel).toHaveTextContent("Less than $0.01 too high");
  expect(panel).toHaveTextContent("Less than 0.1%");
});

test("a keyboard selection exposes the original workbook precision and cell, without revealing later outcomes", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  screen.getByRole("button", { name: "April 2026: $3.62, forecast" }).focus();
  await userEvent.keyboard("{Enter}");
  const details = screen.getByRole("region", { name: "Point details" });
  expect(details).toHaveTextContent("April 2026");
  expect(details).toHaveTextContent("$3.62 · released");
  expect(details).toHaveTextContent("2tab!R8 · 3.622");
  expect(screen.getByRole("link", { name: /apr26_base.xlsx/ })).toHaveAttribute(
    "href", "https://www.eia.gov/outlooks/steo/archives/apr26_base.xlsx");
  expect(details).not.toHaveTextContent(/outcome|provisional/i);
  await userEvent.keyboard("{ArrowLeft}");
  expect(details).toHaveTextContent("2tab!Q8");
  expect(details).toHaveTextContent("history");
  await userEvent.selectOptions(screen.getByLabelText("From"), "2027");
  expect(screen.queryByRole("region", { name: "Point details" })).toBeNull();
});

describe("shared Explorer views", () => {
  afterEach(() => window.history.replaceState(null, "", "/"));

  test("reopening a view restores the edition, comparisons, range, selected cell and outcome basis", async () => {
    window.history.replaceState(null, "", "/forecasts?ref=home#chart");
    const first = render(<ForecastExplorerPage load={fromFixtures} />);
    await chart();
    await userEvent.selectOptions(screen.getByLabelText("Edition"), "2026-03");
    await userEvent.selectOptions(screen.getByLabelText("From"), "2026");
    await userEvent.selectOptions(screen.getByLabelText("To"), "2026");
    await userEvent.click(screen.getByText("Compare with other editions"));
    await userEvent.click(screen.getByRole("checkbox", { name: "January 2026" }));
    await userEvent.click(screen.getByRole("button", { name: /^March 2026: .*forecast/ }));
    expect(screen.getByRole("region", { name: "Point details" })).not.toHaveTextContent("apr26_base.xlsx");
    await userEvent.click(screen.getByLabelText("Reveal what happened"));
    await userEvent.selectOptions(screen.getByLabelText("Score accuracy against"), "first");
    expect(location.search).toContain("ref=home");
    expect(location.hash).toBe("#chart");
    first.unmount();
    render(<ForecastExplorerPage load={fromFixtures} />);
    expect(await chart()).toHaveAccessibleName(/^March 2026 edition/);
    expect(screen.getByLabelText("From")).toHaveValue("2026");
    expect(screen.getByLabelText("To")).toHaveValue("2026");
    expect(screen.getByLabelText("Score accuracy against")).toHaveValue("first");
    const panel = screen.getByRole("region", { name: "Point details" });
    expect(panel).toHaveTextContent("mar26_base.xlsx · 2tab!Q8");
    expect(panel).toHaveTextContent("jan26_base.xlsx · 2tab!Q8");
    expect(panel).toHaveTextContent("apr26_base.xlsx · 2tab!Q8");
    expect(panel).toHaveTextContent("3.856 − 3.87 = −0.014");
  });

  test("invalid fields fall back to valid data without fetching arbitrary file paths", async () => {
    window.history.replaceState(null, "", "/forecasts?series=../file&edition=bad&overlays=2026-04,bad&from=2027&to=2025&point=bad&reveal=false");
    const load = vi.fn(fromFixtures);
    render(<ForecastExplorerPage load={load} />);
    expect(await chart()).toHaveAccessibleName(/^April 2026 edition/);
    expect(load.mock.calls).toEqual([["index.json"], ["series.json"], ["NGHHUUS.json"]]);
    expect(screen.getByLabelText("From")).toHaveValue("2025");
    expect(screen.getByLabelText("To")).toHaveValue("2027");
    expect(screen.getByLabelText("Reveal what happened")).not.toBeChecked();
    expect(screen.queryByRole("region", { name: "Point details" })).toBeNull();
    // The page writes the corrected address in an effect after it draws the chart. That effect follows the files'
    // arrival, not a step of the test, so it can run just after the chart is found.
    await waitFor(() => expect(location.search).not.toMatch(/bad|file|overlays|point/));
  });
});

test("a blocked clipboard leaves a link that can be copied manually", async () => {
  const user = userEvent.setup();
  const copy = vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
  try {
    render(<ForecastExplorerPage load={fromFixtures} />);
    await chart();
    await user.click(screen.getByRole("button", { name: "Copy view link" }));
    expect(await screen.findByRole("link", { name: "Link to this view" })).toHaveAttribute("href", expect.stringContaining("series=NGHHUUS"));
  } finally {
    copy.mockRestore();
  }
});

test("an earlier forecast is still selectable and shareable when the focus has a gap", async () => {
  const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
  const newest = file.editions.at(-1)!;
  newest.values = newest.values.filter(v => v.period !== "2026-04");
  const load = (name: string) => name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name);
  window.history.replaceState(null, "", "/forecasts?overlays=2026-01");
  try {
    const first = render(<ForecastExplorerPage load={load} />);
    await chart();
    await userEvent.click(screen.getByRole("button", { name: /^April 2026: .*January 2026/ }));
    expect(location.search).toContain("point=2026-04");
    first.unmount();
    render(<ForecastExplorerPage load={load} />);
    await chart();
    const panel = screen.getByRole("region", { name: "Point details" });
    expect(panel).toHaveTextContent("jan26_base.xlsx · 2tab!R8");
    expect(panel).not.toHaveTextContent("apr26_base.xlsx");
  } finally {
    window.history.replaceState(null, "", "/");
  }
});

test("point details distinguish provisional observations from workbook outcomes", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: /^April 2026: .*forecast/ }));
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  const panel = screen.getByRole("region", { name: "Point details" });
  await userEvent.click(screen.getByText(/Provisional observations ·/));
  expect(panel).toHaveTextContent("2 April 2026 · $3.05");
  expect(panel).toHaveTextContent("natural-gas/pri/fut/data?frequency=daily");
  expect(panel).not.toHaveTextContent("Forecast minus outcome");
});

test("weekly storage observations say they cover the Lower 48 states, not the outlook's US total", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Working natural gas in storage, end of month");
  await chart();
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  expect(document.querySelector(".reveal-note")).toHaveTextContent("covers the Lower 48 states");
  await userEvent.click(screen.getByRole("button", { name: /^April 2026: .*forecast/ }));
  const panel = screen.getByRole("region", { name: "Point details" });
  expect(screen.getByText(/Provisional observations ·/)).toHaveTextContent("Lower 48 states");
  expect(panel).toHaveTextContent("the US total, about 1% higher");
});

test("the timeline rewinds without hindsight and shows the next edition's three kinds of change", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  const slider = screen.getByRole("slider", { name: "Edition timeline" });
  slider.focus();
  await userEvent.keyboard("{ArrowLeft}{ArrowLeft}{ArrowRight}");
  expect(slider).toHaveAttribute("aria-valuetext", "March 2026, released 10 March 2026");
  expect(screen.getByLabelText("Reveal what happened")).not.toBeChecked();
  expect(screen.queryByRole("region", { name: "Forecast accuracy" })).toBeNull();
  expect(screen.queryByRole("img", { name: /Outcome for/ })).toBeNull();
  const changes = screen.getByRole("region", { name: "Changes since February 2026" });
  expect(changes).toHaveTextContent("Revision");
  expect(changes).toHaveTextContent("Realisation");
  expect(changes).toHaveTextContent("Correction");
  await userEvent.click(screen.getByRole("button", { name: /Revision · April 2026/ }));
  const panel = screen.getByRole("region", { name: "Point details" });
  expect(panel).toHaveTextContent("3.571 − 3.686 = −0.115");
  expect(panel).toHaveTextContent("feb26_base.xlsx · 2tab!R8");
  expect(panel).not.toHaveTextContent("apr26_base.xlsx");
});

test("an absent edition stays on the timeline and never compares across the gap", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "RTEPGEN_US");
  await screen.findByRole("group", { name: /Renewable generation/ });
  await userEvent.selectOptions(screen.getByLabelText("Edition"), "2026-02");
  expect(screen.getByRole("status")).toHaveTextContent("does not include");
  expect(screen.queryByRole("group", { name: /edition,/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Next edition" }));
  expect(screen.getByText(/previous edition lacks/)).toBeVisible();
});

test("a report opens its own saved passage on demand and closes on rewind", async () => {
  const load = vi.fn((name: string) => name === "report_2026_03.json"
    ? Promise.resolve({ "P2209.page-5.1": "Example from March", "P2209.page-5.2": "A different paragraph" })
    : fromFixtures(name));
  render(<ForecastExplorerPage load={load} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: "Previous edition" }));
  expect(load).toHaveBeenCalledTimes(3);
  expect(screen.getByRole("link", { name: /March 2026 report/ })).toHaveAttribute(
    "href", "https://www.eia.gov/outlooks/steo/archives/mar26.pdf");
  await userEvent.click(screen.getByRole("button", { name: "Passage 1 · PDF p. 5" }));
  expect(await screen.findByText("Example from March")).toBeVisible();
  expect(load).toHaveBeenLastCalledWith("report_2026_03.json");
  expect(screen.queryByText("A different paragraph")).toBeNull();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Previous edition" }));
  expect(screen.queryByRole("link", { name: /March 2026 report/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Passage 1 · PDF p. 5" }));
  expect(await screen.findByText(/cannot be shown/)).toBeVisible();
});

test("rewinding outside the edition's coverage offers a way back to the chart", async () => {
  const file = structuredClone(FILES["./fixtures/NGHHUUS.json"]) as ForecastSeriesFile;
  const march = file.editions.find(e => e.edition === "2026-03")!;
  march.values = march.values.filter(v => v.period < "2027-01");
  render(<ForecastExplorerPage load={name => name === "NGHHUUS.json" ? Promise.resolve(file) : fromFixtures(name)} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("From"), "2027");
  await userEvent.click(screen.getByRole("button", { name: "Previous edition" }));
  expect(screen.getByText(/No values in these years/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Next edition" }));
  expect(await chart()).toHaveAccessibleName(/April 2026 edition/);
});

test("the annual calculation links its cells and keeps EIA's reported number separate", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.click(screen.getByText("Yearly figures"));
  expect(await screen.findByText(/Calculated: mean of the twelve months/)).toBeVisible();
  expect(screen.getByText(/2026 · \$3.68/)).toBeVisible();
  expect(screen.getByRole("link", { name: /EIA reported 3.71 USD/ })).toHaveAttribute("href",
    "https://www.eia.gov/outlooks/steo/archives/apr26.pdf");
  await userEvent.click(await screen.findByText("Show 2026 workbook cells"));
  expect(screen.getByText(/2tab!O8/)).toBeVisible();
});

test("storage uses only December and follows the selected year's range", async () => {
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Working natural gas in storage, end of month");
  await screen.findByRole("group", { name: /Working natural gas/ });
  await userEvent.selectOptions(screen.getByLabelText("From"), "2026");
  await userEvent.click(screen.getByText("Yearly figures"));
  expect(screen.queryByText("Show 2025 workbook cells")).toBeNull();
  await userEvent.click(await screen.findByText("Show 2026 workbook cells"));
  expect(screen.getByText(/December 2026 · 5atab!/)).toBeVisible();
  expect(screen.queryByText(/November 2026 · 5atab!/)).toBeNull();
});

test("Brent and Henry Hub open their replay, at the chosen month where it can be replayed", async () => {
  history.replaceState(null, "", "/forecasts?series=BREPUUS&point=2026-10");
  const { unmount } = render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  const replay = () => screen.queryByRole("link", { name: /^Replay / });
  expect(replay()).toHaveAttribute("href", "/replay?series=BREPUUS&month=2026-10");
  expect(replay()).toHaveAccessibleName("Replay the forecast for October 2026, edition by edition");
  await userEvent.selectOptions(screen.getByLabelText("Series"), "Working natural gas in storage, end of month");
  await screen.findByRole("group", { name: /Working natural gas/ });
  expect(replay()).toBeNull();
  unmount();
  history.replaceState(null, "", "/forecasts?series=NGHHUUS&point=2025-03");  // history in every edition
  render(<ForecastExplorerPage load={fromFixtures} />);
  await chart();
  expect(replay()).toHaveAttribute("href", "/replay?series=NGHHUUS");
  history.replaceState(null, "", "/forecasts");
});
