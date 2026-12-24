// The Sources page over the fake site's own list (tests/fake_site.py): every publisher whose figures, headlines or
// documents the site shows, what the Research Assistant can search, and a publisher whose series are taken off. Each
// is put back for the other specs.
import { expect, test } from "@playwright/test";

const FAKE = "http://127.0.0.1:8000/api/fake/series/";
const PCE = ["DPCERG", "DPCCRG"];

test.afterEach(async ({ request }) => { for (const id of PCE) await request.post(`${FAKE}on/${id}`); });

test("Sources lists every publisher the site shows, and keeps one whose figures are off", async ({ page, request }) => {
  await page.goto("/sources");
  const source = (name: string) => page.getByRole("listitem", { name, exact: true });
  await expect(source("Office for National Statistics")).toContainText("Research Assistant: can search its documents");
  for (const name of ["US Bureau of Economic Analysis", "HM Treasury · Forecasts for the UK economy", "EIA · Open data API"]) {
    await expect(source(name)).toContainText("On the pages: figures");
    await expect(source(name)).toContainText("Research Assistant: does not search it");
    await expect(source(name).getByRole("link", { name: "Terms of reuse" })).toBeVisible();
  }
  await expect(source("Carbon Brief")).toContainText("On the pages: headlines");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

  for (const id of PCE) await request.post(`${FAKE}off/${id}`);
  await page.reload();
  const bea = source("US Bureau of Economic Analysis");
  await expect(bea).toContainText("Not shown at the moment: US PCE inflation; US PCE inflation excluding food and energy");
  await expect(bea).not.toContainText("On the pages");
  await expect(bea).toContainText("not endorsed or certified by BEA");
});

test("a shared answer says when it was answered", async ({ page }) => {
  await page.goto("/answers/shared-example");
  await expect(page.getByText(/^Answered on \d{1,2} \w+ \d{4}$/)).toBeVisible();
});
