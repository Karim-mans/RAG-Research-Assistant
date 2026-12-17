/// <reference types="vitest/config" />
import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Only the two published result cells go into the browser bundle. A renamed or missing
// row must be addressed before publishing a page with stale or empty scores.
const evaluation = readFileSync(new URL("../README.md", import.meta.url), "utf8")
  .split(/^## Evaluation\s*$/m)[1]?.split(/^## /m)[0];
const columns = evaluation?.split("\n").find(line => line.startsWith("| Evaluation |"))
  ?.split("|").map(cell => cell.trim());
const resultIndex = columns?.indexOf("Latest result") ?? -1;

function latestResult(name: string) {
  const rows = evaluation?.split("\n").filter(line => line.startsWith(`| ${name} |`));
  const cells = rows?.[0]?.split("|").map(cell => cell.trim());
  if (rows?.length !== 1 || cells?.length !== columns?.length || !cells?.[resultIndex]) {
    throw new Error(`Check the ${name} result in the README evaluation table`);
  }
  return cells[resultIndex];
}

// In development the page calls the API through this proxy, so both share one origin as they will when deployed.
export default defineConfig({
  define: {
    __ASSISTANT_RESULT__: JSON.stringify(latestResult("Whole assistant")),
    __RETRIEVAL_RESULT__: JSON.stringify(latestResult("Retrieval")),
  },
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  // The page tests are under src/; e2e/ holds the Playwright smoke test (npm run smoke).
  test: { environment: "jsdom", globals: true, setupFiles: ["./src/test-setup.ts"], include: ["src/**/*.test.{ts,tsx}"] },
});
