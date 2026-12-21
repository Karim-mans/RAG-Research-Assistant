import { expect } from "@playwright/test";
import { TABS } from "../src/tabs";
import { test } from "./visitor";

// Every page a visitor can open, the ones in no tab included, on both screen sizes. What each page does is checked in
// smoke.spec.ts and journey.spec.ts; here each must open cleanly, fit the screen and hold still while it loads.
const PAGES = [...TABS.filter((tab) => tab.on).map((tab) => tab.path), "/replay", "/answers/shared-example", "/privacy", "/dashboard", "/prototype/chart"];

for (const path of PAGES) {
  test(`${path} opens without errors, fits the screen and holds still`, async ({ page }) => {
    const problems: string[] = [];
    const refused: Promise<string>[] = [];
    page.on("pageerror", (error) => problems.push(error.message));
    page.on("response", (response) => {
      // The fake site has no worked example, which /ask then leaves out.
      const expected = new URL(response.url()).pathname === "/api/example";
      if (response.status() < 400 || expected) return;
      // With the server's own words: a refusal says which limit it was and for how long.
      refused.push(response.text().catch(() => "").then((body) => `${response.status()} ${response.url()} ${body.slice(0, 300)}`));
    });
    await page.addInitScript(() => {
      const moved = window as unknown as { shift: number };
      moved.shift = 0;
      new PerformanceObserver((list) => list.getEntries().forEach((entry) => {
        moved.shift += (entry as unknown as { value: number }).value;
      })).observe({ type: "layout-shift", buffered: true });
    });
    await page.goto(path);
    const title = page.getByRole("heading", { level: 1 });
    await expect(title).toHaveCount(1);
    // A path without a page of its own shows the Research Assistant.
    if (path !== "/ask") await expect(title).not.toHaveText("Energy and economics research assistant");
    await expect(page.getByRole("contentinfo")).toContainText("Not financial advice.");
    await page.waitForLoadState("networkidle");
    await expect(page.getByText(/^Loading/)).toHaveCount(0);
    await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    // 0.1 is the most a page may move while loading to count as good (Core Web Vitals).
    expect(await page.evaluate(() => (window as unknown as { shift: number }).shift)).toBeLessThan(0.1);
    expect([...problems, ...await Promise.all(refused)]).toEqual([]);
  });
}
