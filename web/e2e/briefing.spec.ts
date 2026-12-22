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

test("a corrected briefing shows its note and its first version, and a withdrawn one only the reason", async ({ page, request }) => {
  await request.post("http://127.0.0.1:8000/api/fake/briefings/correct/2026-04-08");
  await page.goto("/briefings/2026-04-08");
  await expect(page.getByText(/^Corrected on .*: Storage ended below the five-year average, not above\.$/)).toBeVisible();
  await expect(page.getByText(/ended the winter below its five-year average/).first()).toBeVisible();
  await page.getByRole("link", { name: "Version 1" }).click();
  await expect(page).toHaveURL(/\/briefings\/2026-04-08\/v1$/);
  await expect(page.getByText(/This is version 1 of this briefing, which has changed since/)).toBeVisible();
  await expect(page.getByText(/ended the winter above its five-year average/).first()).toBeVisible();
  await request.post("http://127.0.0.1:8000/api/fake/briefings/withdraw/2026-04-08");
  await page.goto("/briefings/2026-04-08");
  await expect(page.getByText(/^This briefing was withdrawn on .*: It rested on a misread table\.$/)).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(0);
  await page.goto("/briefings");
  await expect(page.getByRole("listitem").filter({ hasText: "8 April 2026" })).toHaveText("8 April 2026 · withdrawn");
});
