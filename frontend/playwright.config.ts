import { defineConfig, devices } from "@playwright/test";

/**
 * Browser happy path (14E). Runs against a running stack: the API, the worker and this app.
 * See docs/MVP_ACCEPTANCE.md ("Browser check") for how to start one with its own database.
 *
 *   E2E_BASE_URL   the dashboard (default http://localhost:3000)
 *   E2E_EMAIL      an owner account in that stack
 *   E2E_PASSWORD
 *   E2E_CHANNEL    optional: "chrome" to use the installed Google Chrome instead of Playwright's
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        ...(process.env.E2E_CHANNEL ? { channel: process.env.E2E_CHANNEL } : {}),
      },
    },
  ],
});
