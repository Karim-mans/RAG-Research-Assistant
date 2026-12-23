import { useEffect, useState, type ReactNode } from "react";
import { App } from "./App";
import { BriefingPage, BriefingsPage } from "./briefing/BriefingPage";
import { briefingAddress } from "./briefing/briefing";
import { ChartPrototypePage } from "./chart/ChartPrototypePage";
import { DashboardPage } from "./DashboardPage";
import { ForecastExplorerPage } from "./forecast/ForecastExplorerPage";
import { HomePage } from "./home/HomePage";
import { HowItWorksPage } from "./HowItWorksPage";
import { InflationPage } from "./inflation/InflationPage";
import { LatestPage } from "./latest/LatestPage";
import { McpServerPage } from "./McpServerPage";
import { NotFoundPage } from "./NotFoundPage";
import { PrivacyPage } from "./PrivacyPage";
import { RatesPage } from "./rates/RatesPage";
import { usePublication } from "./publication";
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

// Every page inside one layout: the navigation bar above it and the footer below.
export function Site({ path: asked }: { path: string }) {
  // An address typed or shared with a slash at its end is the same page.
  const path = asked.replace(/\/+$/, "") || "/";
  useEffect(() => { document.title = titleFor(path); }, [path]);
  // Older bundles can still serve the assistant after rollback. Only link to pages whose files it has.
  const [forecasts, setForecasts] = useState(false);
  const [latest, setLatest] = useState(false);
  const [inflation, setInflation] = useState(false);
  const [rates, setRates] = useState(false);
  const { has } = usePublication();
  useEffect(() => {
    let current = true;
    has("index.json").catch(() => false).then(found => current && setForecasts(found));
    has("documents.json").catch(() => false).then(found => current && setLatest(found));
    has("inflation.json").catch(() => false).then(found => current && setInflation(found));
    has("rates.json").catch(() => false).then(found => current && setRates(found));
    return () => { current = false; };
  }, [has]);
  const published = { "index.json": forecasts, "documents.json": latest, "inflation.json": inflation, "rates.json": rates };
  const tabs = TABS.filter(tab => tab.on && (!tab.needs || published[tab.needs]));
  return (
    <>
      <SiteNav tabs={tabs} current={currentTab(path)} />
      {pageFor(path)}
      <SiteFooter />
    </>
  );
}
