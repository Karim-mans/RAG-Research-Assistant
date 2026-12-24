// The failure and recovery rehearsal in a browser (docs/rehearsal.md): pages a visitor already has open, and pages opened
// after, through a normal, a quiet and a failed night, each daily source failing alone, a run killed while publishing, a
// failed API and the start after it (as after a restore), and a rollback. The fake site (tests/fake_site.py) does to the
// public folder what each of them does on the server; tests/test_rehearsal.py runs the real nightly run through them.
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./visitor";

const NEXT = /next publication/;
// scripts/daily/run.py DAILY_SOURCES; every one but EIA's data API brings documents.
const SOURCES = ["eia_news", "eia_steo", "ofgem", "ons", "bls", "fed", "boe_database", "commons_library", "desnz", "eia_api", "eia_gas_storage", "eia_petroleum", "clew"];

const site = async (request: APIRequestContext, action: string) =>
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);

const chart = (page: Page, name: RegExp) => page.getByRole("group", { name });
const documentsDate = (page: Page) => page.locator("#documents .section-date");

/** The Explorer and Latest changes, opened before the step, and the errors they raise. */
async function openPages(page: Page) {
  const latest = await page.context().newPage();
  const problems: string[] = [];
  for (const open of [page, latest]) open.on("pageerror", error => problems.push(error.message));
  await page.goto("/forecasts?series=NGHHUUS&edition=2026-04");
  await expect(chart(page, /^April 2026 edition, Henry Hub/)).toBeVisible();
  await latest.goto("/latest");
  await expect(latest.locator(".move").first()).toBeVisible();
  return { explorer: page, latest, problems };
}

// What the parts that need the API say while it cannot be reached (web/src/forecast/investigations.ts).
const INVESTIGATIONS_DOWN = "Investigations cannot be reached right now. Please try again later.";

/** The open Explorer still changes series in its own publication; Latest changes, loaded again, shows its content
 * and says how the night went for its documents. With the API down, only investigations may say they cannot be
 * reached. */
async function stillWorking({ explorer, latest, problems }: Awaited<ReturnType<typeof openPages>>, documents: RegExp,
                            apiDown = false) {
  await explorer.getByLabel("Series").selectOption("BREPUUS");
  await expect(chart(explorer, /^April 2026 edition, Brent/)).toBeVisible();
  await expect(explorer.getByRole("main")).not.toContainText(NEXT);
  await latest.reload();
  await expect(latest.locator(".move").first()).toBeVisible();
  await expect(documentsDate(latest)).toContainText(documents);
  for (const open of [explorer, latest]) {
    const alerts = open.getByRole("main").getByRole("alert");
    if (!apiDown) await expect(alerts).toHaveCount(0);
    else for (const text of await alerts.allInnerTexts()) expect(text).toBe(INVESTIGATIONS_DOWN);
  }
  expect(problems).toEqual([]);
}

test.beforeEach(({ request }) => site(request, "switch/fixture"));
test.afterAll(async ({ request }) => {
  await site(request, "switch/fixture");
  await site(request, "night/start");
});

test("a normal night: open pages keep their publication and a reload shows the new one", async ({ page, request }) => {
  const open = await openPages(page);
  await site(request, "switch/next");
  await open.explorer.getByLabel("Series").selectOption("BREPUUS");
  await expect(chart(open.explorer, /^April 2026 edition, Brent/)).toBeVisible();
  await expect(open.explorer.getByRole("main")).not.toContainText(NEXT);
  await open.latest.reload();
  await expect(documentsDate(open.latest)).toContainText(/^Updated Last change 8 May 2026/);
  await expect(open.latest.locator(".move").first()).toContainText(NEXT);
  expect(open.problems).toEqual([]);
});

test("a quiet night says nothing new and keeps the last change", async ({ page, request }) => {
  const open = await openPages(page);
  await site(request, "night/quiet");
  await stillWorking(open, /^Nothing new Last change 8 April 2026 · Last checked /);
});

test("a failed night keeps the last good version and says so", async ({ page, request }) => {
  const open = await openPages(page);
  await site(request, "night/failed");
  await stillWorking(open, /^Update failed This is the last good version\. Last change 8 April 2026/);
});

test("each source failing alone marks only the sections it feeds", async ({ page, request }) => {
  const open = await openPages(page);
  for (const source of SOURCES) {
    await site(request, `night/source/${source}`);
    await stillWorking(open, source === "eia_api" ? /^Nothing new Last change/ : /^Partly checked Nothing new in the sources read; some could not be checked\./);
  }
});

test("a killed run leaves the pages on one complete publication, and the next start publishes what it switched to", async ({ page, request }) => {
  const open = await openPages(page);
  // Killed before its switch: nothing changes, not even the status. Killed after it: the earlier publication serves.
  await site(request, "night/switched");
  await stillWorking(open, /^Updated Last change 8 April 2026/);
  // Killed while publishing: half a copy that no address reaches.
  await site(request, "night/killed");
  await stillWorking(open, /^Updated Last change 8 April 2026/);
  await site(request, "night/start");
  await open.latest.reload();
  await expect(documentsDate(open.latest)).toContainText(/^Updated Last change 8 May 2026/);
  await expect(open.latest.locator(".move").first()).toContainText(NEXT);
  expect((await request.post("/api/fake/night/no-such-night")).status()).toBe(404);
});

test("with the API failing, the pages keep working and only its parts show an error; the start after it recovers", async ({ page, request }) => {
  const open = await openPages(page);
  // A failed start, or an API stopped for a restore: the web server answers its addresses with a plain 502, no pause.
  const failing = /\/api\/(?!forecasts\/|status\.json|headlines\.json|news-attention\.json|briefings\/|fake\/)/;
  await page.context().route(failing, route => route.fulfill({ status: 502, contentType: "text/plain", body: "Bad Gateway" }));
  await stillWorking(open, /Last change 8 April 2026/, true);
  await expect(open.latest.getByRole("main").getByRole("alert").first()).toHaveText(INVESTIGATIONS_DOWN);
  const answers = await page.context().newPage();
  await answers.goto("/answers");
  await expect(answers.getByRole("alert")).toHaveText("The shared answers could not be loaded. Please try again later.");
  await expect(answers.getByRole("main")).not.toContainText(/paused for the nightly update/);
  await page.context().unroute(failing);
  await site(request, "night/start");
  await answers.reload();
  await expect(answers.getByRole("link", { name: /How much gas was in US storage in February/ })).toBeVisible();
  await stillWorking(open, /Last change 8 April 2026/);
});

test("a rollback with pages open keeps their publication, and a reload shows the earlier one as earlier", async ({ page, request }) => {
  await site(request, "switch/next");
  const open = await openPages(page);
  await site(request, "rollback");
  await open.explorer.getByLabel("Series").selectOption("BREPUUS");
  await expect(chart(open.explorer, /^April 2026 edition, Brent.*next publication/)).toBeVisible();
  await open.latest.reload();
  await expect(documentsDate(open.latest)).toContainText(/^Earlier version Last change 8 April 2026/);
  expect(open.problems).toEqual([]);
});
