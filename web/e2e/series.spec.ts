// A data series taken off the site while pages are open, and put back (scripts/deploy/cli.py, `series off`). The fake site
// publishes as the server does, and nothing restarts.
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./visitor";

const site = async (request: APIRequestContext, action: string) =>
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);
const chart = (page: Page, name: RegExp) => page.getByRole("group", { name });
const NOT_SHOWN = /Henry Hub natural gas spot price is not shown on this site at present/;

test.beforeEach(({ request }) => site(request, "switch/fixture"));
test.afterEach(async ({ request }) => {
  await site(request, "series/on/NGHHUUS");
  await site(request, "series/on/RNGWHHD");
  await site(request, "series/on/BREPUUS");
  await site(request, "series/on/HMT_CPI_Q4");
  await site(request, "series/on/CICPIUS");
  await site(request, "series/on/CUUR0000SA0");
  await site(request, "series/on/DPCERG");
  await site(request, "series/on/DPCCRG");
});

test("an open page drops a series taken off the site once the visitor comes back, and shows it again after", async ({ page, request }) => {
  const problems: string[] = [];
  page.on("pageerror", error => problems.push(error.message));
  await page.goto("/forecasts?series=NGHHUUS");
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  await site(request, "series/off/NGHHUUS");
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByRole("status").filter({ hasText: NOT_SHOWN })).toBeVisible();
  await expect(chart(page, /Henry Hub/)).toHaveCount(0);
  await page.getByLabel("Series").selectOption("BREPUUS");
  await expect(chart(page, /Brent/)).toBeVisible();
  for (const path of ["/", "/latest", "/gas"]) {
    await page.goto(path);
    await expect(page.getByRole("status").filter({ hasText: /not shown on this site at present/ })).toBeVisible();
    // A title can state the price too, so EIA's news goes with the series. The fixture has no new documents.
    if (path !== "/latest") await expect(page.getByText("News from EIA is not shown on this site at present.")).toBeVisible();
    await expect(page.getByRole("group", { name: /edition, / }).first()).toBeVisible();
    await expect(chart(page, /Henry Hub/)).toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveCount(0);
  }
  await site(request, "series/on/NGHHUUS");
  await page.goto("/gas");
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  expect(problems).toEqual([]);
});

test("with Brent taken off the site, WTI takes its place in Latest changes and stays on the Oil page", async ({ page, request }) => {
  const card = (name: RegExp) => page.getByRole("article", { name });
  await page.goto("/latest");
  await expect(card(/^Brent crude oil/).first()).toContainText("In the same outlook: WTI");
  await expect(card(/^WTI crude oil/)).toHaveCount(0);
  await site(request, "series/off/BREPUUS");
  await page.reload();
  await expect(card(/^WTI crude oil/).first()).toBeVisible();
  await expect(card(/^Brent crude oil/)).toHaveCount(0);
  await expect(page.locator("#moves")).not.toContainText("In the same outlook");
  await page.goto("/oil");
  await expect(chart(page, /WTI crude oil/)).toBeVisible();
  await expect(page.getByText(/Brent crude oil spot price is not shown on this site at present/)).toBeVisible();
});

test("the assistant says what it cannot read, hides the answers that read it, and shows them again after", async ({ page, request }) => {
  await page.goto("/answers/shared-example");
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer).toBeVisible();
  await site(request, "series/off/RNGWHHD");
  await page.reload();
  await expect(page.getByText(/answer is not shown at present/)).toBeVisible();
  await expect(answer).toHaveCount(0);
  await page.goto("/ask");
  await expect(page.getByText(/EIA's reports are not available here at present/)).toBeVisible();
  await expect(page.getByLabel("Your question")).toBeEnabled();
  await page.goto("/latest");
  await expect(page.getByText(/Investigations are paused/).first()).toBeVisible();
  await expect(page.getByRole("group", { name: /edition, / }).first()).toBeVisible();
  await expect(page.getByRole("link", { name: /full investigation/ })).toHaveCount(0);
  await site(request, "series/on/RNGWHHD");
  await page.reload();
  await expect(page.getByRole("link", { name: /full investigation/ }).first()).toBeVisible();
  await expect(page.getByText(/Investigations are paused/)).toHaveCount(0);
  await page.goto("/answers/shared-example");
  await expect(answer).toBeVisible();
  await page.goto("/ask");
  await expect(page.getByText(/EIA's reports are not available here/)).toHaveCount(0);
});

test("the daily prices carry EIA's dated credit, and the chart stays when they are taken off", async ({ page, request }) => {
  await page.goto("/forecasts?series=NGHHUUS&reveal=1");
  await expect(page.getByText(/\(EIA\), daily values through \d+ \w+ 2026/)).toBeVisible();
  await site(request, "series/off/RNGWHHD");
  await page.reload();
  await expect(page.getByText(/Daily Henry Hub natural gas spot price is not shown on this site at present/)).toBeVisible();
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  await expect(page.getByText(/daily values through/)).toHaveCount(0);
});

test("the Inflation page opens from the Economy menu, and its forecasts can be taken off without touching the energy pages", async ({ page, request }) => {
  const problems: string[] = [];
  page.on("pageerror", error => problems.push(error.message));
  await page.goto("/");
  const menu = page.getByRole("button", { name: "Menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("button", { name: "Economy" }).click();
  await page.getByRole("link", { name: "Inflation", exact: true }).click();
  await expect(page).toHaveURL(/\/inflation$/);
  await expect(chart(page, /UK inflation/)).toBeVisible();
  await expect(page.getByRole("img", { name: /^Forecast for Q4 2026: average 2\.4%/ })).toBeVisible();
  await expect(page.getByRole("link", { name: "released on 7 April 2026" })).toHaveAttribute("href", /ons\.gov\.uk/);
  await expect(page.getByText(/not the government’s own forecasts/)).toBeVisible();
  await site(request, "series/off/HMT_CPI_Q4");
  await page.reload();
  await expect(page.getByText(/Independent forecasts of UK inflation is not shown on this site at present/)).toBeVisible();
  await expect(chart(page, /UK inflation/)).toBeVisible();
  await expect(page.getByRole("region", { name: "United Kingdom" }).getByRole("table")).toHaveCount(0);
  await expect(page.getByRole("table", { name: /Expected rise in consumer prices in the fourth quarter/ })).toHaveCount(0);
  await page.goto("/gas");
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  expect(problems).toEqual([]);
});

test("the US part has its own chart, opens on its cells, and each of its two sources can be taken off alone", async ({ page, request }) => {
  const problems: string[] = [];
  page.on("pageerror", error => problems.push(error.message));
  await page.goto("/inflation");
  const us = page.getByRole("region", { name: "United States" });
  await expect(us.getByRole("group", { name: /April 2026 edition, yearly change in US consumer prices/ })).toBeVisible();
  await expect(us.getByRole("link", { name: "released on 11 March 2026" })).toHaveAttribute("href", /bls\.gov/);
  await expect(us.getByText(/not the PCE measure/)).toBeVisible();
  // The Fed's PCE projections are a table of their own, never a line on the consumer price chart.
  await expect(us.getByRole("table", { name: "Median projection of PCE inflation, fourth quarter on fourth quarter" })).toBeVisible();
  await expect(us.getByRole("group", { name: /consumer prices, per cent/ })).toHaveCount(1);
  await expect(us.getByText(/No rate is shown for October 2025/)).toBeVisible();
  await us.getByText("Every month’s rate and the cells it comes from").click();
  await expect(us.getByRole("row", { name: /February 2026 3\.3% published figure/ })).toBeVisible();
  // The page itself never scrolls sideways, on a phone either.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await site(request, "series/off/CICPIUS");
  await page.reload();
  await expect(us.getByText(/EIA’s forecast of US consumer prices is not shown on this site at present/)).toBeVisible();
  await expect(us.getByRole("group", { name: /US inflation/ })).toBeVisible();
  await site(request, "series/on/CICPIUS");
  await site(request, "series/off/CUUR0000SA0");
  await page.reload();
  await expect(us.getByText(/US consumer price inflation is not shown on this site at present/)).toBeVisible();
  await expect(us.getByRole("group", { name: /April 2026 edition/ })).toBeVisible();
  await expect(page.getByRole("region", { name: "United Kingdom" }).getByRole("group", { name: /UK inflation/ })).toBeVisible();
  expect(problems).toEqual([]);
});

test("each PCE measure has its own chart and table, and taking one off removes both and leaves the rest", async ({ page, request }) => {
  await page.goto("/inflation");
  const us = page.getByRole("region", { name: "United States" });
  const pceChart = us.getByRole("group", { name: /^US PCE inflation, / });
  const pceTable = us.getByRole("table", { name: /^Rise in PCE prices in the fourth quarter/ });
  const coreChart = us.getByRole("group", { name: /^US PCE inflation excluding food and energy, / });
  const coreTable = us.getByRole("table", { name: /^Rise in PCE prices excluding food and energy in the fourth quarter/ });
  for (const shown of [pceChart, pceTable, coreChart, coreTable]) await expect(shown).toBeVisible();
  await expect(us.getByText(/not endorsed or certified by BEA/).first()).toBeVisible();
  await site(request, "series/off/DPCERG");
  await page.reload();
  await expect(us.getByText(/US PCE inflation is not shown on this site at present/)).toBeVisible();
  await expect(pceChart).toHaveCount(0);
  await expect(pceTable).toHaveCount(0);
  await expect(coreChart).toBeVisible();
  await expect(us.getByRole("group", { name: /April 2026 edition/ })).toBeVisible();
  await site(request, "series/off/DPCCRG");
  await page.reload();
  await expect(us.getByText(/US PCE inflation excluding food and energy is not shown on this site at present/)).toBeVisible();
  await expect(coreChart).toHaveCount(0);
  await expect(coreTable).toHaveCount(0);
  await expect(us.getByText(/not endorsed or certified by BEA/)).toHaveCount(0);
});

test("an open Gas page drops the daily prices taken off the site, in every publication, and keeps its monthly chart", async ({ page, request }) => {
  const daily = page.getByRole("img", { name: /^Daily values/ });
  const { version } = await (await request.get("/api/forecasts/current.json")).json();
  await page.goto("/gas");
  await expect(daily).toBeVisible();
  await site(request, "series/off/RNGWHHD");
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByText(/Daily Henry Hub natural gas spot price is not shown on this site at present/)).toBeVisible();
  await expect(daily).toHaveCount(0);
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  await expect(page.getByRole("img", { name: /^Weekly values, Lower 48 states/ })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  const now = await (await request.get("/api/forecasts/current.json")).json();
  for (const each of [version, now.version]) {
    expect((await request.get(`/api/forecasts/${each}/RNGWHHD.json`)).status()).toBe(404);
  }
  expect((await request.get(`/api/forecasts/${now.version}/NW2_EPG0_SWO_R48_BCF.json`)).status()).toBe(200);
  await site(request, "series/on/RNGWHHD");
  await page.reload();
  await expect(daily).toBeVisible();
});
