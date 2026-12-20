import { defineConfig, devices } from "@playwright/test";

// The smoke test drives the built page, served by `vite preview` (whose proxy sends /api to port 8000, as in
// development), against the API with a fake run_question (tests/fake_site.py): no API keys, no paid calls. It uses the
// installed Google Chrome, so nothing is downloaded; GitHub's Ubuntu runners have it too. With SITE_URL set, no server is
// started and the checks run on that site (paused.spec.ts).
export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: { baseURL: process.env.SITE_URL ?? "http://127.0.0.1:4173", channel: "chrome", trace: "off" },
  projects: [
    { name: "desktop", use: { viewport: { width: 1280, height: 800 } } },
    { name: "phone", use: { ...devices["Pixel 7"] } },
  ],
  webServer: process.env.SITE_URL ? undefined : [
    {
      command: "uv run --locked python -m tests.fake_site --port 8000",
      cwd: "..",
      url: "http://127.0.0.1:8000/api/health",
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "npm run build && npx vite preview --host 127.0.0.1 --port 4173 --strictPort",
      url: "http://127.0.0.1:4173",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
