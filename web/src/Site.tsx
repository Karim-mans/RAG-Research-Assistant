import { useEffect, type ReactNode } from "react";
import { App } from "./App";
import { BriefingPage, BriefingsPage } from "./briefing/BriefingPage";
import { briefingAddress } from "./briefing/briefing";
import { ChartPrototypePage } from "./chart/ChartPrototypePage";
import { DashboardPage } from "./DashboardPage";
import { ForecastExplorerPage } from "./forecast/ForecastExplorerPage";
import { CompareForecastersPage } from "./forecasters/CompareForecastersPage";
import { HomePage } from "./home/HomePage";
import { HowItWorksPage } from "./HowItWorksPage";
import { InflationPage } from "./inflation/InflationPage";
import { LatestPage } from "./latest/LatestPage";
import { McpServerPage } from "./McpServerPage";
import { NotFoundPage } from "./NotFoundPage";
import { cannotShow, Part } from "./Part";
import { PrivacyPage } from "./PrivacyPage";
import { RatesPage } from "./rates/RatesPage";
import { useHas } from "./publication";
import { RecordPage } from "./RecordPage";
import { ReplayPage } from "./replay/ReplayPage";
import { sharedAnswerId } from "./ShareLink";
import { SharedAnswerPage } from "./SharedAnswerPage";
import { SharedAnswersPage } from "./SharedAnswersPage";
import { SiteFooter } from "./SiteFooter";
import { SiteNav } from "./SiteNav";
import { SourcesPage } from "./SourcesPage";
import { currentTab, TABS } from "./tabs";
import { TopicPage } from "./topic/TopicPage";
import { TOPICS } from "./topic/topics";

// Pages served only while their tab is on.
const NEW_PAGES: Record<string, ReactNode> = {
  "/latest": <LatestPage />,
  "/how-it-works": <HowItWorksPage />,
};

const SITE = "Energy and economics research";

// The names of the pages in no tab, for the browser's own tab; the others go by their tab's label.
const UNTABBED: Record<string, string> = {
  "/replay": "Forecast replay",
  "/forecasts/compare": "Compare forecasters",
  "/privacy": "Privacy",
  "/dashboard": "Dashboard",
  "/prototype/chart": "Chart prototype",
};

function titleFor(path: string) {
  if (path === "/") return SITE;
  const name = UNTABBED[path] ?? (sharedAnswerId(path) ? "Shared answer" : TABS.find((tab) => tab.on && tab.path === path)?.label);
  return `${name ?? "Page not found"} · ${SITE}`;
}

// The page for a path. Paths with no page, and pages not switched on, say so.
function pageFor(path: string): ReactNode {
  if (path in NEW_PAGES && TABS.some((tab) => tab.on && tab.path === path)) return NEW_PAGES[path];
  if (path === "/") return <HomePage />;
  if (path === "/ask") return <App />;
  if (path === "/forecasts") return <ForecastExplorerPage />;
  // A view of the Explorer, reached from it; no page until there are forecasters to compare (CompareForecastersPage).
  if (path === "/forecasts/compare") return <CompareForecastersPage />;
  // Reached from the Oil and Gas pages and the Explorer; in no tab.
  if (path === "/replay") return <ReplayPage />;
  if (path in TOPICS) return <TopicPage topic={TOPICS[path]} />;
  if (path === "/inflation") return <InflationPage />;
  if (path === "/interest-rates") return <RatesPage />;
  if (path === "/sources") return <SourcesPage />;
  if (path === "/answers") return <SharedAnswersPage />;
  if (path === "/privacy") return <PrivacyPage />;
  // Not /mcp itself: the proxy sends that path to the server.
  if (path === "/mcp-server") return <McpServerPage />;
  // Karim's own page: in no tab, and its figures need the password.
  if (path === "/dashboard") return <DashboardPage />;
  // The forecast chart on a hand-made sample, to try before the forecast data exists; in no tab.
  if (path === "/prototype/chart") return <ChartPrototypePage />;
  // Published briefings and their list, reached from Home and the topic pages; in no tab.
  if (path === "/briefings") return <BriefingsPage />;
  const address = briefingAddress(path);
  if (address) return <BriefingPage day={address.day} version={address.version} />;
  const shared = sharedAnswerId(path);
  if (shared) return <SharedAnswerPage id={shared} />;
  return <NotFoundPage />;
}

// In place of a page that cannot be drawn at all; one of its parts alone says so in its own place (Part.tsx).
function BrokenPage() {
  return (
    <RecordPage title="Something went wrong" intro={cannotShow("This page")}>
      <p><a href="/ask">Ask the Research Assistant</a></p>
    </RecordPage>
  );
}

// The colour a page takes (ledger.css): the topic pages each have their own, the two Economy pages share one, and every
// other page has the site's blue.
function colorOf(path: string) {
  if (path in TOPICS) return path.slice(1);
  return currentTab(path)?.group === "Economy" ? "economy" : undefined;
}

// Every page inside one layout: the navigation bar above it and the footer below.
export function Site({ path: asked }: { path: string }) {
  // An address typed or shared with a slash at its end is the same page.
  const path = asked.replace(/\/+$/, "") || "/";
  useEffect(() => { document.title = titleFor(path); }, [path]);
  // Older bundles can still serve the assistant after rollback. Only link to pages whose files it has.
  const published = {
    "index.json": useHas("index.json"), "documents.json": useHas("documents.json"),
    "inflation.json": useHas("inflation.json"), "rates.json": useHas("rates.json"),
  };
  const tabs = TABS.filter(tab => tab.on && (!tab.needs || published[tab.needs]));
  return (
    <div data-topic={colorOf(path)}>
      <SiteNav tabs={tabs} current={currentTab(path)} />
      <Part key={path} fallback={<BrokenPage />}>{pageFor(path)}</Part>
      <SiteFooter />
    </div>
  );
}
