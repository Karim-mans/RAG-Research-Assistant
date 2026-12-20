// A data series taken off the site while pages are open, and put back (scripts/deploy/cli.py, `series off`). The fake site
// publishes as the server does, and nothing restarts.
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const site = async (request: APIRequestContext, action: string) =>
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);
const chart = (page: Page, name: RegExp) => page.getByRole("group", { name });
const NOT_SHOWN = /Henry Hub natural gas spot price is not shown on this site at present/;

test.beforeEach(({ request }) => site(request, "switch/fixture"));
test.afterEach(async ({ request }) => {
  await site(request, "series/on/NGHHUUS");
  await site(request, "series/on/RNGWHHD");
  await site(request, "series/on/BREPUUS");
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
    await expect(page.getByText(/not shown on this site at present/)).toBeVisible();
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

test("the daily prices carry EIA's dated credit, and the chart stays when they are taken off", async ({ page, request }) => {
  await page.goto("/forecasts?series=NGHHUUS&reveal=1");
  await expect(page.getByText(/\(EIA\), daily values through \d+ \w+ 2026/)).toBeVisible();
  await site(request, "series/off/RNGWHHD");
  await page.reload();
  await expect(page.getByText(/Daily Henry Hub natural gas spot price is not shown on this site at present/)).toBeVisible();
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  await expect(page.getByText(/daily values through/)).toHaveCount(0);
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
