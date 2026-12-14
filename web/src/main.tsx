import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { SharedAnswerPage } from "./SharedAnswerPage";
import { SourcesPage } from "./SourcesPage";
import "./styles.css";

function Page() {
  const path = window.location.pathname;
  if (path === "/sources") return <SourcesPage />;
  // A shared answer's link (ShareLink.sharePath).
  const shared = path.match(/^\/answers\/([^/]+)\/?$/);
  if (shared) return <SharedAnswerPage id={decodeURIComponent(shared[1])} />;
  return <App />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Page />
  </StrictMode>,
);
