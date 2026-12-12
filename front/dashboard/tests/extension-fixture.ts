import { readFile } from "node:fs/promises";
import type { Page, Route } from "@playwright/test";
import { expect } from "@playwright/test";
import { record, records } from "../shared/records.ts";
import type { graphQL } from "./graphql-fixture.ts";

export interface FixtureRelease {
  capabilityId: string;
  version: string;
  revision: string;
  frontend: Record<string, unknown>;
}

const capabilityId = "utils.input.email";
const version = "1.0.0";
const revision = "3ff07a7e-1626-41cd-a932-99e428702c60";

/** Discover the descriptor shipped in the Utils manifest. */
export const utilsExtension = async (): Promise<FixtureRelease> => {
  const manifestPath = process.env.GALADRIL_TEST_UI_MANIFEST;
  if (!manifestPath)
    throw new Error("Missing browser test input for the Utils manifest");

  const manifest = await readFile(manifestPath, "utf8");
  const manifestData: unknown = JSON.parse(manifest);
  const frontend = record(record(record(manifestData).frontend)[capabilityId]);
  expect(frontend).toMatchObject({
    version: 1,
    entries: expect.arrayContaining([
      expect.objectContaining({ id: "email", kind: "settings" }),
    ]),
  });
  return { capabilityId, version, revision, frontend };
};

/** Return the admitted UI descriptors for the fixture's current session. */
export const extensionQuery = (
  route: Route,
  input: ReturnType<typeof graphQL>,
  releases: readonly FixtureRelease[],
): Promise<void> | undefined => {
  if (input.query.includes("extensionUi"))
    return route.fulfill({
      json: { data: { extensionUi: JSON.stringify(releases) } },
    });
};

/** Approved catalog rows mirror the active releases admitted by the fixture. */
export const extensionMarketplace = (
  route: Route,
  input: ReturnType<typeof graphQL>,
  releases: readonly FixtureRelease[],
): Promise<void> | undefined => {
  if (!input.query.includes("pluginMarketplace")) return;
  const active = releases.map(
    ({ capabilityId, version, revision, frontend }) => {
      const entry = records(frontend.entries).find(
        (item) => item.kind === "settings",
      );
      const name =
        typeof entry?.title === "string" ? entry.title : capabilityId;
      return {
        capabilityId,
        version,
        revision,
        state: "active",
        canManage: false,
        marketplace: {
          name:
            capabilityId === "utils.input.email" ? "Utils" : `${name} plugin`,
          description: "Approved for this test organization.",
          publisher:
            capabilityId === "utils.input.email" ? "Galadril" : "Field Lab",
          origin: "community",
          configurationRequired: true,
        },
      };
    },
  );
  return route.fulfill({
    json: { data: { pluginMarketplace: JSON.stringify(active) } },
  });
};

/** Address one authorized settings entry of an exact installed release. */
export const configurationPath = (
  { capabilityId, version }: FixtureRelease,
  configure: string,
) =>
  "/marketplace?" +
  new URLSearchParams({
    view: "installations",
    plugin: capabilityId,
    version,
    configure,
  });

/** Mutations must carry the independently scoped Registry activation revision. */
export const expectExtensionOperation = (
  input: ReturnType<typeof graphQL>,
  { capabilityId, version, revision }: FixtureRelease,
) => {
  expect(input.variables).toMatchObject({ capabilityId, version, revision });
};

/** Reuse the compiled application shell for routes the Playwright fixture owns. */
export const installExtensionShell = async (page: Page, paths: RegExp) => {
  const shell = await page.request.get("/login");
  await page.route(paths, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
};

/** Give each test an explicit subject and tenant without a real login. */
export const extensionSession = (tenant: string, subject: string) => ({
  subject,
  tenant,
  expiresAt: Math.floor(Date.now() / 1000) + 3600,
  requiresPasskey: false,
});
