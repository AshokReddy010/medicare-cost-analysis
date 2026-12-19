import { defineConfig, devices } from "@playwright/test";

// Runs against the API serving the built front end and the synthetic dev database (see ../../tests/test_api.py).
export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: process.env.RX_BASE_URL ?? "http://127.0.0.1:8010",
    launchOptions: process.env.RX_CHROME ? { executablePath: process.env.RX_CHROME } : {},
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "phone", use: { ...devices["Pixel 7"] } },
  ],
});
