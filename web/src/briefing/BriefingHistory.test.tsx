import { render, screen, within } from "@testing-library/react";
import { Site } from "../Site";
import { LatestBriefing } from "./LatestBriefing";
import type { Briefing } from "./briefing";
import APRIL_1 from "./fixtures/2026-04-01.json";
import APRIL_8 from "./fixtures/2026-04-08.json";

// The invented briefing of 8 April as scripts/briefing/corrections.py leaves it after a correction, a withdrawal, or
// with a series switched off (published.public_copy), served as the web server serves the public copy.
const FIRST = APRIL_8 as unknown as Briefing;
const CORRECTED: Briefing = {
  ...FIRST, version: 2,
  history: [{ version: 2, at: "2026-04-09T10:00:00+00:00", change: "corrected", note: "Storage ended below the average, not above." }],
  items: FIRST.items.map((item, n) => n === 0
    ? { ...item, sentences: [{ ...item.sentences[0], text: "US natural gas storage ended the winter below its five-year average." }] }
    : item),
};
const WITHDRAWN: Briefing = {
  ...FIRST, version: 3, items: [], documents: {},
  withdrawn: { reason: "It rested on a misread table.", at: "2026-04-10T09:00:00+00:00" },
  history: [...CORRECTED.history, { version: 3, at: "2026-04-10T09:00:00+00:00", change: "withdrawn", reason: "It rested on a misread table." }],
};
const WITHHELD: Briefing = {
  ...FIRST,
  items: FIRST.items.map((item, n) => n < 2 ? { id: item.id, day: item.day, topics: item.topics, region: item.region,
    withheld: "This item is not shown at present: it rests on data that is not on this site now.", sentences: [], claims: {}, figures: {} } : item),
};

const entry = (b: Briefing, more = {}) => ({ date: b.date, published_at: b.published_at, version: b.version, corrected: false,
  withdrawn: false, items: b.items.length, topics: [...new Set(b.items.flatMap(item => item.topics))].sort(), ...more });

/** The public copy: the day's current version, its earlier ones, and the list. */
function serve(current: Briefing, earlier: Briefing[] = [], listed: object = entry(current)) {
  const files: Record<string, unknown> = {
    "/api/briefings/index.json": { format: "briefings/1", briefings: [listed, entry(APRIL_1 as unknown as Briefing)] },
    "/api/briefings/2026-04-08.json": current,
    "/api/briefings/2026-04-01.json": APRIL_1,
    ...Object.fromEntries(earlier.map(b => [`/api/briefings/2026-04-08.v${b.version}.json`, b])),
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url in files ? Response.json(files[url])
    : new Response(null, { status: url.startsWith("/api/briefings/") ? 404 : 502 })));
}
afterEach(() => vi.unstubAllGlobals());

test("a corrected briefing says what changed and when, and links to the version before", async () => {
  serve(CORRECTED, [FIRST], entry(CORRECTED, { corrected: true }));
  render(<Site path="/briefings/2026-04-08" />);
  await screen.findByText("Version 1");
  const main = within(screen.getByRole("main"));
  expect(main.getByText("US natural gas storage ended the winter below its five-year average.", { exact: false })).toBeInTheDocument();
  expect(main.getByText("Corrected on 9 April 2026: Storage ended below the average, not above.")).toBeInTheDocument();
  expect(main.getByRole("link", { name: "Version 1" })).toHaveAttribute("href", "/briefings/2026-04-08/v1");
});

test("an earlier version opens at its own address, says it is not the current one, and keeps its own words", async () => {
  serve(CORRECTED, [FIRST]);
  render(<Site path="/briefings/2026-04-08/v1" />);
  await screen.findByText(/This is version 1/);
  const main = within(screen.getByRole("main"));
  expect(main.getByText(/This is version 1 of this briefing, which has changed since/)).toBeInTheDocument();
  expect(main.getByRole("link", { name: "Read the current version" })).toHaveAttribute("href", "/briefings/2026-04-08");
  expect(main.getAllByRole("article")[0]).toHaveTextContent("ended the winter above its five-year average");
});

test("a version that was never made reads as a day that never had a briefing", async () => {
  serve(CORRECTED, [FIRST]);
  render(<Site path="/briefings/2026-04-08/v7" />);
  expect(await screen.findByRole("heading", { level: 1, name: "No briefing for this day" })).toBeInTheDocument();
});

test("a withdrawn briefing shows only the notice and reason, the list says so, and Home and the topic pages leave it out", async () => {
  const listed = entry(WITHDRAWN, { withdrawn: true, items: 0, topics: [] });
  serve(WITHDRAWN, [FIRST, CORRECTED].map(b => ({ ...b, items: [], documents: {}, withdrawn: WITHDRAWN.withdrawn })), listed);
  const page = render(<Site path="/briefings/2026-04-08" />);
  await screen.findByText(/This briefing was withdrawn/);
  const main = within(screen.getByRole("main"));
  expect(main.getByText("This briefing was withdrawn on 10 April 2026: It rested on a misread table.")).toBeInTheDocument();
  expect(main.queryAllByRole("article")).toHaveLength(0);
  page.unmount();
  const list = render(<Site path="/briefings" />);
  const day = await screen.findByRole("link", { name: "8 April 2026" });
  expect(day.closest("li")).toHaveTextContent(/^8 April 2026 · withdrawn$/);
  list.unmount();
  // Home shows the briefing before it instead, and the gas page the newest one with gas: neither the withdrawn one.
  const home = render(<LatestBriefing />);
  expect(await screen.findByText("Briefing of 1 April 2026")).toBeInTheDocument();
  home.unmount();
  // The gas page has no other briefing with gas, so it shows none at all.
  const fetched = vi.mocked(fetch);
  fetched.mockClear();
  const gas = render(<LatestBriefing topic="gas" />);
  await vi.waitFor(() => expect(fetched).toHaveBeenCalledWith("/api/briefings/index.json"));
  await new Promise(resolve => setTimeout(resolve, 20));
  expect(gas.container).toBeEmptyDOMElement();
  expect(fetched).not.toHaveBeenCalledWith("/api/briefings/2026-04-08.json");
});

test("an item resting on a series switched off is a notice in its place, with no sources and no follow-up", async () => {
  serve(WITHHELD);
  const topic = render(<LatestBriefing topic="gas" />);
  const onTopic = await screen.findAllByRole("article");
  expect(onTopic.map(item => item.getAttribute("aria-label"))).toEqual(
    ["Gas · US: not shown at present", "Gas · US: not shown at present",
     "Electricity · Gas · UK: Ofgem's price cap for April to June 2026 is lower than the cap before it."]);
  topic.unmount();
  render(<Site path="/briefings/2026-04-08" />);
  const items = await screen.findAllByRole("article");
  expect(items).toHaveLength(3);
  for (const item of items.slice(0, 2)) {
    expect(item).toHaveTextContent("This item is not shown at present: it rests on data that is not on this site now.");
    expect(within(item).queryByText("Sources and quotes")).toBeNull();
    expect(within(item).queryByRole("button")).toBeNull();
  }
  expect(items[2]).toHaveTextContent("Ofgem's price cap");
});

test("a restored briefing's page still says it was withdrawn, and why, before it was brought back", async () => {
  const restored: Briefing = { ...FIRST, version: 4, history: [...WITHDRAWN.history,
    { version: 4, at: "2026-04-11T09:00:00+00:00", change: "restored", from_version: 1 }] };
  serve(restored, [FIRST]);
  render(<Site path="/briefings/2026-04-08" />);
  await screen.findByText("Version 1 brought back on 11 April 2026.");
  expect(screen.getByText("Withdrawn on 10 April 2026: It rested on a misread table.")).toBeInTheDocument();
  expect(screen.getByText("Corrected on 9 April 2026: Storage ended below the average, not above.")).toBeInTheDocument();
});
