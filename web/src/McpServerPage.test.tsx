import { render, screen } from "@testing-library/react";
import { McpServerPage } from "./McpServerPage";
import { Site } from "./Site";

test("gives the server's address on this site, its tools, its limits and where the licences are", () => {
  render(<McpServerPage />);
  expect(screen.getByRole("heading", { name: "Use the archive from your AI assistant" })).toBeInTheDocument();
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(`${window.location.origin}/mcp`);
  for (const tool of ["search_archive", "list_publishers", "read_around_passage"]) expect(page).toHaveTextContent(tool);
  expect(page).toHaveTextContent(/10 calls a minute and 100 a day/i);
  expect(screen.getByRole("link", { name: "Sources page" })).toHaveAttribute("href", "/sources");
});

test("has setup steps for Claude, Claude Code and VS Code", () => {
  render(<McpServerPage />);
  for (const name of ["Claude", "Claude Code", "VS Code"]) {
    expect(screen.getByRole("heading", { name })).toBeInTheDocument();
  }
  expect(screen.getByRole("main")).toHaveTextContent(`claude mcp add --transport http energy-releases ${window.location.origin}/mcp`);
});

test("is linked from every page's footer", () => {
  render(<Site path="/mcp-server" />);
  expect(screen.getByRole("link", { name: "MCP server" })).toHaveAttribute("href", "/mcp-server");
});
