import { copyFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { delimiter, dirname, resolve, join } from "node:path";
import { stageFrontend } from "../../testing/stage.ts";
import { createServer } from "node:net";

const stage = stageFrontend(resolve(process.cwd(), ".."), "dashboard");
process.on("exit", stage.cleanup);
const require = createRequire(resolve(stage.path, "package.json"));
const requireUi = createRequire(resolve(stage.path, "../ui/package.json"));
const studioDemo = process.env.GALADRIL_STUDIO_DEMO_TEST === "1";
if (!studioDemo) {
  copyFileSync(
    "../../plugins/utils/src/galadril_plugins/utils/plugin.json",
    join(stage.path, "utils-manifest.json"),
  );
}
const fontRoots = ["@ibm/plex-sans", "@ibm/plex-mono"].map((name) =>
  dirname(requireUi.resolve(`${name}/package.json`)),
);
const environment: NodeJS.ProcessEnv = {
  ...process.env,
  GALADRIL_UI_TEST_FONT_ROOTS: fontRoots.join(delimiter),
  GALADRIL_UI_TEST_SOURCE_ROOT: resolve(process.cwd(), ".."),
  NODE_PATH: [resolve(stage.path, "../node_modules"), process.env.NODE_PATH]
    .filter(Boolean)
    .join(delimiter),
};
if (environment.GALADRIL_UI_CSS_REPORT === "1") {
  environment.GALADRIL_UI_TEST_DEV = "0";
}
if (!environment.GALADRIL_UI_TEST_ORIGIN) {
  if (environment.GALADRIL_UI_TEST_DEV !== "1")
    environment.GALADRIL_BROWSER_ASSETS = join(
      stage.path,
      ".output/public/_nuxt",
    );
  const reservation = createServer();
  await new Promise<void>((resolve, reject) => {
    reservation.once("error", reject);
    reservation.listen(0, "127.0.0.1", resolve);
  });
  const address = reservation.address();
  if (!address || typeof address === "string")
    throw new Error("Missing fixture port");
  environment.GALADRIL_UI_TEST_PORT = String(address.port);
  await new Promise<void>((resolve, reject) =>
    reservation.close((error) => (error ? reject(error) : resolve())),
  );
}
const runner = spawn(
  process.execPath,
  [
    require.resolve("@playwright/test/cli"),
    "test",
    "--config",
    join(
      stage.path,
      studioDemo
        ? "tests/playwright-demo.config.ts"
        : "tests/playwright-ui.config.ts",
    ),
    ...process.argv.slice(2),
  ],
  { stdio: "inherit", env: environment, cwd: stage.path },
);
runner.on("error", () => {
  process.exitCode = 1;
});
runner.on("exit", (code) => {
  process.exitCode = code ?? 1;
});
process.on("SIGTERM", () => runner.kill("SIGTERM"));
process.on("SIGINT", () => runner.kill("SIGINT"));
