import { act, render, screen } from "@testing-library/react";
import { ForecastChart } from "./ForecastChart";
import { monthName, monthsBetween } from "./model";
import { HENRY_HUB } from "./sample";
import type { Edition } from "./types";

test("draws a latest observation as its own mark, apart from the outcome line", () => {
  // A made-up provisional value for a month no edition has recorded yet; the sample itself has none.
  render(
    <ForecastChart
      editions={HENRY_HUB}
      focus={5}
      overlays={[]}
      showOutcome
      observations={[{ date: "2026-11-20", value: 4.1 }]}
      unit="dollars per million Btu"
      selected={null}
      onSelect={() => {}}
    />,
  );
  expect(screen.getByRole("img", { name: "Latest observation, 20 November 2026: $4.10, provisional" })).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "November 2026 edition, dollars per million Btu" })).toBeInTheDocument();
});

// jsdom has no layout: this stand-in reports the chart's width, a phone's by default (375 px less the page's gutters).
function onPhone(width = 343) {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private report: (entries: { contentRect: { width: number } }[]) => void) {}
      observe() {
        this.report([{ contentRect: { width } }]);
      }
      disconnect() {}
    },
  );
}

function chart(focus: number, selected: string | null) {
  return (
    <ForecastChart
      editions={HENRY_HUB}
      focus={focus}
      overlays={[]}
      showOutcome
      unit="dollars per million Btu"
      selected={selected}
      onSelect={() => {}}
    />
  );
}

type Box = { left: number; top: number; right: number; bottom: number };
const overlap = (a: Box, b: Box) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

test("on a phone the point's tooltip never covers the outcome's label", () => {
  onPhone();
  // One chart re-drawn for each point: about 180 points, so rendering each afresh is slow under a full test run.
  const { container, rerender } = render(chart(0, null));
  for (const [focus, edition] of HENRY_HUB.entries()) {
    for (const { month } of edition.points) {
      rerender(chart(focus, month));
      const tip = container.querySelector(".tooltip")!;
      const [left, top] = tip.getAttribute("transform")!.match(/[-\d.]+/g)!.map(Number);
      const rect = tip.querySelector("rect")!;
      const tipBox = { left, top, right: left + Number(rect.getAttribute("width")), bottom: top + Number(rect.getAttribute("height")) };
      const label = container.querySelector(".callout text");
      if (label) {
        // 15 px semibold text: about 9 px a character, from the baseline up 15 px and down 4.
        const x = Number(label.getAttribute("x"));
        const y = Number(label.getAttribute("y"));
        const labelBox = { left: x, top: y - 15, right: x + label.textContent!.length * 9, bottom: y + 4 };
        expect(overlap(tipBox, labelBox), `${edition.name}, ${month}`).toBe(false);
      }
    }
  }
  vi.unstubAllGlobals();
});

// The older edition's value against a newer one of 3, on the Explorer's chart and on a card's, which is much lower.
test.each([380, 182].flatMap((height) => [3.5, 3.1, 2.7, 1.8].map((older) => [height, older])))(
  "a point's tooltip leaves both editions' points in view (chart %i px high, older value %f)", (height, older) => {
    onPhone();
    const points = (value: number) => ["2026-01", "2026-02", "2026-03"].map((month) => ({ month, value, cell: "A1" }));
    const editions = [
      { ...HENRY_HUB[0], id: "2026-01", name: "January 2026", lastHistory: "2026-01", points: points(older) },
      { ...HENRY_HUB[0], id: "2026-02", name: "February 2026", lastHistory: "2026-01", points: points(3) },
    ];
    const { container } = render(<ForecastChart editions={editions} focus={1} overlays={[0]} showOutcome={false}
      height={height} unit="dollars per million Btu" selected="2026-03" onSelect={() => {}} />);
    const tip = container.querySelector(".tooltip")!;
    const [left, top] = tip.getAttribute("transform")!.match(/[-\d.]+/g)!.map(Number);
    const rect = tip.querySelector("rect")!;
    const tipBox = { left, top, right: left + Number(rect.getAttribute("width")), bottom: top + Number(rect.getAttribute("height")) };
    for (const line of ["path.earlier", "path.forecast"]) {
      const [x, y] = container.querySelector(line)!.getAttribute("d")!.match(/[-\d.]+/g)!.map(Number).slice(-2);
      expect(overlap(tipBox, { left: x - 3, right: x + 3, top: y - 3, bottom: y + 3 }), line).toBe(false);
    }
    vi.unstubAllGlobals();
  });

test("in the newest edition the outcome line is not hidden under the history it repeats", () => {
  const { container } = render(chart(HENRY_HUB.length - 1, null));
  expect(container.querySelector("path.outcome")).toBeInTheDocument();
  expect(container.querySelector("path.history")).not.toBeInTheDocument();
});

test("a revealed point's tooltip gives its forecast error, and a point without an outcome gives none", () => {
  const error = (edition: string, month: string) => (edition === "2026-01" && month === "2026-03" ? "+$0.13 (+3.4%)" : null);
  const props = { editions: HENRY_HUB, focus: 1, overlays: [], unit: "dollars per million Btu", onSelect: () => {}, error };
  const { rerender } = render(<ForecastChart {...props} showOutcome selected="2026-03" />);
  expect(screen.getByText("Mar 2026: $2.87, forecast in Jan 2026 edition, error +$0.13 (+3.4%)")).toBeInTheDocument();
  rerender(<ForecastChart {...props} showOutcome={false} selected="2026-03" />);
  expect(screen.getByText("Mar 2026: $2.87, forecast in Jan 2026 edition")).toBeInTheDocument();
  rerender(<ForecastChart {...props} showOutcome selected="2026-04" />);
  expect(screen.getByText(/^Apr 2026: \$[\d.]+, forecast in Jan 2026 edition$/)).toBeInTheDocument();
});

test("a populated chart can move into an empty year and back", () => {
  const chart = (year: string) => <ForecastChart editions={HENRY_HUB} focus={5} overlays={[]}
    showOutcome={false} unit="dollars" selected={null} onSelect={() => {}}
    range={{ from: year + "-01", through: year + "-12" }} />;
  const { rerender } = render(chart("2026"));
  rerender(chart("2035"));
  expect(screen.getByRole("status")).toHaveTextContent("No values");
  rerender(chart("2026"));
  expect(screen.getByRole("group")).toBeVisible();
});

test("an initially empty chart still responds to resize after values appear", () => {
  let resize: (width: number) => void = () => {};
  vi.stubGlobal("ResizeObserver", class {
    constructor(private report: (entries: { contentRect: { width: number } }[]) => void) {}
    observe(box: Element) {
      resize = width => {
        if (box.isConnected) this.report([{ contentRect: { width } }]);
      };
    }
    disconnect() {}
  });
  try {
    const props = { editions: HENRY_HUB, focus: 5, overlays: [], showOutcome: false,
      unit: "dollars", selected: null, onSelect: () => {} };
    const { rerender, container } = render(<ForecastChart {...props} range={{ from: "2035-01", through: "2035-12" }} />);
    rerender(<ForecastChart {...props} />);
    act(() => resize(343));
    expect(container.querySelector("svg")).toHaveAttribute("width", "343");
  } finally {
    vi.unstubAllGlobals();
  }
});

test("the edition's name stays inside the chart when its last history month is near the right edge", () => {
  onPhone();
  const { container } = render(
    <ForecastChart editions={HENRY_HUB} focus={5} overlays={[]} showOutcome={false} unit="dollars" selected={null}
      onSelect={() => {}} range={{ from: "2026-01", through: "2026-12" }} />,
  );
  const label = container.querySelector(".edition-label")!;
  const marker = Number(container.querySelector(".edition-marker")!.getAttribute("x1"));
  expect(label).toHaveAttribute("text-anchor", "end");
  expect(Number(label.getAttribute("x"))).toBeLessThan(marker);
});

test("a month without a value is a break in the line, with its place kept on the axis", () => {
  const points = ["2026-01", "2026-02", "2026-04", "2026-05"].map((month, i) => ({ month, value: 2 + i, cell: "" }));
  const drawn = (missing?: string[]) => {
    const { container, unmount } = render(
      <ForecastChart editions={[{ id: "2026-05", name: "May 2026", lastHistory: "2026-05", points }]} focus={0} overlays={[]}
        showOutcome={false} unit="per cent" selected={null} onSelect={() => {}} missing={missing} />);
    const line = container.querySelector("path.history")!.getAttribute("d")!;
    const x = Array.from(container.querySelectorAll("circle.point"), (c) => Number(c.getAttribute("cx")));
    unmount();
    return { pieces: line.match(/M/g)!.length, x };
  };
  expect(drawn().pieces).toBe(1);
  const { pieces, x } = drawn(["2026-03"]);
  expect(pieces).toBe(2);
  expect(x[2] - x[1]).toBeCloseTo(2 * (x[1] - x[0]));
});

test("daily values are a line of their own, clear of the forecast, and the marker stands on the day it was published", () => {
  const monthly = { id: "2026-03", name: "March 2026", lastHistory: "2026-02", points: [
    { month: "2026-01", value: 4, cell: "A1" }, { month: "2026-02", value: 5, cell: "B1" }, { month: "2026-03", value: 6, cell: "C1" }] };
  const observed = ["2026-01-01", "2026-01-15", "2026-03-31"].map((date) => ({ date, value: 2 }));
  const draw = (monthEnd: boolean) => {
    const { container, unmount } = render(<ForecastChart editions={[monthly]} focus={0} overlays={[]} showOutcome={false} unit="$"
      selected={null} onSelect={() => {}} published="2026-03-10" monthEnd={monthEnd}
      recent={{ label: "Daily values", values: observed }} />);
    const path = (mark: string) => [...container.querySelector(`path.${mark}`)!.getAttribute("d")!.matchAll(/[ML](-?[\d.]+),(-?[\d.]+)/g)]
      .map(([, x, y]) => [Number(x), Number(y)]);
    const marker = Number(container.querySelector(".edition-marker")!.getAttribute("x1"));
    const plot = Number(container.querySelector("rect.hit")!.getAttribute("width"));
    const found = { daily: path("daily"), history: path("history"), forecast: path("forecast"), marker, plot };
    unmount();
    return found;
  };
  const average = draw(false);
  expect(average.daily).toHaveLength(3);
  for (const point of average.daily) expect(average.forecast).not.toContainEqual(point);
  const twoDays = (average.history[1][0] - average.history[0][0]) / 15;
  // A month's average stands at its middle, so 15 January is level with January; every day stays inside the plot.
  expect(Math.abs(average.daily[1][0] - average.history[0][0])).toBeLessThan(twoDays);
  expect(average.daily[0][0]).toBeGreaterThanOrEqual(0);
  expect(average.daily[2][0]).toBeLessThanOrEqual(average.plot);
  // Published on 10 March: after February's point and before March's, not on the last month of history.
  expect(average.marker).toBeGreaterThan(average.history[1][0]);
  expect(average.marker).toBeLessThan(average.forecast[1][0]);
  // An end-of-month figure stands at the month's end, so 31 March is level with March.
  const end = draw(true);
  expect(Math.abs(end.daily[2][0] - end.forecast[1][0])).toBeLessThan(twoDays);
  expect(end.daily[0][0]).toBeGreaterThanOrEqual(0);
});

// The live site serves 23 editions of six years each, seven calendar years in all; the sample above has three.
const SEVEN_YEARS: Edition[] = monthsBetween("2025-01", "2026-11").map((id) => {
  const year = Number(id.slice(0, 4));
  return { ...HENRY_HUB[0], id, name: monthName(id), lastHistory: `${year - 1}-12`,
    points: monthsBetween(`${year - 4}-01`, `${year + 1}-12`).map((month) => ({ month, value: 3, cell: "A1" })) };
});

function axisNames(editions: Edition[], width: number) {
  onPhone(width);
  const { container, unmount } = render(<ForecastChart editions={editions} focus={editions.length - 1} overlays={editions.map((_, i) => i)}
    showOutcome={false} unit="dollars per million Btu" selected={null} onSelect={() => {}} />);
  const names = [...container.querySelectorAll(".axis-label")].map((e) => ({ name: e.textContent!, x: Number(e.getAttribute("x")) }));
  unmount();
  vi.unstubAllGlobals();
  return names;
}

test.each([288, 328, 358, 398, 519, 520, 560, 568, 728, 736, 780, 984, 1192])(
  "seven years of months on a chart %i px wide are named without one name running into the next", (width) => {
    const names = axisNames(SEVEN_YEARS, width);
    expect(names.length).toBeGreaterThanOrEqual(2);
    // "Jan 2026" at 13 px is up to 58 px wide, in the fallback font.
    for (const [i, { name, x }] of names.slice(1).entries()) expect(x - names[i].x, `${names[i].name}, ${name}`).toBeGreaterThan(60);
  });

test("the axis names as many months as there is room for", () => {
  const names = (width: number, editions = SEVEN_YEARS) => axisNames(editions, width).map(({ name }) => name);
  expect(names(343)).toEqual(["Jan 2022", "Jan 2024", "Jan 2026"]);
  expect(names(728)).toEqual([2021, 2022, 2023, 2024, 2025, 2026, 2027].map((year) => `Jan ${year}`));
  expect(names(1192)).toHaveLength(14);
  // The sample's three years keep January and July, and January alone on a phone.
  expect(names(728, HENRY_HUB)).toEqual(["Jul 2025", "Jan 2026", "Jul 2026", "Jan 2027", "Jul 2027"]);
  expect(names(343, HENRY_HUB)).toEqual(["Jan 2026", "Jan 2027"]);
});
