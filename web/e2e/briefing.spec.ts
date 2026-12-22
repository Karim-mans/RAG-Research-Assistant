// Home with a published briefing (the fake site's invented ones, tests/fake_site.py): the briefing leads the page, and
// its arrival must not push down what is already shown. Publishing is switched back off for the other specs.
import { expect, test } from "@playwright/test";

const FAKE = "http://127.0.0.1:8000/api/fake/briefings/publishing/";

test.beforeEach(async ({ request }) => { await request.post(FAKE + "on"); });
test.afterEach(async ({ request }) => { await request.post(FAKE + "off"); });

test("/ shows the briefing first and holds still while it loads", async ({ page }) => {
  await page.addInitScript(() => {
    const moved = window as unknown as { shift: number };
    moved.shift = 0;
    new PerformanceObserver((list) => list.getEntries().forEach((entry) => {
      moved.shift += (entry as unknown as { value: number }).value;
    })).observe({ type: "layout-shift", buffered: true });
  });
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await expect(page.getByRole("region", { name: "Energy briefing" })).toBeVisible();
  await expect(page.locator(".move")).toHaveCount(3);
  expect(await page.evaluate(() => (window as unknown as { shift: number }).shift)).toBeLessThan(0.1);
});
