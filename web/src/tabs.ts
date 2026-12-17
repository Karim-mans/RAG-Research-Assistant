// The site's tabs, in the order the design system gives (docs/design-system.md). A tab is shown only once its page
// works: switching a page on is setting its `on` to true. The browser smoke test clicks through every tab that is on.
// The Forecast Explorer is built and served at its path, but its tab stays off until the server has real forecast
// data to serve; the nightly build that serves the files switches it on.
export type Tab = { label: string; path: string; on: boolean };

export const TABS: Tab[] = [
  { label: "Home", path: "/home", on: false },
  { label: "Forecast Explorer", path: "/forecasts", on: false },
  { label: "Latest changes", path: "/latest", on: false },
  { label: "Research Assistant", path: "/", on: true },
  { label: "Shared Research", path: "/answers", on: true },
  { label: "Sources", path: "/sources", on: true },
  { label: "How It Works", path: "/how-it-works", on: false },
  { label: "MCP", path: "/mcp-server", on: true },
];

// The tab a path belongs to: its own, or for a shared answer (/answers/ID) the Shared Research tab.
export function currentTab(path: string) {
  return TABS.find((tab) => tab.on && (tab.path === path || (tab.path !== "/" && path.startsWith(`${tab.path}/`))));
}
