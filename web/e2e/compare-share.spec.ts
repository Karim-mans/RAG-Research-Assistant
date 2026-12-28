// Finding and sharing Compare forecasters in a real browser, on the invented sample of forecasters.json and the Explorer's
// fixture files, given to the browser in place of the publication's files as in compare.spec.ts.
import { existsSync, readFileSync } from "node:fs";
import { expect } from "@playwright/test";
import { test } from "./visitor";

const SAMPLE = readFileSync(new URL("../src/forecasters/fixtures/forecasters.json", import.meta.url));
const FIXTURE = (name: string) => new URL(`../src/forecast/fixtures/${name}`, import.meta.url);

test.beforeEach(async ({ page }) => {
  await page.route("**/api/forecasts/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const name = path.replace("/api/forecasts/sample/", "");
    if (path === "/api/forecasts/current.json") return route.fulfill({ json: { version: "sample" } });
    if (name === "forecasters.json") return route.fulfill({ body: SAMPLE, contentType: "application/json" });
    if (/^\w+\.json$/.test(name) && existsSync(FIXTURE(name))) {
      return route.fulfill({ body: readFileSync(FIXTURE(name)), contentType: "application/json" });
    }
    return route.fulfill({ status: 404, body: "" });
  });
});

test("the Gas page leads to the forecasters compared on Henry Hub, and the address opens that exact view", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto("/gas");
  const link = page.getByRole("link", { name: "Compare forecasters of US natural gas (Henry Hub)" });
  await expect(link).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await link.click();
  await expect(page.getByRole("group", { name: /^Forecasts of the \d{4} average, US natural gas \(Henry Hub\)/ })).toBeVisible();
  // Someone else opens the shared address.
  const shared = "/forecasts/compare?price=us_gas&year=2027&hide=WB_US_GAS&date=3m";
  await page.goto(shared);
  await expect(page.getByRole("group", { name: "Forecasts of the 2027 average, US natural gas (Henry Hub), dollars per million Btu" })).toBeVisible();
  await expect(page.getByRole("checkbox", { name: /^World Bank/ })).not.toBeChecked();
  await expect(page.getByRole("radio", { name: /^3 months before/ })).toBeChecked();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(shared);
  expect(problems).toEqual([]);
});
