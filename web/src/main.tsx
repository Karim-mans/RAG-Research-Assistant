import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ChartPrototypePage } from "./chart/ChartPrototypePage";
import { DashboardPage } from "./DashboardPage";
import { McpServerPage } from "./McpServerPage";
import { PrivacyPage } from "./PrivacyPage";
import { sharedAnswerId } from "./ShareLink";
import { SharedAnswerPage } from "./SharedAnswerPage";
import { SharedAnswersPage } from "./SharedAnswersPage";
import { SourcesPage } from "./SourcesPage";
import "./styles.css";

function Page() {
  const path = window.location.pathname;
  if (path === "/sources") return <SourcesPage />;
  if (path === "/answers") return <SharedAnswersPage />;
  if (path === "/privacy") return <PrivacyPage />;
  // Not /mcp itself: the proxy sends that path to the server.
  if (path === "/mcp-server") return <McpServerPage />;
  // Karim's own page: linked from nowhere, and its figures need the password.
  if (path === "/dashboard") return <DashboardPage />;
  // The forecast chart on a hand-made sample, to try before the forecast data exists; linked from nowhere.
  if (path === "/prototype/chart") return <ChartPrototypePage />;
  const shared = sharedAnswerId(path);
  if (shared) return <SharedAnswerPage id={shared} />;
  return <App />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Page />
  </StrictMode>,
);
