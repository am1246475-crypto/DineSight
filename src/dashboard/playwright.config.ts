import { defineConfig } from "@playwright/test";

// Runs against the built-in simulator, so no backend or camera is needed.
export default defineConfig({
  testDir: "e2e",
  // the first page load after the dev server starts compiles the charts library, which can take longer than 5 s
  expect: { timeout: 15_000 },
  use: { baseURL: "http://localhost:5173" },
  webServer: {
    command: "npm run dev -- --port 5173 --strictPort",
    url: "http://localhost:5173",
    env: { VITE_USE_MOCK: "true" },
    reuseExistingServer: !process.env.CI,
  },
});
