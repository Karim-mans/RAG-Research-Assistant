// The main visitor journey on the built page, joined end to end: a Latest changes card with its saved explanation, the
// same comparison in the Forecast Explorer, its workbook cells and cited passage, a follow-up within the same cutoff
// and the shared investigation. The card, its figures and its explanation come from the nightly steps themselves run on
// the fixture files with a fake assistant (tests/fake_site.py); nothing here calls a model.
import { expect, test, type Page, type TestInfo } from "@playwright/test";

// The card followed: Henry Hub's 2027 average, whose biggest monthly move between the two newest editions is December.
const CARD = /Henry Hub.*2027 average up/;
const VIEW = { series: "NGHHUUS", edition: "2026-04", overlays: "2026-03", from: "2027", to: "2027" };
const OLDER = "mar26_base.xlsx · 2tab!AL8";
const NEWER = "apr26_base.xlsx · 2tab!AL8";
const TITLE = "Why did the December 2027 Henry Hub forecast change between the March and April 2026 outlooks?";
const CUTOFF = "Using documents up to 7 April 2026";

/** A visitor of their own, offline, whose requests that could start a run are noted: looking for a saved explanation
 * never does. */
async function visit(page: Page, info: TestInfo, visitor: number) {
  await page.setExtraHTTPHeaders({ "X-Forwarded-For": `10.1.${info.project.name === "phone" ? 2 : 1}.${visitor}` });
  await page.context().route(/^https?:\/\/(?!127\.0\.0\.1)/, route => route.abort());
  const sent: string[] = [];
  page.on("request", request => {
    const { pathname } = new URL(request.url());
    if (request.method() === "POST" && !pathname.endsWith("/saved")) sent.push(pathname);
  });
  return sent;
}

const address = (page: Page) => Object.fromEntries(new URL(page.url()).searchParams);
const fits = (page: Page) => expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
  .toBeLessThanOrEqual(0);

test("a card leads to its comparison, its cells, its explanation, a follow-up and a shared link", async ({ page, context }, info) => {
  const sent = await visit(page, info, 1);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);

  // The card shows its saved explanation at once.
  await page.goto("/latest");
  const card = page.getByRole("article", { name: CARD });
  await expect(card).toContainText("December 2027 revision");
  await expect(card).toContainText("Stocks rose 5%.");
  expect(sent).toEqual([]);

  // It opens the same series, editions and year, with the explained month chosen.
  await card.getByRole("link", { name: "Explore this change" }).click();
  const details = page.getByRole("region", { name: "Point details" });
  await expect(details).toContainText("December 2027 · Henry Hub natural gas spot price");
  expect(address(page)).toEqual({ ...VIEW, point: "2027-12" });
  await expect(page.getByRole("button", { name: /^Revision · December 2027/ })).toHaveAttribute("aria-pressed", "true");
  // Both workbook cells behind the change, each linked to EIA's file.
  await expect(details.getByRole("link", { name: NEWER }).first()).toHaveAttribute("href", /apr26_base\.xlsx$/);
  await expect(details.getByRole("link", { name: OLDER }).first()).toHaveAttribute("href", /mar26_base\.xlsx$/);

  // The saved explanation is the card's own, and shows at once without a run.
  const inquiry = details.getByRole("region", { name: "Investigation" });
  const answer = inquiry.getByRole("article", { name: "Answer" });
  await expect(answer).toContainText("Stocks rose 5%.");
  await expect(answer).toContainText(CUTOFF);
  await expect(inquiry).toContainText(TITLE);
  await expect(inquiry.getByRole("button", { name: /Investigate/ })).toHaveCount(0);
  const link = inquiry.getByRole("link", { name: "Link to this answer" });
  const prepared = await link.getAttribute("href");
  await answer.getByRole("button", { name: "Show in passage" }).click();
  await expect(page.getByRole("dialog", { name: "Cited passage" }).locator("mark")).toHaveText("rose 5 percent");
  await page.keyboard.press("Escape");

  // A follow-up keeps the figures and the cutoff.
  await inquiry.getByLabel("Follow-up question").fill("Did storage matter?");
  await inquiry.getByRole("button", { name: "Ask follow-up" }).click();
  await expect(link).not.toHaveAttribute("href", prepared!);
  // The look for a saved explanation starts nothing; only the follow-up runs.
  expect(sent).toEqual(["/api/investigations/follow-up"]);
  await inquiry.getByRole("button", { name: "Copy link" }).click();
  await expect(inquiry.getByText("Link copied.")).toBeVisible();
  await fits(page);

  // Whoever opens the shared link sees the same change.
  const shared = await context.newPage();
  await shared.goto(await page.evaluate(() => navigator.clipboard.readText()));
  await expect(shared.getByRole("heading", { level: 1 })).toHaveText("Did storage matter?");
  await expect(shared.getByText(`A follow-up to “${TITLE}”`)).toBeVisible();
  const reply = shared.getByRole("article", { name: "Answer" });
  await expect(reply).toContainText(CUTOFF);
  await expect(reply.getByRole("link", { name: NEWER })).toBeVisible();
  await expect(reply.getByRole("link", { name: OLDER })).toBeVisible();
  await fits(shared);
  // And can go back to it in the Explorer, at the same series, editions and month.
  await shared.getByRole("link", { name: "See this change in the Forecast Explorer" }).click();
  await expect(shared.getByRole("region", { name: "Point details" })).toContainText("December 2027 · Henry Hub natural gas spot price");
  expect(address(shared)).toEqual({ ...VIEW, point: "2027-12" });
  await shared.close();

  // The card's own link opens the same saved explanation.
  await page.goto("/latest");
  await card.getByRole("link", { name: /Read the full investigation/ }).click();
  expect(new URL(page.url()).pathname).toBe(prepared);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(TITLE);
  // Shared Research lists it under the same title.
  await page.goto("/answers");
  await expect(page.getByRole("link", { name: TITLE })).toHaveAttribute("href", prepared!);
});
