import { defineConfig } from "@playwright/test";
import { resolve } from "node:path";

const development = process.env.GALADRIL_UI_TEST_DEV === "1";

export default defineConfig({
  testDir: ".",
  testMatch: [
    "command-bar.spec.ts",
    "pipeline-ui.spec.ts",
    "ontology-ui.spec.ts",
    "email-ui.spec.ts",
    "email-profile.spec.ts",
    "library-ui.spec.ts",
  ],
  workers: 1,
  retries: 0,
  timeout: 90000,
  // Vite can still be transforming route modules when the document finishes loading.
  expect: { timeout: development ? 30_000 : 5_000 },
  outputDir: resolve(
    process.env.TEST_UNDECLARED_OUTPUTS_DIR ?? "/tmp",
    "pipeline-browser-results",
  ),
  use: {
    actionTimeout: development ? 60000 : 15000,
    trace: "retain-on-failure",
    baseURL: `http://127.0.0.1:${process.env.GALADRIL_UI_TEST_PORT}`,
    viewport: { width: 1440, height: 1000 },
  },
  webServer: {
    command: development
      ? `node node_modules/nuxt/bin/nuxt.mjs dev --envName ui-test --host 127.0.0.1 --port ${process.env.GALADRIL_UI_TEST_PORT}`
      : "node .output/server/index.mjs",
    cwd: resolve(import.meta.dirname, ".."),
    url: `http://127.0.0.1:${process.env.GALADRIL_UI_TEST_PORT}/login`,
    timeout: 120000,
    stdout: "pipe",
    stderr: "pipe",
    env: {
      PORT: process.env.GALADRIL_UI_TEST_PORT ?? "3102",
      HOST: "127.0.0.1",
      NUXT_TELEMETRY_DISABLED: "1",
    },
  },
});
