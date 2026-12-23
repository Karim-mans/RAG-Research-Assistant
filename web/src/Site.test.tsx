import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Site } from "./Site";


// The pages fetch their data when they open; these tests look only at the layout around them.
beforeEach(() => vi.stubGlobal("fetch", () => new Promise(() => {})));
afterEach(() => vi.unstubAllGlobals());

const navigation = () => screen.getByRole("navigation", { name: "Site" });

// A bundle with forecast files and new documents, which the Explorer, the Energy pages and Latest changes need.
const published = () => vi.stubGlobal("fetch", (url: string, options?: RequestInit) =>
  url === "/api/forecasts/current.json" ? Promise.resolve(Response.json({ version: "one" })) :
  options?.method === "HEAD" ? Promise.resolve({ ok: true }) : new Promise(() => {}));

// The bar as a visitor meets it: each entry, with a menu's pages once it is open.
async function openBar() {
  const entries: [string, string | [string, string][]][] = [];
  for (const item of Array.from(document.getElementById("site-tabs")!.children) as HTMLElement[]) {
    const button = within(item).queryByRole("button");
    if (button) await userEvent.click(button);
    const links = within(item).getAllByRole("link").map((a) => [a.textContent!, a.getAttribute("href")!] as [string, string]);
    entries.push(button ? [button.textContent!, links] : links[0]);
  }
  return entries;
}

test("the navigation groups the energy pages under Energy and the site's own pages under About", async () => {
  published();
  render(<Site path="/sources" />);
  await within(navigation()).findByRole("button", { name: "Energy" });
  expect(await openBar()).toEqual([
    ["Home", "/"],
    ["Energy", [["Oil", "/oil"], ["Gas", "/gas"], ["Electricity", "/electricity"], ["Renewables", "/renewables"]]],
    ["Economy", [["Inflation", "/inflation"], ["Interest rates", "/interest-rates"]]],
    ["Forecast Explorer", "/forecasts"],
    ["Latest changes", "/latest"],
    ["Research Assistant", "/ask"],
    ["Shared Research", "/answers"],
    ["About", [["Sources", "/sources"], ["How It Works", "/how-it-works"], ["MCP", "/mcp-server"]]],
  ]);
  expect(within(navigation()).getByRole("button", { name: "About" })).toHaveAttribute("aria-current", "true");
  expect(within(navigation()).getByRole("link", { name: "Sources" })).toHaveAttribute("aria-current", "page");
  expect(within(navigation()).getAllByRole("link", { current: "page" })).toHaveLength(1);
  expect(screen.getByRole("heading", { level: 1, name: "Sources" })).toBeInTheDocument();
});

test("a menu with no page to offer is not shown", () => {
  render(<Site path="/" />);
  expect(within(navigation()).queryByRole("button", { name: "Energy" })).toBeNull();
  expect(within(navigation()).queryByRole("button", { name: "Economy" })).toBeNull();
  expect(within(navigation()).getByRole("button", { name: "About" })).toBeInTheDocument();
});

test("a menu opens from the keyboard, and Escape closes it and puts focus back on its button", async () => {
  published();
  render(<Site path="/" />);
  const energy = await within(navigation()).findByRole("button", { name: "Energy" });
  expect(energy).toHaveAttribute("aria-expanded", "false");
  expect(within(navigation()).queryByRole("link", { name: "Gas" })).toBeNull();

  within(navigation()).getByRole("link", { name: "Home" }).focus();
  await userEvent.tab();
  expect(energy).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(energy).toHaveAttribute("aria-expanded", "true");
  await userEvent.tab();
  const oil = within(navigation()).getByRole("link", { name: "Oil" });
  expect(oil).toHaveFocus();
  expect(document.getElementById(energy.getAttribute("aria-controls")!)).toContainElement(oil);
  await userEvent.keyboard("{Escape}");
  expect(energy).toHaveAttribute("aria-expanded", "false");
  expect(energy).toHaveFocus();

  // Tabbing on past the last page closes it, so it never covers what has the focus.
  await userEvent.keyboard(" ");
  await userEvent.tab();
  await userEvent.tab();
  await userEvent.tab();
  await userEvent.tab();
  expect(energy).toHaveAttribute("aria-expanded", "true");
  await userEvent.tab();
  expect(within(navigation()).getByRole("button", { name: "Economy" })).toHaveFocus();
  expect(energy).toHaveAttribute("aria-expanded", "false");
});

test("one menu is open at a time, and a press elsewhere or choosing a page closes it", async () => {
  published();
  render(<Site path="/" />);
  const energy = await within(navigation()).findByRole("button", { name: "Energy" });
  const about = within(navigation()).getByRole("button", { name: "About" });
  await userEvent.click(energy);
  await userEvent.click(about);
  expect(energy).toHaveAttribute("aria-expanded", "false");
  expect(about).toHaveAttribute("aria-expanded", "true");
  await userEvent.click(screen.getByRole("heading", { level: 1 }));
  expect(about).toHaveAttribute("aria-expanded", "false");
  // The empty part of the bar counts as elsewhere.
  await userEvent.click(about);
  await userEvent.click(navigation());
  expect(about).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(energy);
  await userEvent.click(within(navigation()).getByRole("link", { name: "Gas" }));
  expect(energy).toHaveAttribute("aria-expanded", "false");
});

test("the forecast link appears when this bundle has forecast files", async () => {
  vi.stubGlobal("fetch", (url: string, options?: RequestInit) =>
    url === "/api/forecasts/current.json" ? Promise.resolve(Response.json({ version: "one" })) :
    url === "/api/forecasts/one/index.json" && options?.method === "HEAD"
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
    within(navigation()).getByRole("link", { name: "Shared Research" }));

  await userEvent.tab();
  await userEvent.tab();
  expect(menu).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(menu).toHaveAttribute("aria-expanded", "true");
  await userEvent.tab();
  expect(within(navigation()).getByRole("link", { name: "Home" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  expect(menu).toHaveAttribute("aria-expanded", "false");
  expect(menu).toHaveFocus();

  await userEvent.click(menu);
  await userEvent.click(menu);
  expect(menu).toHaveAttribute("aria-expanded", "false");

  // A group inside it closes first; the next Escape closes the menu.
  await userEvent.click(menu);
  const about = within(navigation()).getByRole("button", { name: "About" });
  await userEvent.click(about);
  await userEvent.keyboard("{Escape}");
  expect(about).toHaveAttribute("aria-expanded", "false");
  expect(about).toHaveFocus();
  expect(menu).toHaveAttribute("aria-expanded", "true");
  await userEvent.keyboard("{Escape}");
  expect(menu).toHaveAttribute("aria-expanded", "false");
  expect(menu).toHaveFocus();

  // Choosing a tab closes the menu.
  await userEvent.click(menu);
  await userEvent.click(about);
  await userEvent.click(within(navigation()).getByRole("link", { name: "MCP" }));
  expect(menu).toHaveAttribute("aria-expanded", "false");
});

test("every existing path opens its page inside the layout, with the footer once; the dashboard, the replay, the chart prototype and the unavailable Forecast Explorer in no tab", () => {
  const pages = {
    "/": "How energy forecasts change, and why",
    "/ask": "Energy and economics research assistant",
    "/answers": "Shared answers",
    "/sources": "Sources",
    "/how-it-works": "How It Works",
    "/privacy": "Privacy",
    "/mcp-server": "Use the archive from your AI assistant",
    "/dashboard": "Dashboard",
    "/forecasts": "Forecast Explorer",
    "/latest": "Latest changes",
    "/oil": "Oil",
    "/gas": "Gas",
    "/electricity": "Electricity",
    "/renewables": "Renewables",
    "/replay": "Forecast replay",
    "/prototype/chart": "How EIA’s Henry Hub forecast moved, edition by edition",
  };
  for (const [path, title] of Object.entries(pages)) {
    const { unmount } = render(<Site path={path} />);
    expect(screen.getByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(navigation()).toBeInTheDocument();
    expect(screen.getAllByRole("contentinfo")).toHaveLength(1);
    expect(within(screen.getByRole("contentinfo")).getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
    expect(within(navigation()).queryByRole("link", { name: /dashboard|chart|prototype|forecast|replay/i })).not.toBeInTheDocument();
    unmount();
  }
  render(<Site path="/answers/abc123" />);
  expect(within(navigation()).getByRole("link", { name: "Shared Research" })).toHaveAttribute("aria-current", "page");
});

test("a path with no page says so and leads back, and a slash at the end changes nothing", () => {
  const { unmount } = render(<Site path="/no-such-page" />);
  const main = within(screen.getByRole("main"));
  expect(main.getByRole("heading", { level: 1, name: "Page not found" })).toBeInTheDocument();
  expect(main.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["/", "/ask"]);
  expect(document.title).toBe("Page not found · Energy and economics research");
  unmount();
  render(<Site path="/oil/" />);
  expect(screen.getByRole("heading", { level: 1, name: "Oil" })).toBeInTheDocument();
  expect(within(navigation()).queryByRole("link", { current: "page" })).toBeNull(); // its menu waits for the forecast files
});

test("each page names itself in the browser's tab", () => {
  for (const [path, title] of [["/", ""], ["/ask", "Research Assistant · "], ["/oil", "Oil · "], ["/replay", "Forecast replay · "],
    ["/answers/abc123", "Shared answer · "], ["/privacy", "Privacy · "]]) {
    const { unmount } = render(<Site path={path} />);
    expect(document.title).toBe(`${title}Energy and economics research`);
    unmount();
  }
});

test("documents alone enable Latest changes without enabling an empty Explorer", async () => {
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("/current.json") ? Response.json({ version: "one" }) : url.endsWith("/documents.json")
    ? Response.json({format: "new-documents/1", collected_on: "2026-04-08", publishers: []})
    : new Response(null, { status: 404 }));
  render(<Site path="/latest" />);
  expect(await within(navigation()).findByRole("link", { name: "Latest changes" })).toHaveAttribute("aria-current", "page");
  expect(within(navigation()).queryByRole("link", { name: "Forecast Explorer" })).toBeNull();
  expect(await screen.findByText(/No new documents/)).toBeVisible();
});
