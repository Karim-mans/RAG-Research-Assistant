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
const CUTOFF = "Using documents up to 7 April 2026";

/** A visitor of their own, offline, whose paid requests are noted. */
async function visit(page: Page, info: TestInfo, visitor: number) {
  await page.setExtraHTTPHeaders({ "X-Forwarded-For": `10.1.${info.project.name === "phone" ? 2 : 1}.${visitor}` });
  await page.context().route(/^https?:\/\/(?!127\.0\.0\.1)/, route => route.abort());
  const sent: string[] = [];
  page.on("request", request => { if (request.method() === "POST") sent.push(new URL(request.url()).pathname); });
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
  await card.getByRole("link", { name: "Inspect Dec 2027" }).click();
  const details = page.getByRole("region", { name: "Point details" });
  await expect(details).toContainText("December 2027 · Henry Hub natural gas spot price");
  expect(address(page)).toEqual({ ...VIEW, point: "2027-12" });
  await expect(page.getByRole("button", { name: /^Revision · December 2027/ })).toHaveAttribute("aria-pressed", "true");
  // Both workbook cells behind the change, each linked to EIA's file.
  await expect(details.getByRole("link", { name: NEWER })).toHaveAttribute("href", /apr26_base\.xlsx$/);
  await expect(details.getByRole("link", { name: OLDER }).first()).toHaveAttribute("href", /mar26_base\.xlsx$/);

  // The saved explanation is the card's own, and opens without a run.
  const inquiry = details.getByRole("region", { name: "Investigation" });
  await inquiry.getByRole("button", { name: "Investigate this change" }).click();
  const answer = inquiry.getByRole("article", { name: "Answer" });
  await expect(answer).toContainText("Stocks rose 5%.");
  await expect(answer).toContainText(CUTOFF);
  const link = inquiry.getByRole("link", { name: "Link to this answer" });
  const prepared = await link.getAttribute("href");
  await answer.getByRole("button", { name: "Show in passage" }).click();
  await expect(page.getByRole("dialog", { name: "Cited passage" }).locator("mark")).toHaveText("rose 5 percent");
  await page.keyboard.press("Escape");

  // A follow-up keeps the figures and the cutoff.
  await inquiry.getByLabel("Follow-up question").fill("Did storage matter?");
  await inquiry.getByRole("button", { name: "Ask follow-up" }).click();
  await expect(link).not.toHaveAttribute("href", prepared!);
  expect(sent).toEqual(["/api/investigations", "/api/investigations/follow-up"]);
  await inquiry.getByRole("button", { name: "Copy link" }).click();
  await expect(inquiry.getByText("Link copied.")).toBeVisible();
  await fits(page);

  // Whoever opens the shared link sees the same change.
  const shared = await context.newPage();
  await shared.goto(await page.evaluate(() => navigator.clipboard.readText()));
  await expect(shared.getByRole("heading", { level: 1 })).toContainText("Did storage matter?");
  const reply = shared.getByRole("article", { name: "Answer" });
  await expect(reply).toContainText(CUTOFF);
  await expect(reply.getByRole("link", { name: NEWER })).toBeVisible();
  await expect(reply.getByRole("link", { name: OLDER })).toBeVisible();
  await fits(shared);
  await shared.close();

  // The card's own link opens the same saved explanation.
  await page.goto("/latest");
  await card.getByRole("link", { name: /Read the full investigation/ }).click();
  expect(new URL(page.url()).pathname).toBe(prepared);
});
