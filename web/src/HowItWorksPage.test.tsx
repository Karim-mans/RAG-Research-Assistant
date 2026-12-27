import { readFileSync } from "node:fs";
import { render, screen, within } from "@testing-library/react";
import { HowItWorksPage } from "./HowItWorksPage";
import results from "./evaluation-headlines.json";

test("readers can trace both paths and check the published results without a live API", () => {
  render(<HowItWorksPage />);
  const page = within(screen.getByRole("main"));
  expect(page.getByRole("heading", { level: 1, name: "How It Works" })).toBeVisible();
  expect(page.getByRole("img", { name: /publishers.*charts.*answers/i })).toBeVisible();
  const repo = "https://github.com/Karim-mans/RAG-Research-Assistant";
  for (const [name, href] of [
    ["GitHub", repo], ["Evaluation guide", repo + "/blob/main/docs/evaluation.md"],
    ["Scorecard", repo + "/blob/main/docs/evaluation-results.json"], ["Sources", "/sources"], ["MCP", "/mcp-server"],
  ]) {
    expect(page.getByRole("link", { name })).toHaveAttribute("href", href);
  }
  for (const result of Object.values(results)) expect(page.getByText(result)).toBeVisible();
});

test("a second attempt is described as following a visitor's report, not an automatic review", () => {
  render(<HowItWorksPage />);
  const page = within(screen.getByRole("main"));
  expect(page.getByText(/If you mark an answer as wrong and say why/)).toBeVisible();
  expect(page.queryByText(/If review flags a problem/)).toBeNull();
});

// The page shows its scores from evaluation-headlines.json, so the site never rebuilds for a README edit. This keeps
// the README's "Latest result" cells and that file the same.
test("the published scores match the README's evaluation table", () => {
  const readme = readFileSync("../README.md", "utf8");
  const section = readme.split(/^## Evaluation\s*$/m)[1]?.split(/^## /m)[0] ?? "";
  const lines = section.split("\n");
  const columns = lines.find(line => line.startsWith("| Evaluation |"))?.split("|").map(cell => cell.trim()) ?? [];
  const at = columns.indexOf("Latest result");
  expect(at).toBeGreaterThan(0);
  for (const [name, result] of Object.entries(results)) {
    const rows = lines.filter(line => line.startsWith(`| ${name} |`));
    expect(rows).toHaveLength(1);
    expect(rows[0].split("|").map(cell => cell.trim())[at]).toBe(result);
  }
});

test("the investigation's date cutoff is explained", () => {
  render(<HowItWorksPage />);
  const page = within(screen.getByRole("main"));
  expect(page.getByRole("heading", { name: "How a forecast change is investigated" })).toBeVisible();
  expect(page.getByText(/release date of the newer edition sets the cutoff/)).toBeVisible();
  expect(page.getByText(/follow-up question keeps the original cutoff/)).toBeVisible();
});

test("says what is checked in an answer and what is not", () => {
  render(<HowItWorksPage />);
  expect(screen.getByText(/leaves out a statement that fails\. It cannot tell whether a reason in a statement is the source’s own/)).toBeVisible();
  expect(screen.getByText(/One that cites the figures only has no source for any reason it gives/)).toBeVisible();
});

test("the pages added since the assistant are described, each with a way to open it", () => {
  render(<HowItWorksPage />);
  const page = within(screen.getByRole("main"));
  expect(page.getByRole("heading", { name: "What else the site shows" })).toBeVisible();
  for (const [name, href] of [["Oil", "/oil"], ["Inflation", "/inflation"], ["Interest rates", "/interest-rates"],
    ["Forecast replay", "/replay"], ["Energy briefings", "/briefings"]]) {
    expect(page.getByRole("link", { name: new RegExp(`^${name}$`) })).toHaveAttribute("href", href);
  }
  for (const text of [/what happened stays hidden until you ask/, /checked against the quotes it rests on/,
    /Headlines from other outlets are not checked/, /news meter/, /does not say that news caused/]) {
    expect(page.getByText(text)).toBeVisible();
  }
});

test("Compare forecasters is described in plain words, without a link that could lead to a page not there", () => {
  render(<HowItWorksPage />);
  const page = within(screen.getByRole("main"));
  const told = page.getByText(/^Compare forecasters, inside the Forecast Explorer,/).closest("p")!;
  for (const text of [/one line per forecaster/, /a point on the day each edition was published/, /lowest, highest and the gap/,
    /chosen date/, /real average/, /how far off each forecaster’s last forecast before the year was/,
    /IMF’s figure is shown but not counted/, /ECB survey is an average/, /follow futures prices/,
    /without AI/, /address can be shared/]) {
    expect(told).toHaveTextContent(text);
  }
  expect(page.queryByRole("link", { name: /Compare forecasters/ })).toBeNull();
});
