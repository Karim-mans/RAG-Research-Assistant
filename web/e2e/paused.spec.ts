// The site while the nightly run has stopped the API. By default the fake site's API is cut off in the browser, with the
// web server's reply in its place (deploy/Caddyfile; tests/web_server_container.py checks the real one). The files the
// web server hands out itself (publications, status, headlines and published briefings) still answer. With SITE_URL
// set, the same checks run on a real web server whose API is stopped, as CI does.
import { expect, test } from "@playwright/test";

const PAUSED = /paused for the nightly update\. It should be back at about 05:05 UTC/;

test.beforeEach(async ({ page }) => {
  if (process.env.SITE_URL) return;
  await page.route(/\/api\/(?!forecasts\/|status\.json|headlines\.json|news-attention\.json|briefings\/)/, (route) => route.fulfill({ status: 503, json: {
    status: "paused", message: "This part of the site is paused for the nightly update. It should be back at about 05:05 UTC." } }));
});

test("Home shows the newest changes and says only their explanations are paused", async ({ page }) => {
  await page.goto("/");
  const featured = page.getByRole("region", { name: /Henry Hub|Brent|natural gas/i }).first();
  await expect(featured.getByRole("group").first()).toBeVisible();
  await expect(featured.getByRole("status")).toHaveText(PAUSED);
  await expect(page.locator(".move")).toHaveCount(3);
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("the Explorer opens, changes series and edition, and says investigations are paused", async ({ page }) => {
  await page.goto("/forecasts?series=NGHHUUS&edition=2026-04&point=2026-04");
  await expect(page.getByRole("region", { name: "Investigation" })).toHaveText(PAUSED);
  await page.getByRole("combobox", { name: "Edition" }).selectOption("2026-02");
  await expect(page.getByRole("group", { name: /^February 2026 edition, Henry Hub/ })).toBeVisible();
  await page.getByLabel("Series").selectOption("BREPUUS");
  await expect(page.getByRole("group", { name: /^February 2026 edition, Brent/ })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("Latest changes shows its cards and documents", async ({ page }) => {
  await page.goto("/latest");
  await expect(page.locator(".move").first().getByRole("group").first()).toBeVisible();
  await expect(page.locator("#documents .section-date")).toContainText("Last change 8 April 2026");
  await expect(page.getByText(/^Loading/)).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
});

for (const path of ["/oil", "/gas", "/electricity", "/renewables"]) {
  test(`${path} shows its charts, news and forecast accuracy`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole("group", { name: /^April 2026 edition, / }).first()).toBeVisible();
    await expect(page.getByRole("region", { name: /^Forecast accuracy: / }).first()).toBeVisible();
    await expect(page.getByRole("region", { name: "News from official publishers" }).getByRole("listitem")).toHaveCount(2);
    await expect(page.getByRole("alert")).toHaveCount(0);
  });
}

test("the replay steps through a forecast and links back to the Explorer", async ({ page }) => {
  await page.goto("/replay");
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByRole("status", { name: "Current step" })).toContainText("February 2026 edition");
  await page.getByRole("region", { name: "This step" }).getByRole("link", { name: /Forecast Explorer$/ }).click();
  await expect(page.getByRole("group", { name: /^February 2026 edition, Brent/ })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
});

for (const path of ["/ask", "/answers", "/answers/shared-example"]) {
  test(`${path} says it is paused and roughly when it returns`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole("main").getByRole("status")).toHaveText(PAUSED);
    await expect(page.getByRole("alert")).toHaveCount(0);
  });
}

for (const path of ["/", "/oil", "/gas", "/electricity", "/renewables", "/forecasts", "/replay", "/latest", "/ask", "/answers"]) {
  test(`${path} fits the screen and holds still while the API is stopped`, async ({ page }) => {
    const problems: string[] = [];
    page.on("pageerror", (error) => problems.push(error.message));
    await page.addInitScript(() => {
      const moved = window as unknown as { shift: number };
      moved.shift = 0;
      new PerformanceObserver((list) => list.getEntries().forEach((entry) => {
        moved.shift += (entry as unknown as { value: number }).value;
      })).observe({ type: "layout-shift", buffered: true });
    });
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
    expect(await page.evaluate(() => (window as unknown as { shift: number }).shift)).toBeLessThan(0.1);
    expect(problems).toEqual([]);
  });
}
