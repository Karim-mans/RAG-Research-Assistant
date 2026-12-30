// How far off the forecasters were, in a real browser, on the invented sample of forecasters.json, which has the real
// average for 2026. Served in place of the publication's files, as in compare.spec.ts.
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

test("a finished year shows the real average and how far off each forecaster was, with no sideways scrolling", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto("/forecasts/compare?price=brent&year=2026");
  const scores = page.getByRole("region", { name: "How far off the forecasts were" });
  await expect(scores).toContainText("The real average for 2026 was $94.37 per barrel");
  await expect(scores.getByRole("row", { name: /^World Bank / })).toContainText("Too low by $34.37");
  await expect(scores).toContainText("One year is not enough to call any forecaster more accurate than another.");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  expect(problems).toEqual([]);
});
