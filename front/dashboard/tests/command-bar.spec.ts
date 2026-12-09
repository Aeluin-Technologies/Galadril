import { readCssColors, readThemeColor } from "../../ui/src/testing.ts";
import { expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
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
    const input = palette.getByRole("combobox", { name: "Search Galadril" });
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

test("the shell exposes Pengolo state and opens a keyboard command palette", async ({
  page,
}, info) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route("**/graphql", (route) =>
    route.fulfill({
      json: {
        data: {
          golOntologies: [],
          golOntologyCanManage: false,
          globalSearchPage: { items: [], navigation: [], after: null },
          pengoloIdentity: {
            version: "ui",
            administrator: false,
            webSearchAvailable: false,
          },
          pengoloModels: { defaultModel: null, models: [] },
          pengoloProjects: [],
          pengoloChats: { items: [], after: null },
        },
      },
    }),
  );
  await startDashboard(page);
  const search = page.getByRole("button", {
    name: "Quick search or actions...",
    includeHidden: true,
  });
  const pengolo = page.getByRole("button", { name: "Pengolo", exact: true });
  await expect(pengolo).toHaveAttribute("aria-pressed", "false");
  const pengoloIcon = pengolo.locator("svg");
  await expect
    .poll(() => readCssColors(pengoloIcon, "color"))
    .toEqual([await readThemeColor(pengoloIcon, "--cds-text-primary")]);
  await expect(pengolo).toHaveCSS(
    "border-inline-start-color",
    "rgba(0, 0, 0, 0)",
  );
  await page.screenshot({
    path: info.outputPath("studio-shell-pengolo-inactive.png"),
  });
  const resting = await readCssColors(pengolo, "background-color");
  await pengolo.click();
  await expect(pengolo).toHaveAttribute("aria-pressed", "true");
  await expect
    .poll(() => readCssColors(pengoloIcon, "color"))
    .toEqual([await readThemeColor(pengoloIcon, "--cds-link-primary")]);
  await expect(pengolo).toHaveCSS("box-shadow", "none");
  await expect(
    page.getByRole("complementary", { name: "Pengolo assistant" }),
  ).toBeVisible();
  await expect
    .poll(() => readCssColors(pengolo, "background-color"))
    .not.toEqual(resting);
  await page.screenshot({
    path: info.outputPath("studio-shell-pengolo-active.png"),
  });
  await pengolo.click();
  await expect(pengolo).toHaveAttribute("aria-pressed", "false");
  await expect
    .poll(() => readCssColors(pengoloIcon, "color"))
    .toEqual([await readThemeColor(pengoloIcon, "--cds-text-primary")]);
  await expect(
    page.getByRole("complementary", { name: "Pengolo assistant" }),
  ).toBeHidden();

  await search.focus();
  await search.press("Tab");
  await expect(pengolo).toBeFocused();
  await expect(pengolo).not.toHaveCSS("box-shadow", "none");
  await search.focus();
  await search.press("Control+k");
  const palette = page.getByRole("dialog", { name: "Search Galadril" });
  const input = palette.getByRole("combobox", { name: "Search Galadril" });
  await expect(input).toBeFocused();
  await expect(search).toHaveAttribute("aria-expanded", "true");
  const first = await input.getAttribute("aria-activedescendant");
  expect(first).toBeTruthy();
  await input.press("ArrowDown");
  await expect(input).not.toHaveAttribute("aria-activedescendant", first ?? "");
  await expect(palette.getByRole("option", { selected: true })).toBeVisible();
  expect(
    (
      await new AxeBuilder({ page })
        .include("dialog[open]")
        .withTags(["wcag2a", "wcag2aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.screenshot({
    path: info.outputPath("studio-command-palette-desktop.png"),
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(palette.getByText(/Navigate$/)).toBeVisible();
  await page.screenshot({
    path: info.outputPath("studio-command-palette-mobile.png"),
  });
  await input.press("Escape");
  await expect(palette).toBeHidden();
  await expect(search).toBeFocused();
  await expect(search).toHaveAttribute("aria-expanded", "false");
  await search.press("Control+k");
  await input.fill("Pipelines");
  await expect(palette.getByRole("option", { selected: true })).toContainText(
    "Pipelines",
  );
  await input.press("Enter");
  await expect(page).toHaveURL(/\/pipeline$/);
});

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
  const input = palette.getByRole("combobox", { name: "Search Galadril" });
  await input.fill("interrupted");
  try {
    await started.promise;
    await expect(
      palette.getByRole("status").filter({ hasText: "Searching Galadril…" }),
    ).toBeVisible();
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
