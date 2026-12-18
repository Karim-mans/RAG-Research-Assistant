import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Site } from "./Site";


// The pages fetch their data when they open; these tests look only at the layout around them.
beforeEach(() => vi.stubGlobal("fetch", () => new Promise(() => {})));
afterEach(() => vi.unstubAllGlobals());

const navigation = () => screen.getByRole("navigation", { name: "Site" });

test("every page has the navigation with the finished pages, in order, and the current one marked", () => {
  render(<Site path="/sources" />);
  const tabs = within(navigation()).getAllByRole("link");
  expect(tabs.map((tab) => [tab.textContent, tab.getAttribute("href")])).toEqual([
    ["Research Assistant", "/"],
    ["Shared Research", "/answers"],
    ["Sources", "/sources"],
    ["How It Works", "/how-it-works"],
    ["MCP", "/mcp-server"],
  ]);
  expect(within(navigation()).getByRole("link", { name: "Sources" })).toHaveAttribute("aria-current", "page");
  expect(within(navigation()).getAllByRole("link", { current: "page" })).toHaveLength(1);
  expect(screen.getByRole("heading", { level: 1, name: "Sources" })).toBeInTheDocument();
});

test("the forecast link appears when this bundle has forecast files", async () => {
  vi.stubGlobal("fetch", (url: string, options?: RequestInit) =>
    url === "/api/forecasts/index.json" && options?.method === "HEAD"
      ? Promise.resolve({ ok: true }) : new Promise(() => {}));
  render(<Site path="/forecasts" />);
  expect(await within(navigation()).findByRole("link", { name: "Forecast Explorer" }))
    .toHaveAttribute("aria-current", "page");
});

test("the phone menu opens and closes from the keyboard, and Escape puts focus back on it", async () => {
  render(<Site path="/" />);
  const menu = within(navigation()).getByRole("button", { name: "Menu" });
  expect(menu).toHaveAttribute("aria-expanded", "false");
  expect(document.getElementById(menu.getAttribute("aria-controls")!)).toContainElement(
    within(navigation()).getByRole("link", { name: "Sources" }));

  await userEvent.tab();
  await userEvent.tab();
  expect(menu).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(menu).toHaveAttribute("aria-expanded", "true");
  await userEvent.tab();
  expect(within(navigation()).getByRole("link", { name: "Research Assistant" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  expect(menu).toHaveAttribute("aria-expanded", "false");
  expect(menu).toHaveFocus();

  await userEvent.click(menu);
  await userEvent.click(menu);
  expect(menu).toHaveAttribute("aria-expanded", "false");

  // Choosing a tab closes the menu.
  await userEvent.click(menu);
  await userEvent.click(within(navigation()).getByRole("link", { name: "MCP" }));
  expect(menu).toHaveAttribute("aria-expanded", "false");
});

test("every existing path opens its page inside the layout, with the footer once; the dashboard, the chart prototype and the unavailable Forecast Explorer in no tab", () => {
  const pages = {
    "/": "Energy and economics research assistant",
    "/answers": "Shared answers",
    "/sources": "Sources",
    "/how-it-works": "How It Works",
    "/privacy": "Privacy",
    "/mcp-server": "Use the archive from your AI assistant",
    "/dashboard": "Dashboard",
    "/forecasts": "Forecast Explorer",
    "/latest": "Latest changes",
    "/prototype/chart": "How EIA’s Henry Hub forecast moved, edition by edition",
  };
  for (const [path, title] of Object.entries(pages)) {
    const { unmount } = render(<Site path={path} />);
    expect(screen.getByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(navigation()).toBeInTheDocument();
    expect(screen.getAllByRole("contentinfo")).toHaveLength(1);
    expect(within(screen.getByRole("contentinfo")).getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
    expect(within(navigation()).queryByRole("link", { name: /dashboard|chart|prototype|forecast/i })).not.toBeInTheDocument();
    unmount();
  }
  render(<Site path="/answers/abc123" />);
  expect(within(navigation()).getByRole("link", { name: "Shared Research" })).toHaveAttribute("aria-current", "page");
});

test("an unfinished page has no tab and its path is not served", () => {
  for (const [label, path] of [["Home", "/home"]]) {
    const { unmount } = render(<Site path={path} />);
    expect(within(navigation()).queryByRole("link", { name: label })).not.toBeInTheDocument();
    // Like any unknown path, it shows the Research Assistant.
    expect(screen.getByRole("heading", { level: 1, name: "Energy and economics research assistant" })).toBeInTheDocument();
    unmount();
  }
});

test("documents alone enable Latest changes without enabling an empty Explorer", async () => {
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("/documents.json")
    ? Response.json({format: "new-documents/1", collected_on: "2026-04-08", publishers: []})
    : new Response(null, { status: 404 }));
  render(<Site path="/latest" />);
  expect(await within(navigation()).findByRole("link", { name: "Latest changes" })).toHaveAttribute("aria-current", "page");
  expect(within(navigation()).queryByRole("link", { name: "Forecast Explorer" })).toBeNull();
  expect(await screen.findByText(/No new documents/)).toBeVisible();
});
