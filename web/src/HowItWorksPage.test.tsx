import { readFileSync } from "node:fs";
import { render, screen, within } from "@testing-library/react";
import { HowItWorksPage } from "./HowItWorksPage";

test("readers can trace both paths and check the published results without a live API", () => {
  render(<HowItWorksPage />);
  const page = within(screen.getByRole("main"));
  expect(page.getByRole("img", { name: /publishers.*charts.*answers/i })).toBeVisible();
  const repo = "https://github.com/Karim-mans/RAG-Research-Assistant";
  for (const [name, href] of [
    ["GitHub", repo], ["Evaluation guide", repo + "/blob/main/docs/evaluation.md"],
    ["Scorecard", repo + "/blob/main/docs/evaluation-results.json"], ["Sources", "/sources"], ["MCP", "/mcp-server"],
  ]) {
    expect(page.getByRole("link", { name })).toHaveAttribute("href", href);
  }
  const readme = readFileSync("../README.md", "utf8");
  const table = readme.split("## Evaluation\n")[1].split("\n\n").find(block => block.includes("Latest result"))!;
  const [header, , ...rows] = table.split("\n");
  const result = header.split("|").findIndex(cell => cell.trim() === "Latest result");
  for (const name of ["Whole assistant", "Retrieval"]) {
    const row = rows.find(line => line.startsWith(`| ${name} |`))!;
    expect(page.getByText(row.split("|")[result].trim())).toBeVisible();
  }
});
