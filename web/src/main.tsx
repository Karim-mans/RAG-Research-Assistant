import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { sharedAnswerId } from "./ShareLink";
import { SharedAnswerPage } from "./SharedAnswerPage";
import { SharedAnswersPage } from "./SharedAnswersPage";
import { SourcesPage } from "./SourcesPage";
import "./styles.css";

function Page() {
  const path = window.location.pathname;
  if (path === "/sources") return <SourcesPage />;
  if (path === "/answers" || path === "/answers/") return <SharedAnswersPage />;
  const shared = sharedAnswerId(path);
  if (shared) return <SharedAnswerPage id={shared} />;
  return <App />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Page />
  </StrictMode>,
);
