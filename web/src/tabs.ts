// The site's pages in the navigation, in the order the design system gives (docs/design-system.md). A page is shown only
// once it works: switching it on is setting its `on` to true. The browser smoke test clicks through every page that is on.
// Neighbours with the same `group` sit together in that menu, so a menu appears with its first page. `needs` names the
// published file a page cannot do without: it stays out of the bar while the active bundle lacks it.
export type Tab = { label: string; path: string; on: boolean; group?: string; needs?: "index.json" | "documents.json" | "inflation.json" | "rates.json" };

export const TABS: Tab[] = [
  { label: "Home", path: "/", on: true },
  { label: "Oil", path: "/oil", on: true, group: "Energy", needs: "index.json" },
  { label: "Gas", path: "/gas", on: true, group: "Energy", needs: "index.json" },
  { label: "Electricity", path: "/electricity", on: true, group: "Energy", needs: "index.json" },
  { label: "Renewables", path: "/renewables", on: true, group: "Energy", needs: "index.json" },
  { label: "Inflation", path: "/inflation", on: true, group: "Economy", needs: "inflation.json" },
  { label: "Interest rates", path: "/interest-rates", on: true, group: "Economy", needs: "rates.json" },
  { label: "Forecast Explorer", path: "/forecasts", on: true, needs: "index.json" },
  { label: "Latest changes", path: "/latest", on: true, needs: "documents.json" },
  { label: "Research Assistant", path: "/ask", on: true },
  { label: "Shared Research", path: "/answers", on: true },
  { label: "Sources", path: "/sources", on: true, group: "About" },
  { label: "How It Works", path: "/how-it-works", on: true, group: "About" },
  { label: "MCP", path: "/mcp-server", on: true, group: "About" },
];

// The tab a path belongs to: its own, or for a shared answer (/answers/ID) the Shared Research tab.
export function currentTab(path: string) {
  return TABS.find((tab) => tab.on && (tab.path === path || (tab.path !== "/" && path.startsWith(`${tab.path}/`))));
}
