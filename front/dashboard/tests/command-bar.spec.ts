import { expect, type Page } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import { graphQL } from "./graphql-fixture.ts";

async function openPalette(page: Page) {
  await page
    .getByRole("button", { name: "Quick search or actions..." })
    .click();
  const dialog = page.getByRole("dialog", { name: "Search Galadril" });
  await expect(dialog).toBeVisible();
  return dialog;
}

async function startDashboard(page: Page) {
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "owner",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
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
  const shell = await page.request.get("/login");
  await page.route(/\/ontology$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  const [catalog] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().postData()?.includes("golOntologies") === true,
    ),
    page.goto("/ontology"),
  ]);
  expect(catalog.ok()).toBe(true);
  await expect(
    page.getByRole("heading", { name: "Ontologies", exact: true }),
  ).toBeVisible();
}

for (const outcome of [
  "allowed",
  "denied",
  "dismissed",
  "invalidated",
] as const) {
  test(`command palette binds staging to the initiating view (${outcome})`, async ({
    page,
  }) => {
    const started = Promise.withResolvers<undefined>();
    const release = Promise.withResolvers<undefined>();
    await page.route("**/graphql", async (route) => {
      const { query } = graphQL(route.request().postDataJSON());
      if (!query.includes("mutation RequestStaging"))
        return route.fulfill({
          json: { data: { golOntologies: [], golOntologyCanManage: false } },
        });
      started.resolve(undefined);
      await release.promise;
      return route.fulfill({
        json:
          outcome === "denied"
            ? { errors: [{ message: "Upload denied by the fixture" }] }
            : {
                data: {
                  requestStagingUpload: {
                    uploadUrl: "/fixture-upload",
                    stagingKey: "fixture-key",
                  },
                },
              },
      });
    });
    await startDashboard(page);

    const palette = await openPalette(page);
    const input = palette.getByRole("textbox", { name: "Search Galadril" });
    const staging = page.getByRole("dialog", { name: "Upload a resource" });
    await expect(
      palette.getByText("Manage people", { exact: true }),
    ).toHaveCount(0);
    const isStagingRequest = (body: string | null) =>
      body?.includes("mutation RequestStaging") === true;
    const cancelled = outcome === "dismissed" || outcome === "invalidated";
    const completed = cancelled
      ? page.waitForEvent("requestfailed", {
          predicate: (request) => isStagingRequest(request.postData()),
        })
      : page.waitForResponse((response) =>
          isStagingRequest(response.request().postData()),
        );
    await palette
      .getByText("Upload a document or image", { exact: true })
      .click();
    try {
      await started.promise;
      if (outcome === "dismissed") {
        await input.press("Escape");
      } else if (outcome === "invalidated") {
        await page.evaluate(() =>
          window.dispatchEvent(new Event("pengolo-access-invalidated")),
        );
      }
      if (cancelled) {
        await completed;
        await expect(palette).toBeHidden();
        await openPalette(page);
      }
    } finally {
      release.resolve(undefined);
    }

    await completed;
    if (outcome === "allowed") {
      await expect(staging).toBeVisible();
      await expect(palette).toBeHidden();
    } else if (outcome === "denied") {
      await expect(
        palette.getByText("Upload denied by the fixture"),
      ).toBeVisible();
      await expect(staging).toBeHidden();
    } else {
      await input.fill("a different query");
      await expect(input).toHaveValue("a different query");
      await expect(staging).toBeHidden();
    }
  });
}

test("command palette aborts a dismissed search and starts the next query afresh", async ({
  page,
}) => {
  const started = Promise.withResolvers<undefined>();
  const release = Promise.withResolvers<undefined>();
  await page.route("**/graphql", async (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (!query.includes("globalSearchPage"))
      return route.fulfill({
        json: { data: { golOntologies: [], golOntologyCanManage: false } },
      });
    if (variables.query === "interrupted") {
      started.resolve(undefined);
      await release.promise;
    }
    return route.fulfill({
      json: {
        data: {
          globalSearchPage: {
            items: [
              { kind: "entity_state", entityId: String(variables.query) },
            ],
            navigation: [],
            after: null,
          },
        },
      },
    });
  });
  await startDashboard(page);
  const palette = await openPalette(page);
  const input = palette.getByRole("textbox", { name: "Search Galadril" });
  await input.fill("interrupted");
  try {
    await started.promise;
    const aborted = page.waitForEvent("requestfailed", {
      predicate: (request) =>
        request.postData()?.includes("interrupted") === true,
    });
    await input.press("Escape");
    await aborted;
  } finally {
    release.resolve(undefined);
  }
  await expect(palette).toBeHidden();
  await openPalette(page);
  await expect(input).toHaveValue("");
  await input.fill("current");
  await expect(
    palette.getByText("Entity: current", { exact: true }),
  ).toBeVisible();
  await expect(
    palette.getByText("Entity: interrupted", { exact: true }),
  ).toBeHidden();
});
