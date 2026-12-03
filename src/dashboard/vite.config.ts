import { readFileSync } from "node:fs";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8")) as { version: string };

export default defineConfig({
  plugins: [react()],
  // shown on the Settings page and sent with error reports; set GIT_SHA in CI / docker build (--build-arg GIT_SHA=...)
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
    __BUILD_TIME__: JSON.stringify(new Date().toISOString()),
    __GIT_SHA__: JSON.stringify(process.env.GIT_SHA || "dev"),
  },
  // unit tests only: the Playwright specs in e2e/ are run by `npm run e2e`
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
});
