import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { SourcesPage } from "./SourcesPage";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {window.location.pathname === "/sources" ? <SourcesPage /> : <App />}
  </StrictMode>,
);
