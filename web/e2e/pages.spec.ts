import { expect, test } from "@playwright/test";
import { TABS } from "../src/tabs";

// Every page a visitor can open, the ones in no tab included, on both screen sizes. What each page does is checked in
// smoke.spec.ts and journey.spec.ts; here each must open cleanly, fit the screen and hold still while it loads.
const PAGES = [...TABS.filter((tab) => tab.on).map((tab) => tab.path), "/answers/shared-example", "/privacy", "/dashboard"];

for (const path of PAGES) {
  test(`${path} opens without errors, fits the screen and holds still`, async ({ page }) => {
    const problems: string[] = [];
    page.on("pageerror", (error) => problems.push(error.message));
    page.on("response", (response) => {
      // The fake site has no worked example, which /ask then leaves out.
      const expected = new URL(response.url()).pathname === "/api/example";
      if (response.status() >= 400 && !expected) problems.push(`${response.status()} ${response.url()}`);
    });
    await page.addInitScript(() => {
      const moved = window as unknown as { shift: number };
      moved.shift = 0;
      new PerformanceObserver((list) => list.getEntries().forEach((entry) => {
        moved.shift += (entry as unknown as { value: number }).value;
      })).observe({ type: "layout-shift", buffered: true });
    });
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(page.getByRole("contentinfo")).toContainText("Not financial advice.");
    await page.waitForLoadState("networkidle");
    await expect(page.getByText(/^Loading/)).toHaveCount(0);
    await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    // 0.1 is the most a page may move while loading to count as good (Core Web Vitals).
    expect(await page.evaluate(() => (window as unknown as { shift: number }).shift)).toBeLessThan(0.1);
    expect(problems).toEqual([]);
  });
}
