import { defineConfig, devices } from "@playwright/test";

const isolated = process.env.ALDECI_LEGACY_FIXTURE === "1";

/**
 * ALdeci E2E Test Configuration
 *
 * Simulates on-prem customer deployment against a running backend (port 8000)
 * and frontend (port 5173). Uses real API data — no mocks.
 *
 * Reporters:
 *  - list: console output
 *  - html: built-in Playwright HTML report
 *  - allure-playwright: enterprise Allure reports (install: npm i -D allure-playwright)
 */
export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: 1,
  reporter: [
    ["list"],
    ["html", { open: "never" }],
    ["allure-playwright", { outputFolder: "allure-results", suiteTitle: "ALdeci CTEM+ E2E" }],
  ],
  timeout: 45_000,
  globalTimeout: isolated ? 1_320_000 : 600_000,
  expect: { timeout: 15_000 },
  use: {
    baseURL: isolated ? "http://localhost:15173" : "http://localhost:5173",
    // Isolated sign-in exercises real keys. Never put form inputs in a trace.
    trace: isolated ? "off" : "on-first-retry",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: [
    {
      command: isolated
        ? 'cd "$FIXOPS_DATA_DIR" && python -m uvicorn apps.api.app:app --host 127.0.0.1 --port 18080'
        : "cd ../.. && source .venv/bin/activate 2>/dev/null; OTEL_SDK_DISABLED=true python -m uvicorn apps.api.app:create_app --factory --port 8000",
      url: isolated ? "http://127.0.0.1:18080/health" : "http://localhost:8000/health",
      reuseExistingServer: !isolated,
      timeout: isolated ? 180_000 : 60_000,
    },
    {
      command: isolated ? "VITE_API_URL= npx vite --port 15173 --strictPort" : "npx vite --port 5173",
      url: isolated ? "http://localhost:15173" : "http://localhost:5173",
      reuseExistingServer: !isolated,
      timeout: 30_000,
    },
  ],
});
