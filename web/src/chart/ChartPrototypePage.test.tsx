import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ChartPrototypePage } from "./ChartPrototypePage";

function details() {
  return screen.getByRole("region", { name: "Point details" });
}

test("clicking a forecast point shows the workbook cell it was copied from", async () => {
  render(<ChartPrototypePage />);
  // The page opens on the January 2026 edition, whose January 2026 value is a forecast of $3.82.
  await userEvent.click(screen.getByRole("button", { name: "January 2026: $3.82, forecast" }));
  expect(details()).toHaveTextContent("January 2026: $3.82 per MMBtu");
  expect(details()).toHaveTextContent("Forecast in the January 2026 edition");
  expect(details()).toHaveTextContent("jan26_base.xlsx, sheet 2tab, cell AY26");
});

test("arrow keys move between months and pick each one", async () => {
  render(<ChartPrototypePage />);
  screen.getByRole("button", { name: "January 2026: $3.82, forecast" }).focus();
  await userEvent.keyboard("{Enter}");
  expect(details()).toHaveTextContent("January 2026: $3.82");
  await userEvent.keyboard("{ArrowLeft}");
  expect(details()).toHaveTextContent("December 2025: $4.26 per MMBtu");
  expect(details()).toHaveTextContent("History in the January 2026 edition");
  expect(screen.getByRole("button", { name: "December 2025: $4.26, history" })).toHaveFocus();
});

test("the timeline's arrow keys move to the next edition, and the details follow it", async () => {
  render(<ChartPrototypePage />);
  await userEvent.click(screen.getByRole("button", { name: "January 2026: $3.82, forecast" }));
  screen.getByRole("slider", { name: /Edition/ }).focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(screen.getByRole("slider", { name: /Edition/ })).toHaveAttribute("aria-valuetext", "February 2026");
  // February 2026 records January as history: the storm month at $7.72.
  expect(details()).toHaveTextContent("January 2026: $7.72 per MMBtu");
  expect(details()).toHaveTextContent("History in the February 2026 edition");
  expect(details()).toHaveTextContent("feb26_base.xlsx, sheet 2tab, cell AY26");
});

test("a forecast with an outcome shows its forecast error", async () => {
  render(<ChartPrototypePage />);
  await userEvent.click(screen.getByRole("button", { name: "January 2026: $3.82, forecast" }));
  // The November 2026 edition records January 2026 at $7.72: $3.82 − $7.72.
  expect(within(details()).getByText(/forecast error/)).toHaveTextContent("$7.72 in the November 2026 edition; forecast error −$3.90");
});
