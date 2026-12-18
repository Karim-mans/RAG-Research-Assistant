import { useEffect, useState, type ReactNode } from "react";
import { App } from "./App";
import { ChartPrototypePage } from "./chart/ChartPrototypePage";
import { DashboardPage } from "./DashboardPage";
import { ForecastExplorerPage } from "./forecast/ForecastExplorerPage";
import { HowItWorksPage } from "./HowItWorksPage";
import { LatestPage } from "./latest/LatestPage";
import { McpServerPage } from "./McpServerPage";
import { PrivacyPage } from "./PrivacyPage";
import { sharedAnswerId } from "./ShareLink";
import { SharedAnswerPage } from "./SharedAnswerPage";
import { SharedAnswersPage } from "./SharedAnswersPage";
import { SiteFooter } from "./SiteFooter";
import { SiteNav } from "./SiteNav";
import { SourcesPage } from "./SourcesPage";
import { currentTab, TABS } from "./tabs";

// A page whose ticket has not built it yet. It is served only once its tab is switched on, so visitors never see
// it; the ticket that builds the page puts the real one in its place in NEW_PAGES.
function Unbuilt({ title }: { title: string }) {
  return (
    <main>
      <h1>{title}</h1>
    </main>
  );
}

const NEW_PAGES: Record<string, ReactNode> = {
  "/home": <Unbuilt title="Home" />,
  "/latest": <LatestPage />,
  "/how-it-works": <HowItWorksPage />,
};

// The page for a path. Paths with no page, and pages not switched on, show the Research Assistant, as before.
function pageFor(path: string): ReactNode {
  if (path in NEW_PAGES && TABS.some((tab) => tab.on && tab.path === path)) return NEW_PAGES[path];
  if (path === "/forecasts") return <ForecastExplorerPage />;
  if (path === "/sources") return <SourcesPage />;
  if (path === "/answers") return <SharedAnswersPage />;
  if (path === "/privacy") return <PrivacyPage />;
  // Not /mcp itself: the proxy sends that path to the server.
  if (path === "/mcp-server") return <McpServerPage />;
  // Karim's own page: in no tab, and its figures need the password.
  if (path === "/dashboard") return <DashboardPage />;
  // The forecast chart on a hand-made sample, to try before the forecast data exists; in no tab.
  if (path === "/prototype/chart") return <ChartPrototypePage />;
  const shared = sharedAnswerId(path);
  if (shared) return <SharedAnswerPage id={shared} />;
  return <App />;
}

// Every page inside one layout: the navigation bar above it and the footer below.
export function Site({ path }: { path: string }) {
  // Older bundles can still serve the assistant after rollback. Only link to an available Explorer.
  const [forecasts, setForecasts] = useState(false);
  const [latest, setLatest] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/forecasts/index.json", { method: "HEAD", signal: controller.signal })
      .then(response => setForecasts(response.ok))
      .catch(() => setForecasts(false));
    fetch("/api/forecasts/documents.json", { method: "HEAD", signal: controller.signal })
      .then(response => setLatest(response.ok))
      .catch(() => setLatest(false));
    return () => controller.abort();
  }, []);
  const tabs = TABS.filter(tab => tab.on && (tab.path !== "/forecasts" || forecasts) && (tab.path !== "/latest" || latest));
  return (
    <>
      <SiteNav tabs={tabs} current={currentTab(path)} />
      {pageFor(path)}
      <SiteFooter />
    </>
  );
}
