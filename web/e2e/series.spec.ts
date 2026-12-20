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
  await site(request, "series/on/HMT_CPI_Q4");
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
  await page.getByRole("link", { name: "Inflation" }).click();
  await expect(page).toHaveURL(/\/inflation$/);
  await expect(chart(page, /UK inflation/)).toBeVisible();
  await expect(page.getByRole("img", { name: /^Forecast for Q4 2026: average 2\.4%/ })).toBeVisible();
  await expect(page.getByRole("link", { name: "released on 7 April 2026" })).toHaveAttribute("href", /ons\.gov\.uk/);
  await expect(page.getByText(/not the government’s own forecasts/)).toBeVisible();
  await site(request, "series/off/HMT_CPI_Q4");
  await page.reload();
  await expect(page.getByText(/Independent forecasts of UK inflation is not shown on this site at present/)).toBeVisible();
  await expect(chart(page, /UK inflation/)).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
  await page.goto("/gas");
  await expect(chart(page, /Henry Hub/)).toBeVisible();
  expect(problems).toEqual([]);
});
