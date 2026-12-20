// Pages that are open while the nightly run switches the data, while it is rolled back, or after their version was removed.
// The fake site (tests/fake_site.py) publishes as the server does; every name and date of its second publication says "next
// publication" or May, so a page that mixed two publications would show it.
import { expect, type APIRequestContext, type Page, type Request } from "@playwright/test";
import { test } from "./visitor";

const NEXT = /next publication/;

async function site(request: APIRequestContext, action: string) {
  expect((await request.post(`/api/fake/${action}`)).ok()).toBe(true);
}

/** What goes wrong on the page, and the versions that its latest page load takes its files from.
 *
 * Each answer counts for the page load that asked for it: an answer to the load before a reload can arrive after the
 * reload has begun, and is no file of the new page. A load begins with the main frame's navigation request, so a
 * change of address inside the page (history.pushState) stays in the same load. */
function watch(page: Page) {
  const loads: Set<string>[] = [new Set()];
  const askedIn = new WeakMap<Request, Set<string>>();
  const seen = {
    problems: [] as string[],
    get versions() { return loads[loads.length - 1]; },
  };
  page.on("pageerror", error => seen.problems.push(error.message));
  page.on("request", request => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads.push(new Set());
    askedIn.set(request, loads[loads.length - 1]);
  });
  page.on("response", response => {
    const version = new URL(response.url()).pathname.match(/^\/api\/forecasts\/([^/]+)\//)?.[1];
    if (version && response.ok()) askedIn.get(response.request())?.add(version);
  });
  return seen;
}

/** The page load's versions, named when there is more than one. */
const oneVersion = (versions: Set<string>) => expect([...versions]).toHaveLength(1);

const chart = (page: Page, name: RegExp) => page.getByRole("group", { name });
/** The line under New documents that says when the section last changed. */
const documentsDate = (page: Page) => page.locator("#documents .section-date");
const chooseBrent = (page: Page) => page.getByLabel("Series").selectOption("BREPUUS");

/** Hold a data file back until the returned function is called. */
async function hold(page: Page, name: string) {
  let release = () => {};
  const released = new Promise<void>(resolve => { release = resolve; });
  let asked = () => {};
  const requested = new Promise<void>(resolve => { asked = resolve; });
  await page.route(`**/api/forecasts/*/${name}`, async route => {
    if (route.request().method() === "HEAD") return route.continue();
    asked();
    await released;
    await route.continue();
  });
  return { requested, release };
}

test.beforeEach(({ request }) => site(request, "switch/fixture"));
test.afterAll(({ request }) => site(request, "switch/fixture"));

test("a page opened before a switch changes series and edition in its own publication, and a new page shows the next", async ({ page, request }) => {
  const seen = watch(page);
  await page.goto("/forecasts?series=NGHHUUS&edition=2026-04");
  await expect(chart(page, /^April 2026 edition, Henry Hub/)).toBeVisible();
  await site(request, "switch/next");
  await chooseBrent(page);
  await expect(chart(page, /^April 2026 edition, Brent/)).toBeVisible();
  await page.getByRole("combobox", { name: "Edition" }).selectOption("2026-02");
  await expect(chart(page, /^February 2026 edition, Brent/)).toBeVisible();
  await expect(page.getByRole("main")).not.toContainText(NEXT);
  await expect(page.getByRole("alert")).toHaveCount(0);
  oneVersion(seen.versions);
  await page.reload();
  await expect(chart(page, /^February 2026 edition, Brent.*next publication/)).toBeVisible();
  expect(seen.problems).toEqual([]);
});

test("files requested while the pointer changes all come from one publication", async ({ page, request }) => {
  const seen = watch(page);
  const documents = await hold(page, "documents.json");
  await page.goto("/latest");
  await documents.requested;
  await site(request, "switch/next");
  documents.release();
  await expect(documentsDate(page)).toContainText("Last change 8 April 2026");
  await expect(page.locator(".move").first()).toBeVisible();
  await expect(page.locator("#moves")).not.toContainText(NEXT);
  oneVersion(seen.versions);
  await page.unroute("**/api/forecasts/*/documents.json");

  // And over and over, with the pointer moving all the time.
  let moving = true;
  const moves = (async () => { while (moving) { await site(request, "switch/fixture"); await site(request, "switch/next"); } })();
  try {
    for (let visit = 0; visit < 8; visit++) {
      await page.reload();
      await expect(documentsDate(page)).toContainText("Last change");
      await expect(page.locator(".move").first()).toBeVisible();
      const changed = await documentsDate(page).innerText();
      const headlines = await page.locator(".move h3").allInnerTexts();
      expect(new Set(headlines.map(headline => NEXT.test(headline)))).toEqual(new Set([/Last change 8 May/.test(changed)]));
      oneVersion(seen.versions);
      await expect(page.getByRole("alert")).toHaveCount(0);
    }
  } finally {
    moving = false;
    await moves;
  }
  expect(seen.problems).toEqual([]);
});

test("pages open through a rollback keep their publication, and a new page shows the one before", async ({ page, context, request }) => {
  await site(request, "switch/next");
  const latest = await context.newPage();
  const seen = [watch(page), watch(latest)];
  await page.goto("/forecasts?series=NGHHUUS");
  await expect(chart(page, /Henry Hub.*next publication/)).toBeVisible();
  const cards = await hold(latest, "cards.json");
  await latest.goto("/latest");
  await cards.requested;
  await site(request, "rollback");
  cards.release();
  await expect(latest.locator(".move").first()).toContainText(NEXT);
  await expect(documentsDate(latest)).toContainText("Last change 8 May 2026");
  await chooseBrent(page);
  await expect(chart(page, /Brent.*next publication/)).toBeVisible();
  for (const { versions, problems } of seen) {
    oneVersion(versions);
    expect(problems).toEqual([]);
  }
  await page.reload();
  await expect(chart(page, /Brent/)).toBeVisible();
  await expect(page.getByRole("main")).not.toContainText(NEXT);
  // The last run's status stays, but every section gives the date of the data it shows.
  await latest.reload();
  for (const line of [page.locator(".section-date"), documentsDate(latest), latest.locator("#moves .section-date")]) {
    await expect(line).toContainText(/^Earlier version Last change 8 April 2026 · Last checked /);
  }
});

test("a page whose publication was removed starts again from the current one, without an error", async ({ page, context, request }) => {
  const latest = await context.newPage();
  const seen = [watch(page), watch(latest)];
  await page.goto("/forecasts?series=NGHHUUS&edition=2026-02&from=2026&to=2026");
  await expect(chart(page, /^February 2026 edition, Henry Hub/)).toBeVisible();
  const documents = await hold(latest, "documents.json");
  await latest.goto("/latest");
  await expect(latest.locator(".move").first()).toBeVisible();
  await documents.requested;
  await site(request, "switch/next");
  await site(request, "forget");
  documents.release();
  // Both sections start again, not only the one whose file was gone.
  await expect(documentsDate(latest)).toContainText("Last change 8 May 2026");
  await expect(latest.locator(".move").first()).toContainText(NEXT);
  // The Explorer goes on at what the visitor had chosen.
  await chooseBrent(page);
  await expect(chart(page, /^February 2026 edition, Brent.*next publication/)).toBeVisible();
  await expect(page.getByLabel("From")).toHaveValue("2026");
  for (const open of [page, latest]) await expect(open.getByRole("alert")).toHaveCount(0);
  expect(seen.flatMap(({ problems }) => problems)).toEqual([]);
});
