// The whole visitor path on the built page, against the API with a fake run_question (tests/fake_site.py): ask, watch
// progress, read the cited answer, open a citation's source and its highlighted passage, copy the link and open it, give feedback, answer a clarifying
// question, and the out-of-scope and capped states. Runs at desktop and phone widths (playwright.config.ts).
import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { TABS } from "../src/tabs";

const SOURCE = "https://www.eia.gov/todayinenergy/detail.php?id=1";
// The API's daily limit per visitor (DAILY_QUESTIONS in api/limits.py).
const DAILY_QUESTIONS = 20;

// Each test is its own visitor (its own address per test and width), so the daily limit one test uses up never
// reaches another. The local proxy forwards this header and the fake API trusts it from there, as the real one does
// behind Caddy.
function visitorAddress(info: TestInfo, visitor: number) {
  return `10.0.${info.project.name === "phone" ? 2 : 1}.${visitor}`;
}

async function asVisitor(page: Page, info: TestInfo, visitor: number) {
  await page.setExtraHTTPHeaders({ "X-Forwarded-For": visitorAddress(info, visitor) });
  // Offline: the citation's source answers with a stand-in page, and anything else off this machine is refused.
  await page.context().route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) =>
    route.request().url() === SOURCE
      ? route.fulfill({ contentType: "text/html", body: "<h1>Storage report</h1>" })
      : route.abort(),
  );
}

async function ask(page: Page, question: string) {
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
}

test("a visitor asks, follows the answer's sources, shares it and gives feedback", async ({ page, context }, info) => {
  await asVisitor(page, info, 1);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/ask");

  await ask(page, "How did US gas stocks change?");
  await expect(page.getByRole("list", { name: "Progress" })).toContainText("Reading the question");
  // Nothing of the answer shows until its quotes have been checked.
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer).toHaveCount(0);
  await expect(answer).toContainText("Stocks rose 5%.");
  await expect(answer).toContainText("“rose 5 percent”");
  await expect(answer.getByText("No figure for March.")).toBeVisible();
  await expect(page.getByRole("list", { name: "Progress" })).toHaveCount(0);

  // The citation opens its source in a new tab.
  const [source] = await Promise.all([context.waitForEvent("page"), answer.getByRole("link", { name: "Storage report" }).click()]);
  await expect(source).toHaveURL(SOURCE);
  await source.close();

  // The citation opens its passage with the quoted words highlighted, then closes again.
  await answer.getByRole("button", { name: "Show in passage" }).click();
  const viewer = page.getByRole("dialog", { name: "Cited passage" });
  await expect(viewer.locator("mark")).toHaveText("rose 5 percent");
  await expect(viewer).toContainText("Stocks rose 5 percent.");
  await expect(viewer).not.toContainText("P1.1");
  // On a phone the viewer fills the screen; on a desktop it sits inside it. Either way nothing spills sideways.
  const box = (await viewer.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await viewer.getByRole("button", { name: "Close" }).click();
  await expect(viewer).toHaveCount(0);

  // The copied link opens the same answer on its own page.
  await page.getByRole("button", { name: "Copy link" }).click();
  await expect(page.getByText("Link copied.")).toBeVisible();
  const link = await page.evaluate(() => navigator.clipboard.readText());
  expect(link).toMatch(/\/answers\/[^/]+$/);
  const shared = await context.newPage();
  await shared.goto(link);
  await expect(shared.getByRole("heading", { level: 1 })).toHaveText("How did US gas stocks change?");
  await expect(shared.getByRole("article", { name: "Answer" })).toContainText("Stocks rose 5%.");
  await shared.close();

  // Feedback is investigated, and the second attempt is shown beside the first.
  const feedback = page.getByRole("region", { name: "Feedback" });
  await feedback.getByRole("button", { name: "Not right?" }).click();
  await feedback.getByLabel("What was wrong with this answer?").fill("It ignored the March figure.");
  await feedback.getByRole("button", { name: "Send feedback" }).click();
  await expect(feedback.getByText("Diagnosis: the search missed the evidence.")).toBeVisible();
  await expect(feedback.getByRole("heading", { name: "Second attempt" })).toBeVisible();
  await expect(feedback.getByRole("article", { name: "Answer" })).toContainText("Stocks rose 6%.");
});

test("a question missing its place is asked about once, then answered with the reply", async ({ page }, info) => {
  await asVisitor(page, info, 2);
  await page.goto("/ask");
  await ask(page, "Why are food prices still going up?");
  const reply = page.getByLabel(/Which country or region/);
  await expect(reply).toBeVisible();
  await reply.fill("UK");
  await page.getByRole("button", { name: "Send" }).click();
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer).toContainText("Asked about: UK");
  await expect(answer).toContainText("Stocks rose 5%.");
  await expect(page.getByLabel(/Which country or region/)).toHaveCount(0);
});

test("a question outside the archive gets the out-of-scope message, with no link or feedback", async ({ page }, info) => {
  await asVisitor(page, info, 3);
  await page.goto("/ask");
  await ask(page, "What will the weather be tomorrow?");
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer.getByRole("heading", { name: "Outside what this assistant does" })).toBeVisible();
  await expect(answer).toContainText("outside what this assistant does");
  await expect(page.getByRole("button", { name: "Copy link" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Not right?" })).toHaveCount(0);
});

test("a visitor who has used today's questions is capped and can still browse shared answers", async ({ page, playwright }, info) => {
  await asVisitor(page, info, 4);
  const api = await playwright.request.newContext({
    baseURL: "http://127.0.0.1:4173",
    extraHTTPHeaders: { "X-Forwarded-For": visitorAddress(info, 4) },
  });
  for (let i = 0; i < DAILY_QUESTIONS; i++) {
    expect((await api.post("/api/questions", { data: { question: `Gas storage, question ${i}?` } })).status()).toBe(202);
  }
  await api.dispose();

  await page.goto("/ask");
  await ask(page, "How did US gas stocks change?");
  await expect(page.getByRole("status")).toContainText("You have used today's questions.");
  await page.getByRole("link", { name: "Browse shared answers" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Shared answers");
  await page.getByRole("link", { name: "How much gas was in US storage in February?" }).click();
  await expect(page.getByRole("article", { name: "Answer" })).toContainText("Stocks rose 5%.");
});

test("a visitor reaches every finished page through the navigation, on a phone through the menu", async ({ page }, info) => {
  await asVisitor(page, info, 5);
  await page.goto("/");
  const navigation = page.getByRole("navigation", { name: "Site" });
  const menu = navigation.getByRole("button", { name: "Menu" });
  const tabs = TABS.filter((tab) => tab.on);
  const phone = info.project.name === "phone";
  const groups = [...new Set(tabs.flatMap((tab) => tab.group ?? []))];
  const single = tabs.filter((tab) => !tab.group);
  if (phone) await menu.click();
  await expect(navigation.getByRole("link")).toHaveCount(single.length);
  // A tap on the phone project, a mouse click on the desktop one.
  const press = (name: string) => {
    const button = navigation.getByRole("button", { name, exact: true });
    return phone ? button.tap() : button.click();
  };
  for (const group of groups) {
    const button = navigation.getByRole("button", { name: group, exact: true });
    const pages = tabs.filter((tab) => tab.group === group);
    await press(group);
    // Opening one closes the other.
    await expect(navigation.getByRole("link")).toHaveCount(single.length + pages.length);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    // By keyboard: into the list, then Escape back to its button.
    await page.keyboard.press("Tab");
    await expect(navigation.getByRole("link", { name: pages[0].label, exact: true })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(button).toHaveAttribute("aria-expanded", "false");
    await expect(button).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(navigation.getByRole("link", { name: pages[0].label, exact: true })).toBeVisible();
  }
  await page.keyboard.press("Escape");
  if (phone) {
    await page.keyboard.press("Escape");
    await expect(menu).toHaveAttribute("aria-expanded", "false");
    await expect(menu).toBeFocused();
  }
  for (const tab of tabs) {
    const link = navigation.getByRole("link", { name: tab.label, exact: true });
    if (phone) {
      await expect(link).toBeHidden();
      await menu.click();
    } else {
      await expect(menu).toBeHidden();
    }
    if (tab.group) await press(tab.group);
    await link.click();
    await expect.poll(() => new URL(page.url()).pathname).toBe(tab.path);
    await expect(navigation.getByRole("link", { name: tab.label, exact: true, includeHidden: true })).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("contentinfo")).toContainText("Not financial advice.");
  }
  // The dashboard is in no tab.
  await expect(navigation.getByRole("link", { name: /dashboard/i })).toHaveCount(0);
});

test("a topic page's chart opens the same series and month in the Explorer", async ({ page }, info) => {
  await asVisitor(page, info, 18);
  await page.goto("/electricity");
  await expect(page.getByText("not the live state of the grid")).toBeVisible();
  const generation = page.getByRole("region", { name: "Total US electricity generation", exact: true });
  await generation.getByRole("button", { name: /^April 2026: .*, forecast$/ }).click();
  await generation.getByRole("link", { name: /in the Forecast Explorer/ }).click();
  await expect(page.getByLabel("Series")).toHaveValue("TSEOTWH");
  await expect(page.getByRole("group", { name: /^April 2026 edition, Total US electricity generation/ })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("point")).toBe("2026-04");
});

test("the Gas page runs daily prices up to the monthly forecast, or shows monthly values only", async ({ page }, info) => {
  if (info.project.name === "phone") await page.setViewportSize({ width: 375, height: 812 });
  await asVisitor(page, info, 19);
  await page.goto("/gas");
  const price = page.getByRole("region", { name: "Henry Hub natural gas spot price", exact: true });
  await expect(price.getByRole("img", { name: /^Daily values/ })).toBeVisible();
  await expect(price).toContainText("Newest daily value: $3.05 for 2 April 2026, published by EIA on or before 8 April 2026.");
  await expect(price).toContainText("(EIA), daily values through 2 April 2026.");
  await expect(page.getByRole("region", { name: /^Working natural gas/ })).toContainText("Weekly values, Lower 48 states");
  // The four marks differ by more than colour: their line's thickness and dashes, or their direction.
  const looks = await price.locator(".chart").evaluate((drawn) => ["path.daily", "path.history", "path.forecast", "line.edition-marker"].map((mark) => {
    const style = getComputedStyle(drawn.querySelector(mark)!);
    return `${style.strokeWidth} ${style.strokeDasharray}`;
  }));
  expect(new Set(looks).size).toBe(4);
  await page.screenshot({ path: info.outputPath("gas.png"), fullPage: true });
  await price.getByRole("checkbox", { name: "Monthly values only" }).check();
  await expect(price.getByRole("img", { name: /^Daily values/ })).toHaveCount(0);
  await expect(price.getByRole("button", { name: "April 2026: $3.62, forecast" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("the Oil page runs both prices into the monthly forecast, in the first page of the Energy menu", async ({ page }, info) => {
  if (info.project.name === "phone") await page.setViewportSize({ width: 375, height: 812 });
  await asVisitor(page, info, 20);
  await page.goto("/oil");
  for (const name of ["Brent crude oil spot price", "WTI crude oil spot price"]) {
    const price = page.getByRole("region", { name, exact: true });
    await expect(price.getByRole("group", { name: /^April 2026 edition, / })).toBeVisible();
    await expect(price.getByRole("img", { name: /^Daily values/ })).toBeVisible();
    await expect(price).toContainText("(EIA), daily values through 1 April 2026.");
  }
  await page.screenshot({ path: info.outputPath("oil.png"), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("the chart prototype answers taps and the edition timeline", async ({ page }, info) => {
  await asVisitor(page, info, 6);
  await page.goto("/prototype/chart");
  const details = page.getByRole("region", { name: "Point details" });
  await page.getByRole("button", { name: "January 2026: $3.82, forecast" }).click();
  await expect(details).toContainText("jan26_base.xlsx, sheet 2tab, cell AY26");
  await page.getByRole("slider", { name: /Edition/ }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(details).toContainText("January 2026: $7.72 per MMBtu");
  // Nothing spills sideways on a phone.
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(page.viewportSize()!.width);
  // It sits inside the site's layout, in no tab, with the one footer.
  await expect(page.getByRole("navigation", { name: "Site" })).toBeAttached();
  await expect(page.getByRole("link", { name: /chart|prototype/i, includeHidden: true })).toHaveCount(0);
  await expect(page.getByRole("contentinfo")).toHaveCount(1);
});

test("the Forecast Explorer opens on the newest edition, overlays another, narrows the years and reveals what happened", async ({ page }, info) => {
  if (info.project.name === "phone") await page.setViewportSize({ width: 375, height: 812 });
  await asVisitor(page, info, 7);
  await page.goto("/forecasts");
  await expect(page.getByRole("group", { name: "April 2026 edition, Henry Hub natural gas spot price, dollars per million Btu" })).toBeVisible();
  await expect(page.getByText(/^Newest data from the April 2026 edition/)).toBeVisible();
  await page.getByLabel("Series").selectOption({ label: "Working natural gas in storage, end of month" });
  await expect(page.getByRole("group", { name: /Working natural gas in storage/ })).toBeVisible();
  await page.getByText("Compare with other editions").click();
  await page.getByRole("checkbox", { name: "January 2026" }).check();
  await expect(page.getByRole("img", { name: "Forecast of the January 2026 edition" })).toBeAttached();
  await page.getByLabel("From").selectOption("2026");
  await expect(page.getByRole("button", { name: /^December 2025: / })).toHaveCount(0);
  // A tap shows the value; nothing spills sideways on a phone.
  await page.getByRole("button", { name: "April 2026: 2,917 Bcf, forecast" }).click();
  await expect(page.getByText("Apr 2026: 2,917 Bcf")).toBeVisible();
  // Storage for March is still an estimate, so January is the newest outcome.
  await expect(page.getByRole("button", { name: /^March 2026: .*, estimate$/ })).toBeAttached();
  await expect(page.getByText(/^February 2026 and March 2026 are EIA’s own estimates/)).toBeVisible();
  // Revealing what happened draws the outcomes and the latest observation, and the overlaid edition's errors.
  await page.getByRole("checkbox", { name: "Reveal what happened" }).check();
  await expect(page.getByRole("img", { name: /^Outcome for January 2026: .*, as the April 2026 edition records it/ })).toBeAttached();
  // Weekly storage covers the two estimated months and the first days of April.
  await expect(page.getByRole("img", { name: /^Latest observation, .*, provisional$/ })).toHaveCount(9);
  await expect(page.getByRole("table", { name: "How far off the forecasts were" })).toBeVisible();
  const accuracy = page.getByRole("region", { name: "Forecast accuracy" });
  await expect(accuracy).toContainText("35 Bcf too high");
  await accuracy.getByLabel("Score accuracy against").selectOption({ label: "First-reported outcome" });
  await expect(accuracy).toContainText("1 distinct month");
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("the MCP setup command is readable without scrolling sideways", async ({ page }, info) => {
  await asVisitor(page, info, 15);
  await page.goto("/mcp-server");
  const command = page.getByText(/claude mcp add/);
  await expect(command).toContainText(new URL("/mcp", page.url()).href);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("a long shared question wraps and still opens from the list", async ({ page }, info) => {
  await asVisitor(page, info, 16);
  const question = "Which release contains this series? " + "X".repeat(140);
  await page.route("**/api/answers", route => route.fulfill({
    json: { answers: [{ id: "shared-example", question, title: question, follow_up_to: null, answered_at: "2026-12-14T10:00:00Z" }] },
  }));
  await page.goto("/answers");
  const entry = page.getByRole("link", { name: question });
  await expect(entry).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
  await entry.click();
  await expect(page.getByRole("article", { name: "Answer" })).toBeVisible();
});

test("Sources keeps the last successful check visible after a failed update", async ({ page }, info) => {
  await asVisitor(page, info, 12);
  await page.route("**/api/sources", route => route.fulfill({ json: {
    last_run: { status: "failed", day: "2026-12-15", finished_at: "2026-12-15T03:31:00Z" },
    newest_edition: "2026-12", latest_observation: "2026-12-14",
    observed_through: { NGHHUUS: "2026-12-14", BREPUUS: "2026-12-14", NGWGPUS: "2026-12-04" },
    sources: [{ id: "ons", publisher: "Office for National Statistics",
      latest_release: "2026-12-11", collected_through: "2026-12-14" }],
  } }));
  await page.goto("/sources");
  await expect(page.getByRole("status")).toContainText("Nightly update failed");
  const forecasts = page.getByRole("region", { name: "Forecast data" });
  await expect(forecasts.getByText("December 2026", { exact: true })).toBeVisible();
  await expect(forecasts.getByText("4 December 2026", { exact: true })).toBeVisible();
  await expect(forecasts.getByText("None yet")).toBeVisible();
  const publisher = page.getByRole("listitem", { name: "Office for National Statistics" });
  await expect(publisher).toContainText("Latest release: 11 December 2026");
  await expect(publisher).toContainText("Checked through: 14 December 2026");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("a shared Explorer link reopens the same workbook cells and hides later evidence on rewind", async ({ page, context }, info) => {
  await asVisitor(page, info, 8);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/forecasts");
  await page.getByRole("combobox", { name: "Edition", exact: true }).selectOption("2026-03");
  await page.getByRole("button", { name: /^March 2026: .*forecast/ }).click();
  await page.getByLabel("Reveal what happened").check();
  await page.getByRole("button", { name: "Copy view link" }).click();
  await expect(page.getByRole("status")).toContainText("Link copied");
  const url = await page.evaluate(() => navigator.clipboard.readText());
  expect(url).toBe(page.url());
  await page.goto("about:blank");
  await page.goto(url);
  const details = page.getByRole("region", { name: "Point details" });
  await expect(details).toContainText("mar26_base.xlsx · 2tab!Q8");
  await expect(details).toContainText("apr26_base.xlsx · 2tab!Q8");
  await page.getByRole("combobox", { name: "Edition", exact: true }).selectOption("2026-02");
  await expect(details).toContainText("feb26_base.xlsx");
  await expect(details).not.toContainText("apr26_base.xlsx");
  await expect(page.getByLabel("Reveal what happened")).not.toBeChecked();
  // The layout settles a moment after the edition changes, so wait for the width rather than measuring once.
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("the peak label leaves electricity points underneath it selectable", async ({ page }, info) => {
  await asVisitor(page, info, 9);
  await page.goto("/forecasts?series=TSEOTWH&edition=2026-03&from=2026&to=2026&reveal=1");
  await page.getByRole("button", { name: /^March 2026: .*forecast/ }).click();
  await expect(page.getByRole("region", { name: "Point details" })).toContainText("March 2026");
});

test("rewind an edition, check a revision and open its saved evidence", async ({ page }, info) => {
  await asVisitor(page, info, 10);
  await page.route("**/api/forecasts/*/report_2026_03.json", route =>
    route.fulfill({ json: { "P2209.page-5.1": "Example from March" } }));
  await page.goto("/forecasts?series=NGHHUUS&from=2026&to=2026&reveal=1");
  await page.getByRole("slider", { name: "Edition timeline" }).press("ArrowLeft");
  await expect(page.getByRole("combobox", { name: "Edition", exact: true })).toHaveValue("2026-03");
  await expect(page.getByLabel("Reveal what happened")).not.toBeChecked();
  await page.getByRole("button", { name: /Revision · April 2026/ }).click();
  await expect(page.getByRole("region", { name: "Point details" })).toContainText("feb26_base.xlsx");
  const passage = page.getByRole("button", { name: "Passage 1 · PDF p. 5" });
  await passage.click();
  await expect(page.getByRole("dialog")).toContainText("Example from March");
  await page.keyboard.press("Escape");
  await expect(passage).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("a latest change opens its two editions and selected year", async ({ page }, info) => {
  await asVisitor(page, info, 11);
  await page.goto("/latest");
  const move = page.getByRole("article", { name: /Henry Hub.*2027/ });
  await expect(move).toBeVisible();
  await expect(page.getByText("No new documents in this run.")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  const first = move.getByRole("button", { name: /^January 2027:/ });
  await first.focus();
  await page.keyboard.press("ArrowRight");
  await expect(move.getByRole("button", { name: /^February 2027:/ })).toBeFocused();
  await move.getByRole("link", { name: /Explore this change/ }).click();
  await expect(page.getByLabel("Series")).toHaveValue("NGHHUUS");
  await expect(page.getByLabel("From")).toHaveValue("2027");
  await expect(page.getByRole("combobox", { name: "To", exact: true })).toHaveValue("2027");
  await expect(page.getByText(/1 shown/)).toBeVisible();
  expect(new URL(page.url()).searchParams.get("edition")).toBe("2026-04");
});

test("a long timeline has intermediate labels and usable report and annual links", async ({ page }, info) => {
  await asVisitor(page, info, 13);
  await page.route("**/api/forecasts/*/index.json", async route => {
    const response = await route.fetch();
    if (route.request().method() === "HEAD") return route.fulfill({ response });
    const index = await response.json();
    const earlier = Array.from({ length: 19 }, (_, i) => {
      const edition = new Date(Date.UTC(2024, 5 + i, 1)).toISOString().slice(0, 7);
      return { ...index.editions[0], edition, released_on: edition + "-01" };
    });
    await route.fulfill({ json: { ...index, editions: [...earlier, ...index.editions] } });
  });
  await page.goto("/forecasts");
  await expect(page.getByText("23 of 23")).toBeVisible();
  const ticks = page.locator(".track-label[aria-hidden] span:visible");
  expect(await ticks.count()).toBeGreaterThan(2);
  const boxes = await ticks.evaluateAll(elements => elements.map(el => el.getBoundingClientRect()));
  boxes.slice(1).forEach((box, i) => expect(box.left).toBeGreaterThanOrEqual(boxes[i].right));
  const report = page.getByRole("link", { name: "April 2026 report" });
  expect(await report.evaluate(el => el.getBoundingClientRect().height)).toBeGreaterThanOrEqual(44);
  await page.getByText("Yearly figures").click();
  await page.getByText("Show 2026 workbook cells").click();
  await expect(page.getByText(/2tab!O8/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("a revision and its follow-up use the same checked cells and cutoff on the shared page", async ({ page }, info) => {
  await asVisitor(page, info, 14);
  // A month of its own at each width: the first run's explanation is saved, so a second visit would start none.
  const [month, cell] = info.project.name === "phone" ? ["2026-05", "S8"] : ["2026-04", "R8"];
  await page.goto("/forecasts?point=" + month);
  const inquiry = page.getByRole("region", { name: "Investigation" });
  await inquiry.getByRole("button", { name: "Investigate this change" }).click();
  await expect(inquiry.getByText("Reading the question")).toBeVisible();
  const link = inquiry.getByRole("link", { name: "Link to this answer" });
  await expect(link).toBeVisible();
  const original = await link.getAttribute("href");
  await expect(inquiry).toContainText("Using documents up to 7 April 2026");
  await expect(inquiry.getByRole("region", { name: "Feedback" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await inquiry.getByLabel("Follow-up question").fill("Did storage matter?");
  await inquiry.getByRole("button", { name: "Ask follow-up" }).click();
  await expect(link).not.toHaveAttribute("href", original!);
  await link.click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Did storage matter?");
  const answer = page.getByRole("article", { name: "Answer" });
  await expect(answer).toContainText("Using documents up to 7 April 2026");
  await expect(answer.getByRole("link", { name: new RegExp("2tab!" + cell) })).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect(answer.getByRole("button", { name: "Show in passage" })).toBeVisible();
});

test("Home shows the newest outlook's biggest change, opens it in the Explorer and hands a question to the assistant", async ({ page }, info) => {
  await asVisitor(page, info, 17);
  const started: string[] = [];
  page.on("request", request => { if (request.method() === "POST") started.push(new URL(request.url()).pathname); });
  await page.goto("/");
  const featured = page.getByRole("region", { name: /natural gas in storage.*2027 December level up/ });
  await expect(featured).toBeVisible();
  await expect(page.getByRole("region", { name: "Latest changes" }).getByRole("article").first()).toBeVisible();
  // Opening the page starts no research.
  expect(started).toEqual([]);
  await featured.getByRole("button", { name: /moved most/ }).click();
  await expect(featured.getByRole("button", { name: /moved most/ })).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await featured.getByRole("link", { name: /Explore this change/ }).click();
  await expect(page.getByLabel("Series")).toHaveValue("NGWGPUS");
  const view = new URL(page.url()).searchParams;
  expect([view.get("edition"), view.get("overlays"), view.get("from"), view.get("point")])
    .toEqual(["2026-04", "2026-03", "2027", "2027-12"]);
  await expect(page.getByRole("region", { name: "Point details" })).toContainText("December 2027");
  // The Explorer looks for a saved explanation, which starts no run.
  await expect.poll(() => started).toEqual(["/api/investigations/saved"]);

  await page.goto("/");
  await ask(page, "How did US gas stocks change?");
  await expect(page).toHaveURL(/\/ask$/);
  await expect(page.getByRole("article", { name: "Answer" })).toContainText("Stocks rose 5%.");
  expect(started).toEqual(["/api/investigations/saved", "/api/questions"]);
});
