import { defineConfig, type PlaywrightTestConfig } from "@playwright/test";
import { resolve } from "node:path";
import { tmpdir } from "node:os";
export function configuration(env: NodeJS.ProcessEnv): PlaywrightTestConfig {
  const port = Number(env.GALADRIL_UI_TEST_PORT);
  const origin = env.GALADRIL_UI_TEST_ORIGIN;
  return defineConfig({
    testDir: ".",
    projects: [
      { name: "dashboard", testMatch: "dashboard-ui.spec.ts" },
      {
        name: "workspace",
        testMatch: [
          "analytics-ui.spec.ts",
          "command-bar.spec.ts",
          "email-profile.spec.ts",
          "email-ui.spec.ts",
          "extension-ui.spec.ts",
          "models-ui.spec.ts",
          "acquisition-ui.spec.ts",
          "marketplace.spec.ts",
          "library-ui.spec.ts",
          "ontology-ui.spec.ts",
          "pipeline-ui.spec.ts",
        ],
        expect: { timeout: env.GALADRIL_UI_TEST_DEV === "1" ? 30_000 : 5_000 },
        use: {
          actionTimeout: env.GALADRIL_UI_TEST_DEV === "1" ? 60_000 : 15_000,
          trace: "retain-on-failure",
        },
      },
    ],
    // Coverage remaps V8 profiles per page. Only the staged production server
    // has immutable chunks and isolated browser contexts for concurrent files.
    workers:
      env.COVERAGE_DIR && !origin && env.GALADRIL_UI_TEST_DEV !== "1" ? 2 : 1,
    retries: 0,
    timeout: 90_000,
    expect: { timeout: 15_000 },
    reporter: "list",
    outputDir: resolve(
      env.TEST_UNDECLARED_OUTPUTS_DIR ?? tmpdir(),
      "dashboard-ui-results",
    ),
    use: {
      baseURL: origin ?? `http://127.0.0.1:${port}`,
      ignoreHTTPSErrors: origin === "https://localhost:8080",
      viewport: { width: 1440, height: 1000 },
    },
    webServer: origin
      ? undefined
      : {
          command:
            env.GALADRIL_UI_TEST_DEV === "1"
              ? "node node_modules/nuxt/bin/nuxt.mjs dev --envName ui-test --host 127.0.0.1 --port " +
                port
              : "node node_modules/nuxt/bin/nuxt.mjs build --envName ui-test && node .output/server/index.mjs",
          cwd: resolve(import.meta.dirname, ".."),
          url: `http://127.0.0.1:${port}/login`,
          timeout: 240_000,
          stdout: "pipe",
          stderr: "pipe",
          env: {
            NODE_ENV: "production",
            NUXT_TELEMETRY_DISABLED: "1",
            NITRO_HOST: "127.0.0.1",
            NITRO_PORT: String(port),
          },
        },
  });
}

export default configuration(process.env);
