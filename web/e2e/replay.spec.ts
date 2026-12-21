// The forecast replay in a real browser, on the fixture files: March 2026 has three forecasts and an outcome.
import { expect, test, type Page } from "@playwright/test";

const step = (page: Page) => page.getByRole("status", { name: "Current step" });
const steps = (page: Page) => page.getByRole("list", { name: "Steps so far" }).getByRole("listitem");
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });

test("plays to the last step, reveals only when asked, and a shared address opens the same place", async ({ page }) => {
  await page.goto("/replay?series=BREPUUS&month=2026-03");
  await expect(step(page)).toContainText("January 2026 edition");
  await expect(page.locator("main")).not.toContainText("March 2026 edition");
  await button(page, "Play").click();
  await expect(button(page, "Play again")).toBeVisible({ timeout: 10_000 });
  await expect(steps(page)).toHaveCount(3);
  expect(new URL(page.url()).search).toBe("?series=BREPUUS&month=2026-03&step=2026-03&view=normal");
  await expect(page.locator("main")).not.toContainText(/came in at|Error/);

  await page.reload();
  await expect(steps(page)).toHaveCount(3);
  await expect(page.locator("main")).not.toContainText("came in at");
  await button(page, "Reveal what happened").click();
  await expect(page.getByRole("status", { name: "What happened" })).toContainText("as the April 2026 edition records it");
  await expect(steps(page).first()).toContainText("Error");
  await page.reload();
  await expect(page.getByRole("status", { name: "What happened" })).toContainText("came in at");
});

test("steps from the keyboard, keeps the focus at either end, and every control is easy to touch", async ({ page }) => {
  await page.goto("/replay?series=NGHHUUS&month=2026-03");
  await button(page, "Next").focus();
  for (let i = 0; i < 3; i++) await page.keyboard.press("Enter");
  await expect(steps(page)).toHaveCount(3);
  await expect(button(page, "Next")).toBeFocused();
  for (const control of await page.locator("main button, main select, main .step-links a").all()) {
    expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test("with reduced motion nothing on the page is animated, and the steps still play", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/replay?series=BREPUUS&month=2026-03&step=2026-02");
  await button(page, "Play").click();
  await expect(steps(page)).toHaveCount(3);
  await button(page, "Reveal what happened").click();
  // A level line has no height, which counts as not visible here.
  await expect(page.getByRole("img", { name: /^What happened: / })).toHaveCount(1);
  const moving = await page.evaluate(() => [...document.querySelectorAll("main, main *")].filter((each) => {
    const style = getComputedStyle(each);
    return style.animationName !== "none" || style.transitionDuration !== "0s";
  }).length);
  expect(moving).toBe(0);
});
