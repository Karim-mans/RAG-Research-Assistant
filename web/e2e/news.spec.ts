// The news list of a labelled publication, on Home and the topic pages, and of an older one that a rollback brings back.
// The titles and publishers are invented (tests/fake_site.py); their labels come from the site's own rules.
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./visitor";

const site = async (request: APIRequestContext, action: string) =>
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);
const news = (page: Page) => page.getByRole("region", { name: "News from official publishers" });

// A list item is its line of labels, publisher and date, then its title with no space between.
const STORAGE = "US · EIA · Today in Energy · Published 7 May 2026U.S. natural gas storage ended winter above average ↗";
const CHINA = "Global · EIA · Today in Energy · Published 6 May 2026Nuclear and hydropower output rose in China ↗";
const WIND = "UK · Department for Energy Security and Net Zero · Published 5 May 2026Offshore wind farm approved ↗";
const CPI = "UK · Office for National Statistics · Published 22 April 2026Consumer price inflation, UK: March 2026 ↗";
const CRUDE = "US · EIA · Today in Energy · Published 2 April 2026Crude oil exports set a record ↗";

test.beforeEach(({ request }) => site(request, "switch/fixture"));
test.afterAll(({ request }) => site(request, "switch/fixture"));

for (const [path, about, items] of [
  ["/", "on every subject this site follows", [STORAGE, CHINA, WIND, CPI]],
  ["/gas", "about gas", [STORAGE]],
  ["/electricity", "about electricity", [CHINA]],
  ["/renewables", "about renewables", [CHINA, WIND]],
  ["/oil", "about oil", [CRUDE]],
] as const) {
  test(`${path} lists the news ${about}, each item with US, UK or Global`, async ({ page, request }) => {
    await site(request, "switch/next");
    await page.goto(path);
    await expect(news(page).getByRole("listitem")).toHaveText([...items]);
    await expect(news(page)).toContainText(`Official releases ${about}.`);
    // The oil item is an older one: nothing about oil is new in this publication.
    await expect(news(page).getByText("Nothing new about oil was found in the last update.")).toHaveCount(path === "/oil" ? 1 : 0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

test("after a rollback to a file without labels, Home and a topic page show the same plain list", async ({ page, request }) => {
  await site(request, "switch/next");
  await page.goto("/gas");
  await expect(news(page).getByRole("listitem")).toHaveText([STORAGE]);
  await site(request, "rollback");
  for (const path of ["/", "/gas"]) {
    await page.goto(path);
    await expect(news(page).getByRole("listitem")).toHaveText([
      "EIA · Today in Energy · Published 7 April 2026Storage ended winter above average ↗",
      "Revised Office for National Statistics · Published 25 March 2026 · New text found 8 April 2026Consumer price inflation, UK: February 2026 ↗",
    ]);
    await expect(news(page)).toContainText("Official releases on every subject this site follows.");
  }
});
