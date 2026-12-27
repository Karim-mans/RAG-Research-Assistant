// The forecast replay in a real browser, on the fixture files: March 2026 has three forecasts and an outcome.
import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

// Made-up events, served to this page alone: the fake site's publication has no events file, as no event is invented
// anywhere a publish could reach (tests/test_dated_events.py).
const EVENTS = readFileSync(new URL("../src/replay/fixtures/invented-events.json", import.meta.url), "utf-8");
const withEvents = (page: Page) =>
  page.route("**/api/forecasts/*/events.json", route => route.fulfill({ contentType: "application/json", body: EVENTS }));

const step = (page: Page) => page.getByRole("status", { name: "Current step" });
const steps = (page: Page) => page.getByRole("list", { name: "Steps so far" }).getByRole("listitem");
const openSteps = (page: Page) => page.getByText(/^Steps so far/).click();
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });

test("plays to the last step, reveals only when asked, and a shared address opens the same place", async ({ page }) => {
  await page.goto("/replay?series=BREPUUS&month=2026-03");
  await expect(step(page)).toContainText("January 2026 edition");
  await expect(page.locator("main")).not.toContainText("March 2026 edition");
  await button(page, "Play").click();
  await expect(button(page, "Play again")).toBeVisible({ timeout: 10_000 });
  await openSteps(page);
  await expect(steps(page)).toHaveCount(3);
  expect(new URL(page.url()).search).toBe("?series=BREPUUS&month=2026-03&step=2026-03&view=normal");
  await expect(page.locator("main")).not.toContainText(/came in at|Error/);

  await page.reload();
  await openSteps(page);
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
  await expect(page.getByRole("button", { name: /^Event, 20 October 2025: Invented quota cut/ })).toHaveCount(0);
  await expect(page.locator(".event-marker")).toHaveCount(0);
  await button(page, "Next").click();
  await button(page, "Next").click();
  await expect(events).toContainText("Invented strait closure");
  await expect(page.getByRole("region", { name: "This step", exact: true })).toContainText("EIA gave Invented strait closure as a reason");
  // A press in the events' rows needs no exact aim.
  const marker = (await page.getByRole("button", { name: "Major event, 2 March 2026: Invented strait closure" }).boundingBox())!;
  await page.mouse.click(marker.x + marker.width / 2 - 20, marker.y + marker.height / 2);
  const chosen = page.getByRole("region", { name: "Chosen event" });
  await expect(chosen).toContainText("Invented strait closure");
  await expect(chosen).toContainText("Major event 2 March 2026");
  // The way from the marker to the card's links leaves it open.
  await chosen.getByRole("link", { name: "EIA" }).hover();
  await expect(chosen.getByRole("link", { name: "EIA" })).toBeVisible();
  await chosen.getByRole("button", { name: "Close" }).click();
  await expect(chosen).toHaveCount(0);
  await page.getByRole("combobox", { name: /^View/ }).selectOption("Looking back");
  await expect(events).toContainText("Published later, on 2 May 2026.");
  await expect(events).toContainText("Not known at the time: its availability is unknown.");
  await expect(events).toContainText("Invented refinery upkeep");
  await page.getByRole("combobox", { name: /^Events/ }).selectOption("Major only");
  await expect(events).not.toContainText("Invented refinery upkeep");
  await expect(page).toHaveURL(/view=looking-back&events=major/);
  await page.reload();
  await expect(events).toContainText("Invented strait closure");
  await expect(page.locator("main")).not.toContainText("came in at");
});

test("steps from the keyboard, keeps the focus at either end, and every control is easy to touch", async ({ page }) => {
  await page.goto("/replay?series=NGHHUUS&month=2026-03");
  await button(page, "Next").focus();
  const chart = page.locator(".replay-player svg[role=group]");
  const top = async () => (await chart.boundingBox())!.y + await page.evaluate(() => scrollY);
  const before = await top();
  for (let i = 0; i < 3; i++) await page.keyboard.press("Enter");
  await expect(button(page, "Next")).toBeFocused();
  // The chart stays where it was, and a press leaves the buttons and all of it on the screen.
  expect(await top()).toBeCloseTo(before, 0);
  const box = (await chart.boundingBox())!;
  expect((await button(page, "Next").boundingBox())!.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(page.viewportSize()!.height);
  await openSteps(page);
  await expect(steps(page)).toHaveCount(3);
  for (const control of await page.locator("main button, main select, main .step-links a, main .step-reason a, main .replay-list summary").all()) {
    expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test("with reduced motion nothing on the page is animated, and the steps still play", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/replay?series=BREPUUS&month=2026-03&step=2026-02");
  await button(page, "Play").click();
  await expect(button(page, "Play again")).toBeVisible();
  await openSteps(page);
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

test("a point tells its price on a press and from the keyboard, inside the chart", async ({ page }) => {
  await page.goto("/replay?series=BREPUUS&month=2026-03&step=2026-03");
  const points = page.locator("circle.point");
  await expect(points).toHaveCount(3);
  const popup = page.locator(".replay-chart .tooltip");
  const chart = (await page.locator(".replay-player svg[role=group]").boundingBox())!;
  for (const i of [0, 1, 2]) {
    const point = (await points.nth(i).boundingBox())!;
    await page.mouse.click(point.x + point.width / 2, point.y + point.height / 2);
    await expect(popup).toContainText(["January", "February", "March"][i] + " 2026 edition");
    await expect(popup).toContainText(/^\$\d+\.\d\d/);
    const box = (await popup.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(chart.x);
    expect(box.x + box.width).toBeLessThanOrEqual(chart.x + chart.width);
  }
  await page.mouse.move(1, 1);
  await button(page, "Next").focus();
  await page.keyboard.press("Tab");
  await expect(popup).toContainText("March 2026 edition");
  await page.keyboard.press("ArrowLeft");
  await expect(popup).toContainText("February 2026 edition");
  await page.keyboard.press("Escape");
  await expect(popup).toHaveCount(0);
});

test("the line glides to the next step and rests on it, or stands there at once with reduced motion", async ({ page }) => {
  const line = page.locator(".replay-player path.forecast");
  // The line at the first frame after the press, and at rest.
  const next = async () => {
    await page.goto("/replay?series=BREPUUS&month=2026-03&step=2026-01");
    await expect(line).toHaveCount(1);
    const first = await page.evaluate(() => new Promise<string | null>((done) => {
      [...document.querySelectorAll("button")].find(b => b.textContent === "Next")!.click();
      requestAnimationFrame(() => requestAnimationFrame(() => done(document.querySelector(".replay-player path.forecast")!.getAttribute("d"))));
    }));
    await page.waitForTimeout(900);
    await expect(page.locator(".replay-tip")).toHaveCount(0);
    return { first, rest: await line.getAttribute("d") };
  };
  const gliding = await next();
  expect(gliding.first).not.toBe(gliding.rest);
  await page.emulateMedia({ reducedMotion: "reduce" });
  const still = await next();
  expect(still.first).toBe(still.rest);
  expect(still.rest).toBe(gliding.rest);
});
