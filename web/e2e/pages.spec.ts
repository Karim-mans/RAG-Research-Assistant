import { expect, type Page } from "@playwright/test";
import { TABS } from "../src/tabs";
import { test } from "./visitor";

// Every page a visitor can open, the ones in no tab included, on both screen sizes. What each page does is checked in
// smoke.spec.ts, journey.spec.ts (the Latest changes card) and journeys.spec.ts (the visitor journeys in every site
// state); here each must open cleanly, fit the screen and hold still while it loads.
const PAGES = [...TABS.filter((tab) => tab.on).map((tab) => tab.path), "/replay", "/answers/shared-example", "/privacy",
  "/dashboard", "/prototype/chart", "/briefings", "/briefings/2026-04-08", "/no-such-page"];

// The pages with figures of their own: each section's date line and the publisher credited under its figures. The
// replay has no date on purpose (it could tell of a later edition), and the Explorer credits each cell in its panel.
const DATED = ["/", "/oil", "/gas", "/electricity", "/renewables", "/inflation", "/interest-rates", "/forecasts", "/latest"];
const CREDITED: Record<string, RegExp> = {
  "/oil": /^Source: EIA, Short-Term Energy Outlook/, "/gas": /^Source: EIA, Short-Term Energy Outlook/,
  "/electricity": /^Source: EIA, Short-Term Energy Outlook/, "/renewables": /^Source: EIA, Short-Term Energy Outlook/,
  "/inflation": /^Source: Office for National Statistics/, "/interest-rates": /^Source: Bank of England Database/,
  "/sources": /U\.S\. Energy Information Administration \(EIA\)/,
};

/** Controls in the page's main part that a screen reader would announce with no name. */
const unnamed = (page: Page) => page.locator("main").evaluate((main) =>
  [...main.querySelectorAll("button, select, textarea, input:not([type=hidden]), a[href]")].filter((control) => {
    const labelled = control.getAttribute("aria-labelledby")?.split(" ").map((id) => document.getElementById(id)?.textContent).join("");
    const label = (control as HTMLInputElement).labels?.[0]?.textContent;
    return ![control.getAttribute("aria-label"), labelled, label, control.textContent, control.getAttribute("title")]
      .some((name) => name?.trim());
  }).map((control) => control.outerHTML.slice(0, 120)));

for (const path of PAGES) {
  test(`${path} opens without errors, fits the screen and holds still`, async ({ page }) => {
    const problems: string[] = [];
    const refused: Promise<string>[] = [];
    page.on("pageerror", (error) => problems.push(error.message));
    page.on("response", (response) => {
      // The fake site has no worked example, which /ask then leaves out.
      // Nor, with publishing off, the briefing a day's address asks for, which the page then says is not there.
      const asked = new URL(response.url()).pathname;
      const expected = asked === "/api/example" || (path.startsWith("/briefings/") && asked === `/api${path}.json` && response.status() === 404);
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
    if (path !== "/no-such-page") await expect(title).not.toHaveText("Page not found");
    await expect(page.getByRole("contentinfo")).toContainText("Not financial advice.");
    await page.waitForLoadState("networkidle");
    await expect(page.getByText(/^Loading/)).toHaveCount(0);
    await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    // 0.1 is the most a page may move while loading to count as good (Core Web Vitals).
    expect(await page.evaluate(() => (window as unknown as { shift: number }).shift)).toBeLessThan(0.1);
    expect([...problems, ...await Promise.all(refused)]).toEqual([]);
    if (DATED.includes(path)) await expect(page.locator(".section-date").first()).toContainText(/Last change \d+ \w+ \d{4}/);
    if (CREDITED[path]) await expect(page.locator(".credit").filter({ hasText: CREDITED[path] }).first()).toBeVisible();
    expect(await unnamed(page)).toEqual([]);
  });
}

// With briefings published, the pages that show them: Home's own briefing is checked in briefing.spec.ts.
test.describe("with briefings published", () => {
  test.beforeEach(({ request }) => request.post("/api/fake/briefings/publishing/on"));
  test.afterEach(({ request }) => request.post("/api/fake/briefings/publishing/off"));
  for (const path of ["/briefings", "/briefings/2026-04-08", "/gas"]) {
    test(`${path} shows its briefing with its date, fits the screen and holds still`, async ({ page }) => {
      await page.addInitScript(() => {
        const moved = window as unknown as { shift: number };
        moved.shift = 0;
        new PerformanceObserver((list) => list.getEntries().forEach((entry) => {
          moved.shift += (entry as unknown as { value: number }).value;
        })).observe({ type: "layout-shift", buffered: true });
      });
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      await expect(page.getByRole("main")).toContainText("8 April 2026");
      await expect(page.getByRole("main")).toContainText("Written by AI from checked sources");
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      expect(await page.evaluate(() => (window as unknown as { shift: number }).shift)).toBeLessThan(0.1);
      expect(await unnamed(page)).toEqual([]);
    });
  }
});
