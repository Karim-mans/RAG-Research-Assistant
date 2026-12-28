// Compare forecasters in a real browser, on the invented sample of forecasters.json: the fake site does not publish one
// yet, so the browser is given the sample in place of the publication's files.
import { readFileSync } from "node:fs";
import { expect } from "@playwright/test";
import { test } from "./visitor";

const SAMPLE = readFileSync(new URL("../src/forecasters/fixtures/forecasters.json", import.meta.url));

test.beforeEach(async ({ page }) => {
  await page.route("**/api/forecasts/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/forecasts/current.json") return route.fulfill({ json: { version: "sample" } });
    if (path === "/api/forecasts/sample/forecasters.json") return route.fulfill({ body: SAMPLE, contentType: "application/json" });
    return route.fulfill({ status: 404, body: "" });
  });
});

test("the forecasters' lines can be read, hidden and opened again from the address, with no sideways scrolling", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto("/forecasts/compare?price=brent&year=2026");
  await expect(page.getByRole("group", { name: "Forecasts of the 2026 average, Brent crude oil, dollars per barrel" })).toBeVisible();
  await page.getByRole("button", { name: /^Australia, December 2025 edition/ }).click();
  await expect(page.getByRole("region", { name: "Australia, December 2025 edition" })).toContainText("$58.00 per barrel");
  await page.getByRole("checkbox", { name: /^World Bank/ }).uncheck();
  await expect(page.getByRole("button", { name: /^World Bank, / })).toHaveCount(0);
  await expect(page).toHaveURL(/hide=WB_BRENT/);
  await page.reload();
  await expect(page.getByRole("checkbox", { name: /^World Bank/ })).not.toBeChecked();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  expect(problems).toEqual([]);
});
