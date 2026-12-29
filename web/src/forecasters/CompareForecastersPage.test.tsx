import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CompareForecastersPage } from "./CompareForecastersPage";
import sample from "./fixtures/forecasters.json";
import { NotPublished } from "../publication";
import type { ForecastersFile } from "./types";

// The invented sample of forecasters.json (tests/forecaster_sample.py), served as the site serves the real file. Every
// other file is not published, as in a bundle from before the series notices.
const fromSample = (name: string) => name === "forecasters.json" ? Promise.resolve(structuredClone(sample))
  : Promise.reject(new NotPublished(name));

// The visitor's clock: late in 2026, as the sample's newest figures for 2026 are.
beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T10:00:00Z") }));
afterEach(() => { vi.useRealTimers(); history.replaceState(null, "", "/"); });

const chart = () => screen.findByRole("group", { name: /^Forecasts of the / });

test("opens on Brent for the year under way, and lists only the years some forecaster has a figure for", async () => {
  history.replaceState(null, "", "/forecasts/compare");
  render(<CompareForecastersPage load={fromSample} />);
  expect(await chart()).toHaveAccessibleName("Forecasts of the 2026 average, Brent crude oil, dollars per barrel");
  expect(screen.getByLabelText("Price")).toHaveDisplayValue("Brent crude oil");
  expect(screen.getByLabelText("Year")).toHaveDisplayValue("2026");
  expect([...(screen.getByLabelText("Year") as HTMLSelectElement).options].map((o) => o.text))
    .toEqual(["2025", "2026", "2027", "2028", "2029"]);
});

test("a year under way that nobody has forecast opens on the nearest year with figures", async () => {
  vi.setSystemTime(new Date("2031-03-01T10:00:00Z"));
  render(<CompareForecastersPage load={fromSample} />);
  expect(await chart()).toHaveAccessibleName(/^Forecasts of the 2029 average/);
});

test("the address holds the price and the year, and opens that view again", async () => {
  history.replaceState(null, "", "/forecasts/compare?price=us_gas&year=2027");
  render(<CompareForecastersPage load={fromSample} />);
  expect(await chart()).toHaveAccessibleName("Forecasts of the 2027 average, US natural gas (Henry Hub), dollars per million Btu");
  await userEvent.selectOptions(screen.getByLabelText("Year"), "2028");
  await waitFor(() => expect(location.search).toBe("?price=us_gas&year=2028"));
});

test("a shared address opens the same view for someone else: price, year, lines shown and chosen date", async () => {
  const shared = "/forecasts/compare?price=us_gas&year=2027&hide=WB_US_GAS&date=3m";
  history.replaceState(null, "", shared);
  render(<CompareForecastersPage load={fromSample} />);
  expect(await chart()).toHaveAccessibleName("Forecasts of the 2027 average, US natural gas (Henry Hub), dollars per million Btu");
  expect(screen.getByLabelText("Price")).toHaveDisplayValue("US natural gas (Henry Hub)");
  expect(screen.getByLabelText("Year")).toHaveDisplayValue("2027");
  expect(screen.getByRole("checkbox", { name: /^World Bank/ })).not.toBeChecked();
  expect(screen.getByRole("checkbox", { name: /^EIA/ })).toBeChecked();
  expect(screen.queryAllByRole("button", { name: /^World Bank, / })).toHaveLength(0);
  expect(screen.getByRole("radio", { name: /^3 months before/ })).toBeChecked();
  expect(screen.getByRole("region", { name: "The forecasts on 1 October 2026" })).toBeInTheDocument();
  expect(location.pathname + location.search).toBe(shared);
});

test("each point gives the forecaster, edition, publication day, figure and change from its edition before", async () => {
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  expect(screen.getByRole("button", { name: "World Bank, April 2025 edition, published 29 April 2025: $60.00, its first figure for 2026" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "World Bank, October 2025 edition, published 29 October 2025: $60.00, unchanged from the April 2025 edition" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Australia, December 2025 edition, published 18 December 2025: $58.00, down $2.00 from the September 2025 edition" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "World Bank, April 2026 edition, published 28 April 2026: $86.00, up $26.00 from the October 2025 edition, made during 2026" })).toBeInTheDocument();
});

test("a re-issued edition and a corrected figure say so", async () => {
  history.replaceState(null, "", "/forecasts/compare?price=brent&year=2027");
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  expect(screen.getByRole("button", { name: "EIA, June 2026 edition, re-issued, published 16 June 2026: $76.09, up $1.49 from the May 2026 edition" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "World Bank, April 2026 edition, corrected on 6 May 2026: $71.00, up $1.00 from its first copy" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "World Bank, October 2026 edition, published 28 October 2026: $79.00, up $8.00 from the April 2026 edition" })).toBeInTheDocument();
});

test("pressing a point shows its figure with a link to the report it came from", async () => {
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: /^Australia, December 2025 edition/ }));
  const details = screen.getByRole("region", { name: "Australia, December 2025 edition" });
  expect(details).toHaveTextContent("Resources and Energy Quarterly");
  expect(details).toHaveTextContent("Published 18 December 2025");
  expect(details).toHaveTextContent("$58.00 per barrel on average in 2026");
  expect(details).toHaveTextContent("Down $2.00 from the September 2025 edition");
  expect(within(details).getByRole("link", { name: /report/ })).toHaveAttribute("href", sample.prices[0].forecasters[3].editions[3].url);
});

test("a forecaster's line can be hidden and shown again, and the address keeps it hidden", async () => {
  history.replaceState(null, "", "/forecasts/compare");
  const { unmount } = render(<CompareForecastersPage load={fromSample} />);
  await chart();
  const points = () => screen.queryAllByRole("button", { name: /^World Bank, / });
  expect(points()).toHaveLength(4);
  await userEvent.click(screen.getByRole("checkbox", { name: /^World Bank/ }));
  expect(points()).toHaveLength(0);
  expect(screen.getAllByRole("button", { name: /^EIA, / }).length).toBeGreaterThan(0);
  await waitFor(() => expect(new URLSearchParams(location.search).get("hide")).toBe("WB_BRENT"));
  unmount();
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  expect(screen.getByRole("checkbox", { name: /^World Bank/ })).not.toBeChecked();
  expect(points()).toHaveLength(0);
  await userEvent.click(screen.getByRole("checkbox", { name: /^World Bank/ }));
  expect(points()).toHaveLength(4);
  await waitFor(() => expect(location.search).toBe("?price=brent&year=2026"));
});

test("forecasts made during the year are told apart, and the EIA's say how many months were recorded", async () => {
  render(<CompareForecastersPage load={fromSample} />);
  const group = await chart();
  expect(group).toHaveTextContent("Made before 2026");
  expect(group).toHaveTextContent("Made during 2026");
  expect(screen.getByRole("button", { name: "EIA, December 2025 edition, published 9 December 2025: $55.08, down $1.03 from the November 2025 edition" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "EIA, January 2026 edition, published 9 January 2026: $56.38, up $1.30 from the December 2025 edition, made during 2026" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "EIA, June 2026 edition, re-issued, published 16 June 2026: $90.07, up $0.95 from the May 2026 edition, made during 2026, 5 of 12 months recorded" })).toBeInTheDocument();
});

test("a forecaster without a figure for the year or the price is named as missing", async () => {
  history.replaceState(null, "", "/forecasts/compare?price=brent&year=2029");
  const { unmount } = render(<CompareForecastersPage load={fromSample} />);
  await chart();
  expect(screen.getByText("No figure for 2029 from EIA, World Bank or IMF.")).toBeInTheDocument();
  unmount();
  history.replaceState(null, "", "/forecasts/compare?price=us_gas&year=2026");
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  expect(screen.getByText("No figure for US natural gas (Henry Hub) from ECB survey, Australia or IMF.")).toBeInTheDocument();
});

// The series notices (series.json) as publishing writes them: a credit for each series shown.
const notice = (id: string, label: string, shown = true) =>
  ({ id, label, shown, explorer_series: null, download: false, credit: shown ? `Credit for ${label}` : null });
const NOTICES = [notice("BREPUUS", "EIA Brent forecast"), notice("WB_BRENT", "World Bank Brent forecast"),
  notice("ECB_SPF_BRENT", "ECB survey Brent forecast"), notice("AU_REQ_BRENT", "Australia Brent forecast"),
  notice("IMF_WEO_OIL", "IMF crude oil assumption")];
const withNotices = (notices: object[], file: object = structuredClone(sample)) => (name: string) =>
  name === "series.json" ? Promise.resolve({ format: "series-notices/1", series: notices })
    : name === "forecasters.json" ? Promise.resolve(file) : Promise.reject(new NotPublished(name));

test("each publisher is credited", async () => {
  render(<CompareForecastersPage load={withNotices(NOTICES)} />);
  await chart();
  const credits = screen.getByRole("region", { name: "Where the figures come from" });
  for (const { credit } of NOTICES) expect(credits).toHaveTextContent(credit!);
});

test("a credit ends in one full stop, whether or not its own text has one", async () => {
  const credited = NOTICES.map((n) => n.id === "WB_BRENT" ? { ...n, credit: "Licensed under CC BY 3.0 IGO." } : n);
  render(<CompareForecastersPage load={withNotices(credited)} />);
  await chart();
  const credits = screen.getByRole("region", { name: "Where the figures come from" });
  expect(credits).toHaveTextContent("Licensed under CC BY 3.0 IGO. Its newest edition");
  expect(credits).toHaveTextContent("Credit for EIA Brent forecast. Its newest edition");
  expect(credits).not.toHaveTextContent("..");
});

test("a forecaster taken off the site is named as not shown, and the others stay", async () => {
  // Publishing leaves a series that may not be shown out of the file.
  const file = structuredClone(sample);
  file.prices[0].forecasters = file.prices[0].forecasters.filter((f) => f.series_id !== "WB_BRENT");
  const notices = NOTICES.map((n) => n.id === "WB_BRENT" ? notice("WB_BRENT", "World Bank Brent forecast", false) : n);
  render(<CompareForecastersPage load={withNotices(notices, file)} />);
  await chart();
  expect(screen.getByRole("status")).toHaveTextContent("World Bank Brent forecast is not shown on this site at present.");
  expect(screen.queryByText(/No figure for 2026/)).toBeNull();
  expect(screen.queryAllByRole("button", { name: /^World Bank, / })).toHaveLength(0);
  expect(screen.getAllByRole("button", { name: /^Australia, / }).length).toBeGreaterThan(0);
});

test("a forecaster with a note shows it, and one not counted says so", async () => {
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  const notes = screen.getByRole("list", { name: "About the forecasters" });
  expect(within(notes).getByText(/^ECB survey:/).closest("li")).toHaveTextContent(
    "ECB survey: The average of the professional forecasters the European Central Bank asks. Many of them follow futures prices.");
  expect(within(notes).getByText(/^IMF, not counted:/).closest("li")).toHaveTextContent(
    "IMF, not counted: The average of several crude oils, not Brent alone, so it is shown but not counted.");
  expect(screen.getByRole("checkbox", { name: /^IMF World Economic Outlook, not counted/ })).toBeInTheDocument();
});

test("a forecaster whose last reading failed or is old says when it was last read", async () => {
  const file = structuredClone(sample);
  const brent = file.prices[0].forecasters;
  brent.find((f) => f.series_id === "WB_BRENT")!.read_on = "2026-12-01";
  (brent.find((f) => f.series_id === "AU_REQ_BRENT") as { read_on: string | null }).read_on = null;
  // Entered by hand after each edition, so a reading three months old is not late.
  brent.find((f) => f.series_id === "IMF_WEO_OIL")!.read_on = "2026-10-20";
  render(<CompareForecastersPage load={withNotices([], file)} />);
  await chart();
  expect(screen.getByText("World Bank was last read on 1 December 2026, so a newer edition may be missing.")).toBeInTheDocument();
  expect(screen.getByText("When Australia was last read is not known, so a newer edition may be missing.")).toBeInTheDocument();
  expect(screen.queryByText(/IMF was last read/)).toBeNull();
  expect(screen.queryByText(/EIA was last read/)).toBeNull();
});

test("the same figures are in a table, closed at first, which follows the lines shown", async () => {
  render(<CompareForecastersPage load={fromSample} />);
  await chart();
  const opener = screen.getByText("Every figure in a table (42 forecasts)");
  expect(opener.closest("details")).not.toHaveAttribute("open");
  await userEvent.click(opener);
  expect(opener.closest("details")).toHaveAttribute("open");
  const table = screen.getByRole("table", { name: "Brent crude oil: each forecast of the 2026 average, dollars per barrel" });
  const rows = () => within(table).getAllByRole("row").slice(1);
  expect(rows()).toHaveLength(42);
  const april = rows().find((row) => within(row).queryByRole("rowheader", { name: "World Bank" })
    && row.textContent!.includes("April 2026"))!;
  expect(within(april).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
    "April 2026", "28 April 2026", "$86.00", "Up $26.00 from the October 2025 edition", "Made during 2026", "Report"]);
  expect(within(april).getByRole("link", { name: "Report" })).toHaveAttribute("href", "https://example.org/wb_brent-2026-04");
  await userEvent.click(screen.getByRole("checkbox", { name: /^World Bank/ }));
  expect(rows()).toHaveLength(38);
});

const only = (keep: string[]) => {
  const file = structuredClone(sample);
  for (const price of file.prices) price.forecasters = price.forecasters.filter((f) => keep.includes(f.series_id));
  return file;
};

test("a price is offered only once two counted forecasters have figures for it", async () => {
  render(<CompareForecastersPage load={withNotices([], only(["BREPUUS", "WB_BRENT", "NGHHUUS"]))} />);
  await chart();
  expect([...(screen.getByLabelText("Price") as HTMLSelectElement).options].map((o) => o.text)).toEqual(["Brent crude oil"]);
});

test("the page is not there until two counted forecasters have figures for a price, or without the file", async () => {
  const { unmount } = render(<CompareForecastersPage load={withNotices([], only(["BREPUUS", "IMF_WEO_OIL", "NGHHUUS"]))} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Page not found" })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  unmount();
  render(<CompareForecastersPage load={(name) => Promise.reject(new NotPublished(name))} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Page not found" })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("corrected copies of two editions collected on the same day are each their own point", async () => {
  const file = structuredClone(sample) as ForecastersFile;
  const editions = file.prices[0].forecasters.find((f) => f.series_id === "WB_BRENT")!.editions;
  const october = editions.find((e) => e.edition === "2026-10")!;
  october.figures.splice(2, 0, { year: "2027", value: 80, locator: "B9", available_from: "2026-11-02", corrected: true });
  editions.find((e) => e.edition === "2026-04")!.figures.find((f) => f.corrected)!.available_from = "2026-11-02";
  history.replaceState(null, "", "/forecasts/compare?price=brent&year=2027");
  render(<CompareForecastersPage load={withNotices([], file)} />);
  await chart();
  await userEvent.click(screen.getByRole("button", { name: /^World Bank, October 2026 edition, corrected/ }));
  expect(screen.getByRole("region", { name: "World Bank, October 2026 edition" })).toHaveTextContent("$80.00");
});
