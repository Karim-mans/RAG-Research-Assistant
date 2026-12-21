// The forecast replay in a real browser, on the fixture files: March 2026 has three forecasts and an outcome.
import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

// Made-up events, served to this page alone: the fake site's publication has no events file, as no event is invented
// anywhere a publish could reach (tests/test_dated_events.py).
const EVENTS = readFileSync(new URL("../../tests/fixtures/dated_events/invented-events.json", import.meta.url), "utf-8");
const withEvents = (page: Page) =>
  page.route("**/api/forecasts/*/events.json", route => route.fulfill({ contentType: "application/json", body: EVENTS }));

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

test("events appear only once reported, looking back adds the later ones marked, and the choice is in the address", async ({ page }) => {
  await withEvents(page);
  await page.goto("/replay?series=BREPUUS&month=2026-03");
  const events = page.getByRole("list", { name: "Events shown" });
  await expect(events).toContainText("Invented quota cut");
  for (const later of ["Invented strait closure", "Invented tanker seizure", "Invented ceasefire", "Invented storage leak"]) {
    await expect(page.locator("main")).not.toContainText(later);
  }
  // Both happened before the first step's release, so they are in the list but have no place on the axis.
  await expect(page.getByRole("img", { name: /^Significant event, 20 October 2025: Invented quota cut/ })).toHaveCount(0);
  await expect(page.locator("svg[role=group] g[role=img]")).toHaveCount(0);
  await button(page, "Next").click();
  await button(page, "Next").click();
  await expect(events).toContainText("Invented strait closure");
  await expect(page.getByRole("region", { name: "This step", exact: true })).toContainText("EIA gave Invented strait closure as a reason");
  await expect(page.getByRole("img", { name: "Major event, 2 March 2026: Invented strait closure" })).toBeVisible();
  await page.getByRole("combobox", { name: /^View/ }).selectOption("Looking back");
  await expect(events).toContainText("Published later, on 2 May 2026.");
  await expect(events).toContainText("Not known at the time: its availability is unknown.");
  await page.getByRole("combobox", { name: /^Events/ }).selectOption("All events");
  await expect(events).toContainText("Invented refinery upkeep");
  await expect(page).toHaveURL(/view=looking-back&events=all/);
  await page.reload();
  await expect(events).toContainText("Invented ceasefire");
  await expect(page.locator("main")).not.toContainText("came in at");
});

test("steps from the keyboard, keeps the focus at either end, and every control is easy to touch", async ({ page }) => {
  await page.goto("/replay?series=NGHHUUS&month=2026-03");
  await button(page, "Next").focus();
  for (let i = 0; i < 3; i++) await page.keyboard.press("Enter");
  await expect(steps(page)).toHaveCount(3);
  await expect(button(page, "Next")).toBeFocused();
  for (const control of await page.locator("main button, main select, main .step-links a, main .step-reason a, main .replay-event-list a").all()) {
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
