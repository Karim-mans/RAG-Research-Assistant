// Whole visitor journeys across the site, each followed end to end on the fake site (tests/fake_site.py; no API keys,
// no paid calls), on computer and phone sizes, once by keyboard alone, and again in each state the site can be in:
// the API stopped for the nightly update, briefing publishing off, one data series off, a quiet day with and without a
// published briefing, the news meter shown, waiting or dropped, and the energy news labels on while the Economy topics
// stay off. A journey may end in an honest empty state, but never at a dead end: every page it reaches has its title,
// fits the screen, raises no error and offers a way onward.
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { test } from "./visitor";

const PAUSED = /paused for the nightly update\. It should be back at about 05:05 UTC/;

type State = {
  name: string;
  /** Briefings published (the invented ones in web/src/briefing/fixtures). */
  published: boolean;
  /** The night's briefing state, for a quiet day. */
  night?: "nothing_new";
  paused?: boolean;
  /** Take the journey's own series off the site. */
  seriesOff?: boolean;
  meter?: "shown" | "waiting";
  labels?: boolean;
};

const STATES: State[] = [
  { name: "as usual", published: true },
  { name: "with briefing publishing off", published: false },
  { name: "with the API stopped", published: true, paused: true },
  { name: "with one series off", published: true, seriesOff: true },
  { name: "on a quiet day with the last briefing kept", published: true, night: "nothing_new" },
  { name: "on a quiet day with no briefing published", published: false, night: "nothing_new" },
  { name: "with the news meter shown", published: true, meter: "shown" },
  { name: "with the news meter waiting for weeks", published: true, meter: "waiting" },
  { name: "with news labels on and Economy topics off", published: true, labels: true },
];

const site = async (request: APIRequestContext, action: string) =>
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);

/** A visitor's page in the given state, offline: an outlet or publisher the journey leaves for answers with a stand-in
 * page, so leaving the site can be checked by where the browser went. Returns the page's errors. */
async function open(page: Page, request: APIRequestContext, state: State, series: string) {
  if (state.published) await site(request, "briefings/publishing/on");
  if (state.night) await site(request, `briefings/night/${state.night}`);
  if (state.seriesOff) await site(request, `series/off/${series}`);
  await page.context().route(/^https?:\/\/(?!127\.0\.0\.1)/, async route => {
    if (route.request().resourceType() === "document") await route.fulfill({ contentType: "text/html", body: "<title>Outside</title><h1>Outside page</h1>" });
    else await route.abort();
  });
  if (state.paused) {
    // As paused.spec.ts: the web server answers the API for it, and still hands out its own files.
    await page.route(/\/api\/(?!forecasts\/|status\.json|headlines\.json|news-attention\.json|briefings\/)/, route =>
      route.fulfill({ status: 503, json: { status: "paused",
        message: "This part of the site is paused for the nightly update. It should be back at about 05:05 UTC." } }));
  }
  if (state.meter) {
    await page.route("**/api/news-attention.json", route => route.fulfill({ json: {
      format: "news-meter/1", checked_at: new Date(Date.now() - 3600_000).toISOString(),
      topics: state.meter === "shown" ? { oil: METER_OIL } : { oil: { series: "BREPUUS", state: "waiting", complete_weeks: 7, needed: 13 } } } }));
  }
  if (state.labels) {
    // What main publishes once SHOW_LABELS is on (scripts/daily/news.py) while SHOW_ECONOMY_TOPICS stays off.
    await page.route("**/news.json", async route => {
      const response = await route.fetch();
      const file = await response.json();
      const label = (item: { source_id: string }) => ({ ...item, ...LABELS[item.source_id] ?? { topics: [], region: "global" } });
      await route.fulfill({ response, json: { ...file, labels: true, new: file.new.map(label), recent: file.recent.map(label) } });
    });
  }
  const problems: string[] = [];
  page.on("pageerror", error => problems.push(error.message));
  return problems;
}

const LABELS: Record<string, { topics: string[]; region: string }> = {
  eia_news: { topics: ["gas"], region: "us" },
  ons: { topics: [], region: "uk" },
};

const METER_OIL = {
  series: "BREPUUS", state: "shown", week: { from: "2026-03-30", to: "2026-04-05" },
  attention: { percentile: 81, level: "high" }, movement: { percentile: 22, level: "low" },
  price: { name: "Brent", unit: "dollars a barrel", percent: 1.2, direction: "fell",
    previous: { on: "2026-03-27", value: 63.4 }, last: { on: "2026-04-03", value: 62.62 } },
  compared: 52, missing_of_last_12: 0,
  sentence: "There was more news than usual mentioning oil prices, but Brent moved less than usual; news did not necessarily cause the move.",
  method: "Each mark is the week's place among the 52 earlier complete weeks.",
  credit: "Source: U.S. Energy Information Administration (EIA), daily values through 3 April 2026",
};

/** Put the site back as every other spec expects it: publishing off, every series on, the night as a good run. */
async function reset(request: APIRequestContext) {
  await site(request, "briefings/publishing/off");
  for (const series of ["NGHHUUS", "BREPUUS", "RNGWHHD", "HMT_CPI_Q4"]) await site(request, `series/on/${series}`);
}

/** A page reached on the way: one title, the footer's credit, nothing broken, nothing wider than the screen. */
async function arrived(page: Page, problems: string[]) {
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expect(page.getByRole("heading", { level: 1 })).not.toHaveText("Page not found");
  await expect(page.getByRole("contentinfo")).toContainText("Not financial advice.");
  await expect(page.getByText(/^Loading/)).toHaveCount(0);
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  expect(problems).toEqual([]);
}

/** Follow a link or press a button: by mouse or tap, or by the keyboard alone, tabbing to it from where the focus is. */
async function press(page: Page, target: Locator, keyboard: boolean) {
  await expect(target).toBeVisible();
  if (!keyboard) return target.click();
  await reach(page, target);
  await page.keyboard.press("Enter");
}

/** Move the focus to an element with the Tab key alone, as a keyboard visitor does. */
async function reach(page: Page, target: Locator) {
  for (let tabs = 0; tabs < 600; tabs++) {
    if (await target.evaluate(element => element === document.activeElement)) return;
    await page.keyboard.press("Tab");
  }
  throw new Error(`Could not reach ${target} by the Tab key`);
}

/** Home to a briefing item and out to its source; with none published, Home and the list say so and lead on. */
async function briefingJourney(page: Page, state: State, keyboard: boolean, problems: string[]) {
  await page.goto("/");
  await arrived(page, problems);
  const briefing = page.getByRole("region", { name: "Energy briefing" });
  if (!state.published) {
    await expect(page.locator(".move").first()).toBeVisible();
    await expect(briefing).toHaveCount(0);
    await page.goto("/briefings");
    await arrived(page, problems);
    await expect(page.getByText("No briefing has been published yet.")).toBeVisible();
    await press(page, page.getByRole("main").getByRole("link", { name: "See the latest changes" }), keyboard);
    await expect(page).toHaveURL(/\/latest$/);
    return arrived(page, problems);
  }
  await expect(briefing).toContainText("Briefing of 8 April 2026");
  if (state.night) await expect(briefing).toContainText(/Sources were checked on .* and nothing important was new\. This is the last briefing, from 8 April 2026\./);
  const items = briefing.getByRole("article");
  await expect(items.first()).toBeVisible();
  // The gas item rests on EIA's news, which goes with Henry Hub when that series is off.
  if (state.seriesOff) await expect(briefing.getByRole("article", { name: /not shown at present$/ }).first()).toBeVisible();
  const item = items.filter({ has: page.getByText("Sources and quotes") }).first();
  await press(page, item.getByText("Sources and quotes"), keyboard);
  const source = item.getByRole("listitem").getByRole("link").first();
  const href = await source.getAttribute("href");
  const title = await source.textContent();
  expect(href).toMatch(/^https:\/\//);
  // The briefing's own page has the same item, its date and its sources open.
  await press(page, briefing.getByRole("link", { name: "Open this briefing’s own page" }), keyboard);
  await expect(page).toHaveURL(/\/briefings\/2026-04-08$/);
  await arrived(page, problems);
  await expect(page.getByText(/^Published 8 April 2026, \d\d:\d\d UTC, from documents and figures published up to/)).toBeVisible();
  const own = page.getByRole("link", { name: title!, exact: true }).first();
  await expect(own).toHaveAttribute("href", href!);
  // A source opens in a tab of its own; the visitor goes there and lands on the publisher's page.
  const [outside] = await Promise.all([page.context().waitForEvent("page"), press(page, own, keyboard)]);
  await outside.waitForLoadState();
  expect(outside.url()).toBe(href);
  await outside.close();
}

/** Oil to the replay to the Explorer to an investigation of the move. */
async function oilJourney(page: Page, state: State, keyboard: boolean, problems: string[]) {
  await page.goto("/oil");
  await arrived(page, problems);
  await expect(page.getByRole("group", { name: /^April 2026 edition, / }).first()).toBeVisible();
  const meter = page.getByRole("region", { name: /News and the Brent price/ });
  // Dropped (the fake site's file holds no topic), waiting for weeks, or shown: none of them stops the journey.
  if (state.meter === "shown") await expect(meter).toContainText("Week of 30 March to 5 April 2026");
  else if (state.meter === "waiting") await expect(meter).toContainText("The meter starts once 13 complete weeks are saved");
  else await expect(meter).toHaveCount(0);
  const replay = page.getByRole("link", { name: "Replay how its forecast moved" });
  if (state.seriesOff) {
    // Brent is off: WTI stays, which has no replay, so the visitor goes to the Explorer instead.
    await expect(page.getByText(/Brent crude oil spot price is not shown on this site at present/)).toBeVisible();
    await expect(replay).toHaveCount(0);
    await press(page, page.getByRole("link", { name: /^Open WTI .* in the Forecast Explorer$/ }), keyboard);
    await expect(page).toHaveURL(/\/forecasts\?series=WTIPUUS/);
    await arrived(page, problems);
    return expect(page.getByRole("group", { name: /WTI/ }).first()).toBeVisible();
  }
  await press(page, replay.first(), keyboard);
  await expect(page).toHaveURL(/\/replay\?series=BREPUUS/);
  await arrived(page, problems);
  const step = page.getByRole("region", { name: "This step", exact: true });
  const onward = step.getByRole("link", { name: /^(Investigate the .* revision|Compare it with the .* edition)$/ });
  for (let next = 0; next < 3 && !await onward.count(); next++) {
    await press(page, page.getByRole("button", { name: "Next", exact: true }), keyboard);
  }
  await press(page, onward, keyboard);
  await expect(page).toHaveURL(/\/forecasts\?series=BREPUUS&edition=.*&overlays=/);
  await arrived(page, problems);
  const inquiry = page.getByRole("region", { name: "Investigation" });
  if (state.paused) return expect(inquiry).toHaveText(PAUSED);
  const start = inquiry.getByRole("button", { name: "Investigate this change" });
  const answer = inquiry.getByRole("article", { name: "Answer" });
  await expect(start.or(answer)).toBeVisible();
  if (await start.isVisible()) await press(page, start, keyboard);
  await expect(answer).toContainText(/Using documents up to/, { timeout: 15_000 });
  await expect(answer.getByRole("link").first()).toHaveAttribute("href", /^https:\/\//);
  await arrived(page, problems);
}

/** Inflation to how past forecasts did, and out to the published figures they rest on. */
async function inflationJourney(page: Page, state: State, keyboard: boolean, problems: string[]) {
  await page.goto("/inflation");
  await arrived(page, problems);
  const uk = page.getByRole("region", { name: "United Kingdom" });
  const us = page.getByRole("region", { name: "United States" });
  await expect(uk.getByRole("link", { name: "released on 7 April 2026" })).toHaveAttribute("href", /ons\.gov\.uk/);
  const ukAccuracy = uk.getByRole("table", { name: /^How past independent forecasts of UK inflation did/ });
  if (state.seriesOff) {
    await expect(uk.getByText(/Independent forecasts of UK inflation is not shown on this site at present/)).toBeVisible();
    await expect(ukAccuracy).toHaveCount(0);
  } else {
    await expect(ukAccuracy).toBeVisible();
    await expect(uk.getByRole("link", { name: "the Treasury’s file of averages" })).toHaveAttribute("href", /^https:\/\/[^/]*gov\.uk\//);
  }
  await expect(us.getByRole("table", { name: /^How past EIA forecasts of US consumer price inflation did/ })).toBeVisible();
  if (state.labels) {
    // Energy labels on, Economy topics off: this page cannot pick its own items, so it lists every subject's.
    const news = page.getByRole("region", { name: "News from official publishers" });
    await expect(news).toContainText("Official releases on every subject this site follows.");
    await expect(news.getByRole("listitem")).toHaveCount(2);
  }
  // Out to the file the scored forecasts come from: the Treasury's averages, or with those off the BLS series.
  const source = state.seriesOff ? us.getByRole("link", { name: "The BLS series" })
    : uk.getByRole("link", { name: "the Treasury’s file of averages" });
  const href = await source.getAttribute("href");
  expect(href).toMatch(/^https:\/\/[^/]*(bls\.gov|gov\.uk)\//);
  await press(page, source, keyboard);
  await expect(page).toHaveURL(href!);
  await expect(page.getByRole("heading", { name: "Outside page" })).toBeVisible();
}

/** An energy page's headline out to its outlet; with the daily prices off the strip goes, and the page still leads on. */
async function headlineJourney(page: Page, state: State, keyboard: boolean, problems: string[]) {
  await page.goto("/gas");
  await arrived(page, problems);
  const strip = page.getByRole("region", { name: "Headlines from other outlets" });
  const news = page.getByRole("region", { name: "News from official publishers" });
  if (state.labels) {
    await expect(news).toContainText("Official releases about gas.");
    await expect(news.getByRole("listitem")).toHaveCount(1);
    await expect(news.getByRole("listitem")).toContainText("US · EIA · Today in Energy · Published 7 April 2026");
  } else if (!state.seriesOff) {
    await expect(news.getByRole("listitem")).toHaveCount(2);
  }
  if (state.seriesOff) {
    await expect(strip).toHaveCount(0);
    return expect(page.getByRole("link", { name: /in the Forecast Explorer$/ }).first()).toBeVisible();
  }
  await expect(strip).toContainText(/Last checked \d+ \w+ \d{4}, \d\d:\d\d UTC/);
  const headline = strip.getByRole("link").first();
  const href = await headline.getAttribute("href");
  await press(page, headline, keyboard);
  await expect(page).toHaveURL(href!);
  await expect(page.getByRole("heading", { name: "Outside page" })).toBeVisible();
}

/** A question in the Research Assistant, answered with a source to open. */
async function askJourney(page: Page, state: State, keyboard: boolean, problems: string[]) {
  await page.goto("/ask");
  await arrived(page, problems);
  if (state.paused) {
    await expect(page.getByRole("main").getByRole("status")).toHaveText(PAUSED);
    // The shared answers it would lead to say the same, and the rest of the site still opens from the menu.
    return expect(page.getByRole("navigation", { name: "Site" })).toBeVisible();
  }
  if (state.seriesOff) await expect(page.getByText(/EIA's reports are not available here at present/)).toBeVisible();
  const field = page.getByLabel("Your question");
  if (keyboard) {
    await reach(page, field);
    await page.keyboard.type("How much gas was in US storage in March?");
  } else {
    await field.fill("How much gas was in US storage in March?");
  }
  await press(page, page.getByRole("button", { name: "Ask", exact: true }), keyboard);
  const answer = page.getByRole("article", { name: "Answer" });
  if (state.seriesOff) {
    // The fake assistant always cites EIA, whose reports go with the daily prices: the answer is held back, and says
    // why, and the visitor can ask again or browse what others asked.
    await expect(page.getByText(/^This answer is not shown at present: a data series was taken off this site/)).toBeVisible({ timeout: 15_000 });
    await expect(answer).toHaveCount(0);
    await expect(page.getByLabel("Your question")).toBeEnabled();
    return expect(page.getByRole("navigation", { name: "Site" }).getByRole("link", { name: "Shared Research", includeHidden: true })).toHaveCount(1);
  }
  await expect(answer).toBeVisible({ timeout: 15_000 });
  await expect(answer.getByRole("link").first()).toHaveAttribute("href", /^https:\/\//);
  await expect(page.getByRole("link", { name: "Link to this answer" })).toHaveAttribute("href", /^\/answers\//);
  await arrived(page, problems);
}

const JOURNEYS = [
  { name: "Home to a briefing item to its source", series: "NGHHUUS", follow: briefingJourney },
  { name: "Oil to the replay to the Explorer to an investigation", series: "BREPUUS", follow: oilJourney },
  { name: "Inflation to how past forecasts did to its sources", series: "HMT_CPI_Q4", follow: inflationJourney },
  { name: "a headline out to its outlet", series: "RNGWHHD", follow: headlineJourney },
  { name: "a question in the Research Assistant", series: "RNGWHHD", follow: askJourney },
];

test.afterEach(({ request }) => reset(request));

for (const journey of JOURNEYS) {
  test.describe(journey.name, () => {
    for (const state of STATES) {
      test(state.name, async ({ page, request }) => {
        const problems = await open(page, request, state, journey.series);
        await journey.follow(page, state, false, problems);
      });
    }

    test("by keyboard alone", async ({ page, request }, info) => {
      test.skip(info.project.name === "phone", "A phone has no keyboard; the desktop size is the keyboard visitor's.");
      const problems = await open(page, request, STATES[0], journey.series);
      await journey.follow(page, STATES[0], true, problems);
    });
  });
}

// The addresses the site had before the menu was grouped and the new pages came: each still opens its own page, with
// or without a slash at its end, and a shared Explorer, replay or answer address keeps what it holds.
const OLD_ADDRESSES: [string, RegExp][] = [
  ["/", /How energy forecasts change/], ["/forecasts", /Forecast Explorer/], ["/latest", /Latest changes/],
  ["/ask", /research assistant/i], ["/answers", /Shared answers/], ["/sources", /Sources/], ["/how-it-works", /How It Works/],
  ["/mcp-server", /Use the archive from your AI assistant/], ["/privacy", /Privacy/], ["/dashboard", /Dashboard/], ["/answers/shared-example", /storage/],
  ["/forecasts?series=NGHHUUS&edition=2026-04&point=2027-12", /Forecast Explorer/],
  ["/replay?series=BREPUUS&month=2026-03&step=2026-02", /replay/i],
];

for (const [address, title] of OLD_ADDRESSES) {
  for (const written of new Set([address, address.replace(/^([^?]*?)\/?(\?|$)/, (_, path, rest) => `${path}/${rest}`)])) {
    test(`the old address ${written} still opens its page`, async ({ page }) => {
      const problems: string[] = [];
      page.on("pageerror", error => problems.push(error.message));
      await page.goto(written);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(title);
      await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
      if (written.includes("point=2027-12")) await expect(page.getByRole("region", { name: "Point details" })).toContainText("December 2027");
      expect(problems).toEqual([]);
    });
  }
}

// Every link between the site's own pages leads to a page, with briefings published so their links are there too.
test("every link from one page of the site to another opens a page", async ({ page, request }) => {
  test.setTimeout(240_000);
  await site(request, "briefings/publishing/on");
  const starts = ["/", "/oil", "/gas", "/electricity", "/renewables", "/inflation", "/interest-rates", "/forecasts",
    "/latest", "/replay", "/ask", "/answers", "/answers/shared-example", "/sources", "/how-it-works", "/mcp-server",
    "/privacy", "/briefings", "/briefings/2026-04-08"];
  const found = new Map<string, string>();
  for (const start of starts) {
    await page.goto(start);
    await page.waitForLoadState("networkidle");
    for (const href of await page.locator("a[href^='/']").evaluateAll(links => links.map(link => link.getAttribute("href")!))) {
      const { pathname, search } = new URL(href, "http://site");
      // The MCP endpoint and the API are not pages.
      if (pathname.startsWith("/api/") || pathname === "/mcp") continue;
      if (!found.has(pathname + search)) found.set(pathname + search, start);
    }
  }
  const broken: string[] = [];
  for (const [address, from] of found) {
    await page.goto(address);
    const title = page.getByRole("heading", { level: 1 });
    await expect(title).toHaveCount(1);
    const text = await title.textContent();
    if (/not found|No briefing for this day/i.test(text ?? "")) broken.push(`${address} (linked from ${from}): ${text}`);
    else if (await page.getByRole("main").getByRole("alert").count()) {
      broken.push(`${address} (linked from ${from}): ${await page.getByRole("main").getByRole("alert").first().textContent()}`);
    }
  }
  expect(broken).toEqual([]);
  expect(found.size).toBeGreaterThan(20);
});
