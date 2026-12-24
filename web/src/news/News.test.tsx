import { render, screen, within } from "@testing-library/react";
import { openPublication } from "../publication";
import { Site } from "../Site";

const FORECASTS = import.meta.glob("../forecast/fixtures/*.json", { eager: true, import: "default" }) as Record<string, object>;
const item = (title: string, published_on: string, kind = "new", collected_on = "2026-12-20") => ({
  source_id: "eia_news", publisher: "EIA · Today in Energy", title, url: `https://www.eia.gov/${title.replaceAll(" ", "-")}`,
  published_on, class: kind, collected_on,
});

/** The web server with this news file, or none. */
function serve(news: { new: object[]; recent: object[] } | object | null, state = "partly_updated", checked_at = "2026-12-20T03:52:00Z") {
  const run = { state, checked_at, changed_at: "2026-12-20T04:40:00Z" };
  vi.stubGlobal("fetch", async (url: string) => {
    const name = url.split("/").at(-1)!;
    const found = url === "/api/status.json" ? { format: "section-status/1", sections: { news: run } } :
      name === "current.json" ? { version: "one" } :
      name === "news.json" ? news && { format: "news/1", built_at: "2026-12-20T04:40:00Z", ...news } :
      url.startsWith("/api/forecasts/") ? FORECASTS[`../forecast/fixtures/${name}`] : { available: false };
    return found ? Response.json(found) : new Response(null, { status: 404 });
  });
  openPublication();
}
beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-20T09:00:00Z") }));
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

const news = async () => within(await screen.findByRole("region", { name: "News from official publishers" }));

test.each(["/", "/gas", "/electricity", "/renewables"])("%s lists what was published, with publisher, date, link and the section's state", async path => {
  serve({ new: [item("Gas storage fell", "2026-12-19"), item("October outlook", "2026-10-06", "revised")],
    recent: [item("Older article", "2026-12-01")] });
  render(<Site path={path} />);
  const section = await news();
  const [first, second, ...others] = section.getAllByRole("listitem");
  expect(others).toEqual([]);
  expect(first).toHaveTextContent("EIA · Today in Energy · Published 19 December 2026");
  expect(within(first).getByRole("link", { name: /Gas storage fell/ })).toHaveAttribute("href", "https://www.eia.gov/Gas-storage-fell");
  expect(first).not.toHaveTextContent("Revised");
  expect(second).toHaveTextContent("Revised EIA · Today in Energy · Published 6 October 2026 · New text found 20 December 2026");
  expect(section.queryByText(/Nothing new/)).toBeNull();
  expect(await section.findByText(/Last checked/)).toHaveTextContent("Partly updated Some of its sources could not be checked.");
  // The list is the same everywhere, so no page may suggest that it was picked for its topic.
  expect(section.getByText(/on every subject this site follows/)).toBeVisible();
});

test("with nothing new it says so and shows the most recent items with their dates", async () => {
  serve({ new: [], recent: [item("Older article", "2026-12-01"), item("Late article", "2026-11-02", "collected_late")] });
  render(<Site path="/gas" />);
  const section = await news();
  expect(await section.findByText("Nothing new was found in the last update. The most recent items:")).toBeVisible();
  expect(section.getAllByRole("listitem").map(entry => entry.textContent)).toEqual([
    "EIA · Today in Energy · Published 1 December 2026Older article ↗", "EIA · Today in Energy · Published 2 November 2026Late article ↗"]);
});

test.each([
  ["failed", "2026-12-20T03:52:00Z", "Update failed"], ["nothing_new", "2026-12-18T03:52:00Z", "Late"],
])("after an update that is %s, checked at %s, it does not say that nothing new was found", async (state, checked_at, label) => {
  serve({ new: [], recent: [item("Older article", "2026-12-01")] }, state, checked_at);
  render(<Site path="/gas" />);
  const section = await news();
  expect(await section.findByText(label)).toBeVisible();
  expect(section.getByText("The most recent items:")).toBeVisible();
  expect(section.queryByText(/Nothing new/)).toBeNull();
});

test("with no items at all it says so", async () => {
  serve({ new: [], recent: [] });
  render(<Site path="/gas" />);
  expect((await news()).getByText("No news has been collected yet.")).toBeVisible();
});

describe("with EIA's items left out, as a data series is off the site", () => {
  const LEFT_OUT = "News from EIA is not shown on this site at present.";
  const other = { ...item("Price cap", "2026-12-01"), source_id: "ofgem", publisher: "Ofgem" };

  test("it says so beside the other publishers' news", async () => {
    serve({ new: [other], recent: [], withheld: ["EIA"] });
    render(<Site path="/" />);
    const section = await news();
    expect(section.getByText(LEFT_OUT)).toBeVisible();
    expect(section.getAllByRole("listitem")).toHaveLength(1);
    expect(await section.findByText(/Last checked/)).toHaveTextContent("Last change 20 December 2026");
  });

  test.each([[[other], 1], [[], 0]])("with nothing else new it neither says that nothing was found nor dates a change it does not show", async (recent, shown) => {
    serve({ new: [], recent, withheld: ["EIA"] });
    render(<Site path="/gas" />);
    const section = await news();
    expect(section.getByText(LEFT_OUT)).toBeVisible();
    expect(section.queryByText(/Nothing new|No news has been collected/)).toBeNull();
    expect(section.queryAllByText("The most recent items from other publishers:")).toHaveLength(shown);
    expect(section.queryAllByRole("listitem")).toHaveLength(shown);
    expect(await section.findByText(/Last checked/)).not.toHaveTextContent("Last change");
  });
});

describe("with a file whose items carry topics and a region", () => {
  const labelled = (title: string, topics: string[], region = "us", day = "2026-12-19") => ({ ...item(title, day), topics, region });
  const titles = (section: Awaited<ReturnType<typeof news>>) => section.queryAllByRole("link").map(link => link.textContent!.replace(" ↗", ""));
  const FILE = {
    labels: true, recent: [],
    new: [labelled("Gas storage fell", ["gas"]), labelled("Gas power grew", ["gas", "electricity"], "global"),
      labelled("UK wind farm approved", ["electricity", "renewables"], "uk"), labelled("Consumer prices rose", [])],
  };

  test.each([
    ["/", ["Gas storage fell", "Gas power grew", "UK wind farm approved", "Consumer prices rose"], "Official releases on every subject this site follows."],
    ["/gas", ["Gas storage fell", "Gas power grew"], "Official releases about gas."],
    ["/electricity", ["Gas power grew", "UK wind farm approved"], "Official releases about electricity."],
    ["/renewables", ["UK wind farm approved"], "Official releases about renewables."],
  ])("%s lists its own items and says what it lists", async (path, expected, words) => {
    serve(FILE);
    render(<Site path={path} />);
    const section = await news();
    expect(titles(section)).toEqual(expected);
    expect(section.getByText(new RegExp(words))).toBeVisible();
    if (path !== "/") expect(section.queryByText(/every subject/)).toBeNull();
  });

  test("each item says whether it is about the US, the UK or the world", async () => {
    serve(FILE);
    render(<Site path="/" />);
    const items = (await news()).getAllByRole("listitem");
    expect(items.map(entry => entry.querySelector(".stamp")!.textContent)).toEqual([
      "US · EIA · Today in Energy · Published 19 December 2026", "Global · EIA · Today in Energy · Published 19 December 2026",
      "UK · EIA · Today in Energy · Published 19 December 2026", "US · EIA · Today in Energy · Published 19 December 2026"]);
  });

  test("a topic with nothing new says so for itself and shows its own most recent items", async () => {
    serve({ ...FILE, new: [labelled("Consumer prices rose", [])],
      recent: [labelled("Solar output grew", ["electricity", "renewables"], "us", "2026-12-02"), labelled("Old gas article", ["gas"], "us", "2026-11-02")] });
    render(<Site path="/gas" />);
    const section = await news();
    expect(await section.findByText("Nothing new about gas was found in the last update. The most recent items:")).toBeVisible();
    expect(titles(section)).toEqual(["Old gas article"]);
  });

  test("a topic with no items at all says so for itself", async () => {
    serve({ ...FILE, new: [labelled("Consumer prices rose", [])] });
    render(<Site path="/gas" />);
    expect((await news()).getByText("No news about gas has been collected yet.")).toBeVisible();
  });

  test.each([["/", 10, "Item 1"], ["/gas", 10, "Item 11"]])("on a quiet night %s shows its newest ten", async (path, count, first) => {
    const recent = Array.from({ length: 22 }, (_, n) => labelled(`Item ${n + 1}`, n < 10 ? ["oil"] : ["gas"], "us", "2026-12-01"));
    serve({ labels: true, new: [], recent });
    render(<Site path={path} />);
    const shown = titles(await news());
    expect([shown.length, shown[0]]).toEqual([count, first]);
  });

  test("with EIA's items left out it claims nothing about the last update", async () => {
    serve({ labels: true, withheld: ["EIA"], new: [{ ...labelled("Price cap", []), source_id: "ofgem" }], recent: [] });
    render(<Site path="/gas" />);
    const section = await news();
    expect(section.getByText("News from EIA is not shown on this site at present.")).toBeVisible();
    expect(section.queryByText(/Nothing new|No news about/)).toBeNull();
    expect(await section.findByText(/Last checked/)).not.toHaveTextContent("Last change");
  });

  test.each([
    ["no topics", { ...item("Gas storage fell", "2026-12-19"), region: "us" }],
    ["an unknown region", labelled("Gas storage fell", ["gas"], "mars")],
  ])("an item with %s makes the list unreadable and not the page", async (_, broken) => {
    serve({ labels: true, new: [broken], recent: [] });
    render(<Site path="/gas" />);
    expect(await screen.findByText("Could not load the news. Please try again later.")).toBeVisible();
    expect(await screen.findByRole("region", { name: "Henry Hub natural gas spot price" })).toBeInTheDocument();
  });
});

test.each(["/gas", "/renewables"])("%s lists the news while its forecast files load, without them, and with its series off", async path => {
  serve({ new: [item("Gas storage fell", "2026-12-19")], recent: [] });
  const site = globalThis.fetch;
  const ids = ["NGHHUUS", "NGWGPUS", "RTEPGEN_US"];
  for (const index of ["pending", "missing", "off"]) {
    vi.stubGlobal("fetch", (url: string) => url.endsWith("/series.json") && index === "off"
      ? Promise.resolve(Response.json({ series: ids.map(id => ({ id, label: id, shown: false })) }))
      : !url.endsWith("/index.json") || index === "off" ? site(url)
      : index === "pending" ? new Promise(() => {}) : Promise.resolve(new Response(null, { status: 404 })));
    openPublication();
    const { unmount } = render(<Site path={path} />);
    expect((await news()).getByRole("link", { name: /Gas storage fell/ })).toBeVisible();
    if (index === "off") expect((await screen.findAllByText(/is not shown on this site at present/)).length).toBeGreaterThan(0);
    expect(screen.queryAllByRole("group", { name: /edition, / })).toHaveLength(0);
    unmount();
  }
});

test.each(["/", "/gas"])("%s from an older publication, without the file, works and has no news section", async path => {
  serve(null);
  render(<Site path={path} />);
  await screen.findByRole(path === "/" ? "textbox" : "region", { name: path === "/" ? /question/i : "Henry Hub natural gas spot price" });
  expect(screen.queryByText("News from official publishers")).toBeNull();
});

test("a file in another format is reported and leaves the rest of the page", async () => {
  serve({ format: "news/2" });
  render(<Site path="/gas" />);
  expect(await screen.findByText("Could not load the news. Please try again later.")).toBeVisible();
  expect(await screen.findByRole("region", { name: "Henry Hub natural gas spot price" })).toBeInTheDocument();
});

describe.each(["/", "/gas"])("on %s", path => {
  test.each([
    ["a null item", { new: [null], recent: [] }],
    ["an item without fields", { new: [], recent: [{}] }],
    ["a bad date", { new: [item("Gas storage fell", "19 December")], recent: [] }],
    ["a day that does not exist", { new: [item("Gas storage fell", "2026-13-45")], recent: [] }],
    ["no recent list", { new: [] }],
  ])("a file with %s is reported and leaves the rest of the page", async (_, file) => {
    serve(file);
    render(<Site path={path} />);
    expect(await screen.findByText("Could not load the news. Please try again later.")).toBeVisible();
    expect(screen.queryByText(/Invalid Date/)).toBeNull();
    expect(await screen.findByRole(path === "/" ? "textbox" : "region",
      { name: path === "/" ? /question/i : "Henry Hub natural gas spot price" })).toBeInTheDocument();
  });
});

describe("on the Economy pages", () => {
  const about = (title: string, topics: string[], source_id = "ons") =>
    ({ ...item(title, "2026-12-19"), source_id, publisher: "Office for National Statistics", economy_topics: topics });

  test.each(["/inflation", "/interest-rates"])("%s shows the shared list while the items carry no topics", async path => {
    serve({ new: [item("Gas storage fell", "2026-12-19")], recent: [] });
    render(<Site path={path} />);
    const section = await news();
    expect(section.getByRole("link", { name: /Gas storage fell/ })).toBeVisible();
    expect(section.getByText(/on every subject this site follows/)).toBeVisible();
  });

  test.each([
    ["/inflation", "about inflation", ["Consumer price inflation, UK: November 2026", "Fed holds rates as inflation eases"]],
    ["/interest-rates", "about interest rates", ["FOMC policy statement", "Fed holds rates as inflation eases"]],
    ["/gas", "on every subject this site follows", ["Consumer price inflation, UK: November 2026", "FOMC policy statement",
      "Fed holds rates as inflation eases", "Gas storage fell"]],
  ])("%s lists its own items once they carry topics", async (path, words, titles) => {
    serve({ economy_topics: true, new: [
      about("Consumer price inflation, UK: November 2026", ["inflation"]), about("FOMC policy statement", ["interest_rates"], "fed"),
      about("Fed holds rates as inflation eases", ["inflation", "interest_rates"], "fed"),
      { ...item("Gas storage fell", "2026-12-19"), economy_topics: [] },
    ], recent: [] });
    render(<Site path={path} />);
    const section = await news();
    expect(section.getByText(new RegExp(`Official releases ${words}`))).toBeVisible();
    expect(section.getAllByRole("link").map(link => link.textContent!.replace(" ↗", ""))).toEqual(titles);
  });

  test("a quiet night shows the page's own recent items, and says when it has none", async () => {
    serve({ economy_topics: true, new: [], recent: [about("Consumer price inflation, UK: October 2026", ["inflation"])] });
    render(<Site path="/inflation" />);
    expect(await (await news()).findByText("Nothing new about inflation was found in the last update. The most recent items:")).toBeVisible();
    document.body.innerHTML = "";
    openPublication();
    render(<Site path="/interest-rates" />);
    expect((await news()).getByText("No news about interest rates has been collected yet.")).toBeVisible();
  });

  test("a file with topics that an item lacks is reported", async () => {
    serve({ economy_topics: true, new: [item("Gas storage fell", "2026-12-19")], recent: [] });
    render(<Site path="/inflation" />);
    expect(await screen.findByText("Could not load the news. Please try again later.")).toBeVisible();
  });

  test.each(["/inflation", "/interest-rates"])("%s links to the energy pages whose forecasts bear on it", async path => {
    serve({ new: [], recent: [] });
    render(<Site path={path} />);
    const related = await screen.findByRole("region", { name: "Related energy forecasts" });
    expect(within(related).getAllByRole("link").map(link => [link.textContent, link.getAttribute("href")]))
      .toEqual([["Oil", "/oil"], ["Gas", "/gas"]]);
  });
});
