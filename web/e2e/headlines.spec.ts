// The strip of other outlets' headlines at the foot of the topic pages, and its switches. The headlines are two outlets'
// own and one invented stand-in for EIA (tests/fixtures/headlines).
import { expect, type APIRequestContext } from "@playwright/test";
import { test } from "./visitor";

const site = async (request: APIRequestContext, action: string) =>
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);

test.afterEach(async ({ request }) => {
  await site(request, "series/on/RNGWHHD");
  await site(request, "headlines/on/carbon");
});

for (const path of ["/gas", "/electricity", "/renewables"]) {
  test(`${path} ends with headlines whose links open the outlets`, async ({ page }) => {
    await page.goto(path);
    const strip = page.getByRole("region", { name: "Headlines from other outlets" });
    await expect(strip.getByRole("listitem")).toHaveCount(8);
    const links = await strip.getByRole("link").evaluateAll(all => all.map(link => (link as HTMLAnchorElement).hostname));
    expect(new Set(links)).toEqual(new Set(["www.carbonbrief.org", "www.gov.uk", "www.eia.gov"]));
    for (const link of await strip.getByRole("link").all()) expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  });
}

test("an outlet switched off leaves the strip, and a data series switched off takes the whole strip down", async ({ page, request }) => {
  await page.goto("/gas");
  const strip = page.getByRole("region", { name: "Headlines from other outlets" });
  await expect(strip).toContainText("Carbon Brief");
  await site(request, "headlines/off/carbon");
  await page.reload();
  await expect(strip).toContainText("GOV.UK");
  await expect(strip).not.toContainText("Carbon Brief");
  await site(request, "series/off/RNGWHHD");
  // The page finds its publication gone when the visitor comes back to it, and reads the headlines again too.
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(strip).toHaveCount(0);
  await expect(page.getByRole("region", { name: /^Forecast accuracy/ }).first()).toBeVisible();
});
