import { defineConfig } from "@playwright/test";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

const port = Number(process.env.GALADRIL_UI_TEST_PORT);
const external = process.env.GALADRIL_UI_TEST_ORIGIN;
const baseURL = external ?? `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "../demo/tests",
  testMatch: "*.spec.ts",
  workers: 1,
  reporter: "list",
  outputDir: resolve(
    process.env.TEST_UNDECLARED_OUTPUTS_DIR ?? tmpdir(),
    "studio-demo-results",
  ),
  use: { baseURL, viewport: { width: 1440, height: 1000 } },
  webServer: external
    ? undefined
    : {
        command:
          "node node_modules/nuxt/bin/nuxt.mjs prepare && node node_modules/nuxt/bin/nuxt.mjs build demo && node demo/.output/server/index.mjs",
        cwd: resolve(import.meta.dirname, ".."),
        url: baseURL,
        timeout: 240_000,
        stderr: "pipe",
        env: {
          NITRO_HOST: "127.0.0.1",
          NITRO_PORT: String(port),
          NUXT_TELEMETRY_DISABLED: "1",
        },
      },
});
