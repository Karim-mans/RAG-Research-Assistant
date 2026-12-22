// The news meter on the Oil and Gas pages, from the file that the web server hands out beside the publications
// (scripts/news_attention/meter.py).
import { render, screen, within } from "@testing-library/react";
import { openPublication } from "../publication";
import { Site } from "../Site";

const FIXTURES = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" }) as Record<string, object>;

const OIL = {
  series: "BREPUUS", state: "shown", week: { from: "2026-12-07", to: "2026-12-13" },
  attention: { percentile: 81, level: "high" }, movement: { percentile: 22, level: "low" },
  price: { name: "Brent", unit: "dollars a barrel", percent: 1.2345, direction: "fell",
    previous: { on: "2026-12-05", value: 63.4 }, last: { on: "2026-12-12", value: 62.62 } },
  compared: 52, missing_of_last_12: 0,
  sentence: "There was more news than usual mentioning oil prices, but Brent moved less than usual; news did not necessarily cause the move.",
  method: "Each mark is the week's place among the 52 earlier complete weeks.",
  credit: "Source: U.S. Energy Information Administration (EIA), daily values through 12 December 2026",
};
const GAS = { ...OIL, series: "NGHHUUS", attention: { percentile: 50, level: "normal" }, movement: { percentile: 90, level: "high" },
  price: { ...OIL.price, name: "Henry Hub", unit: "dollars per million British thermal units", direction: "rose",
    previous: { on: "2026-12-05", value: 4.1 }, last: { on: "2026-12-12", value: 4.6 }, percent: 12.1951 },
  compared: 13, missing_of_last_12: 2,
  sentence: "There was a usual amount of news mentioning natural gas, and Henry Hub moved more than usual; news did not necessarily cause the move.",
  method: "Each mark is the week's place among the 13 earlier complete weeks.",
  credit: "Source: U.S. Energy Information Administration (EIA), daily values through 12 December 2026" };
const WAITING = { series: "NGHHUUS", state: "waiting", complete_weeks: 7, needed: 13 };
const CHECKED = "2026-12-21T03:40:00+00:00";

/** The web server, with these topics in the meter's file, or no such file. */
function serve(topics: Record<string, object> | null, checked: string | null = CHECKED) {
  const asked: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    asked.push(url);
    const name = url.split("/").at(-1)!;
    const found = url === "/api/news-attention.json" ? topics && { format: "news-meter/1", checked_at: checked, topics } :
      name === "current.json" ? { version: "one" } :
      url.startsWith("/api/forecasts/") ? FIXTURES[`../forecast/fixtures/${name}`] : null;
    return found ? Response.json(found) : new Response(null, { status: 404 });
  });
  openPublication();
  return asked;
}
beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-21T09:00:00Z") }));
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const meterOf = (name: RegExp) => screen.findByRole("region", { name });

test("the Oil page shows the week, both marks in words and numbers, the real change and what the meter rests on", async () => {
  serve({ oil: OIL, gas: GAS });
  render(<Site path="/oil" />);
  const meter = await meterOf(/News and the Brent price/);
  expect(meter).toHaveTextContent("Week of 7 to 13 December 2026");
  expect(meter).toHaveTextContent("Last checked 21 December 2026, 03:40 UTC");
  const marks = within(meter).getAllByRole("term").map(term => `${term.textContent}: ${term.nextElementSibling!.textContent}`);
  expect(marks).toEqual(["News attention: 81 of 100, high", "Price movement: 22 of 100, low"]);
  expect(meter).toHaveTextContent("Brent fell 1.2%, from $63.40 on 5 December 2026 to $62.62 on 12 December 2026, in dollars a barrel.");
  expect(meter).toHaveTextContent("Compared with 52 earlier complete weeks. None of the last 12 weeks is unavailable.");
  expect(meter).toHaveTextContent(OIL.sentence);
  expect(meter).toHaveTextContent("News did not necessarily cause the move, and the meter does not say that anyone overreacted.");
  expect(meter).toHaveTextContent("It measures news that mentions oil prices, not only news about them");
  expect(meter).not.toHaveTextContent("60%");
  expect(meter).toHaveTextContent(OIL.method);
  expect(meter).toHaveTextContent(OIL.credit);
  expect(within(meter).getByRole("link", { name: "The GDELT Project" })).toHaveAttribute("href", "https://www.gdeltproject.org/");
  expect(within(meter).getAllByRole("link")).toHaveLength(1);  // no article and no title
});

test("the Gas page shows gas, says its measure is only about 60% relevant, and names its missing weeks as unavailable", async () => {
  serve({ oil: OIL, gas: GAS });
  render(<Site path="/gas" />);
  const meter = await meterOf(/News and the Henry Hub price/);
  expect(meter).toHaveTextContent("Henry Hub rose 12.2%, from $4.10 on 5 December 2026 to $4.60 on 12 December 2026");
  expect(meter).toHaveTextContent("2 of the last 12 weeks are unavailable, so they are left out; they are not weeks without news.");
  expect(meter).toHaveTextContent("It measures news that mentions natural gas, not only news about it");
  expect(meter).toHaveTextContent("about 60% relevant");
  expect(meter).not.toHaveTextContent("Brent");
});

test("a waiting topic says how many weeks it has, while the other is shown", async () => {
  serve({ oil: OIL, gas: WAITING });
  const { unmount } = render(<Site path="/gas" />);
  const meter = await meterOf(/News and the Henry Hub price/);
  expect(meter).toHaveTextContent("The meter starts once 13 complete weeks are saved, so that a week can be compared with at least 12 before it. There are 7 so far.");
  expect(within(meter).queryAllByRole("term")).toHaveLength(0);
  expect(within(meter).getByRole("link", { name: "The GDELT Project" })).toBeInTheDocument();
  unmount();
  openPublication();
  render(<Site path="/oil" />);
  expect(await meterOf(/News and the Brent price/)).toHaveTextContent("81 of 100, high");
});

test("a meter not checked for more than 36 hours says it is late", async () => {
  serve({ oil: OIL }, "2026-12-19T20:59:00Z");
  render(<Site path="/oil" />);
  expect(await meterOf(/News and the Brent price/)).toHaveTextContent(
    "Late Its sources have not been checked for more than 36 hours. Week of 7 to 13 December 2026");
});

test.each([["no file", null], ["no topic, as before there is a history", {}],
  ["the topic left out, as when its prices are switched off", { gas: GAS }],
  ["a file of another form", { oil: { series: "BREPUUS" } }]])("with %s the Oil page has no meter and no error", async (_, topics) => {
  serve(topics);
  render(<Site path="/oil" />);
  await screen.findAllByRole("region", { name: /^Forecast accuracy/ });
  expect(screen.queryByRole("region", { name: /News and the/ })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

test.each(["/electricity", "/renewables"])("%s has no meter and never asks for its file", async path => {
  const asked = serve({ oil: OIL, gas: GAS });
  render(<Site path={path} />);
  await screen.findAllByRole("region", { name: /^Forecast accuracy/ });
  expect(screen.queryByRole("region", { name: /News and the/ })).toBeNull();
  expect(asked).not.toContain("/api/news-attention.json");
});

test.each(["/oil", "/gas"])("%s asks for the meter's file", async path => {
  const asked = serve({ oil: OIL, gas: GAS });
  render(<Site path={path} />);
  await screen.findByRole("region", { name: /News and the/ });
  expect(asked).toContain("/api/news-attention.json");
});
