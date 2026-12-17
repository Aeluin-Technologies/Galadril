import { test as base } from "@playwright/test";
import { dirname, join } from "node:path";

import type { BrowserCoverage } from "./browser-profile.ts";

export const test = base.extend<
  { browserCoverage: void },
  { profiles: BrowserCoverage | undefined }
>({
  profiles: [
    async ({}, use) => {
      if (!process.env.COVERAGE_DIR || process.env.GALADRIL_UI_TEST_ORIGIN) {
        await use(undefined);
        return;
      }
      const { BrowserCoverage } = await import("./browser-profile.ts");
      const profiles = new BrowserCoverage();
      try {
        await use(profiles);
      } finally {
        await profiles.finish();
      }
    },
    { scope: "worker" },
  ],
  browserCoverage: [
    async ({ page, baseURL, profiles }, use) => {
      const { COVERAGE_DIR, TEST_SRCDIR, TEST_WORKSPACE } = process.env;
      if (
        !COVERAGE_DIR ||
        !TEST_SRCDIR ||
        !TEST_WORKSPACE ||
        !baseURL ||
        !profiles
      ) {
        await use();
        return;
      }

      await page.coverage.startJSCoverage({ resetOnNavigation: false });
      try {
        await use();
      } finally {
        const profile = await page.coverage.stopJSCoverage();
        await profiles.observe(page.request, profile, {
          origin: new URL(baseURL).origin,
          workspace: join(TEST_SRCDIR, TEST_WORKSPACE),
          stagedFront: dirname(process.cwd()),
          directory: COVERAGE_DIR,
          assets: process.env.GALADRIL_BROWSER_ASSETS,
          diagnostics: process.env.TEST_UNDECLARED_OUTPUTS_DIR ?? COVERAGE_DIR,
        });
      }
    },
    { auto: true },
  ],
});
