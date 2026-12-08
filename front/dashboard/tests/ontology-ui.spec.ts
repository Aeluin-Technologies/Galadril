import { record } from "../shared/records.ts";
import { graphQL } from "./graphql-fixture.ts";
import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import type { Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

/** These fixtures verify UI contracts; interservice E2E runs use the real Gateway. */
async function fixture(page: Page, author = true, listed = true) {
  const saveRevisions: string[] = [];
  const state = {
    listed,
    saveRevisions,
    sourceReads: 0,
    saves: 0,
    publications: 0,
    revoked: false,
    source:
      'ontology communication.mail version "1.0.0" {\n  entity Message { field title: String; }\n}',
    revision: "source-1",
    generation: "generation-1",
  };
  const summary = () => ({
    ontologyId: "communication.mail",
    displayName: "Mail",
    sourceRevision: state.revision,
    activeGeneration: state.generation,
    activeSourceRevision: "source-1",
    status: "published",
  });
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) => {
    const body = graphQL(route.request().postDataJSON());
    const query: string = body.query;
    const variables: Record<string, unknown> = body.variables ?? {};
    if (query.includes("golOntologyCanManage"))
      return route.fulfill({
        json: { data: { golOntologyCanManage: author && !state.revoked } },
      });
    if (state.revoked && query.includes("gol"))
      return route.fulfill({ json: { errors: [{ message: "Unavailable" }] } });
    if (query.includes("golOntologies"))
      return route.fulfill({
        json: { data: { golOntologies: state.listed ? [summary()] : [] } },
      });
    if (query.includes("golOntologyPackages"))
      return route.fulfill({ json: { data: { golOntologyPackages: [] } } });
    if (query.includes("golOntologyWorkspace")) {
      state.sourceReads++;
      expect(author).toBe(true);
      return route.fulfill({
        json: {
          data: {
            golOntologyWorkspace: {
              summary: summary(),
              files: [{ path: "mail.gol", text: state.source }],
              diagnostics: [],
              dependencies: [],
            },
          },
        },
      });
    }
    if (query.includes("saveGolOntology")) {
      saveRevisions.push(
        typeof variables.expectedRevision === "string"
          ? variables.expectedRevision
          : "",
      );
      if (variables.expectedRevision !== state.revision)
        return route.fulfill({
          json: { errors: [{ message: "Revision changed" }] },
        });
      expect(variables.files).toEqual([
        { path: "mail.gol", text: expect.any(String) },
      ]);
      const files = variables.files;
      const file = record(Array.isArray(files) ? files[0] : undefined);
      if (typeof file.text !== "string") throw new Error("Expected GOL files");
      state.source = file.text;
      state.revision = `source-${++state.saves + 1}`;
      return route.fulfill({
        json: {
          data: {
            saveGolOntology: {
              summary: summary(),
              files,
              diagnostics: [],
              dependencies: [],
            },
          },
        },
      });
    }
    if (query.includes("validateGolOntology"))
      return route.fulfill({
        json: {
          data: {
            validateGolOntology: {
              ontologyId: "communication.mail",
              sourceRevision: state.revision,
              status: state.source.includes("broken") ? "invalid" : "valid",
              diagnostics: state.source.includes("broken")
                ? [
                    {
                      code: "GOL_SYNTAX",
                      message: "Expected declaration",
                      path: "mail.gol",
                      start: 0,
                      end: 6,
                      severity: "error",
                    },
                  ]
                : [],
              dependencies: [],
            },
          },
        },
      });
    if (query.includes("publishGolOntology")) {
      expect(variables.sourceRevision).toBe(state.revision);
      expect(variables.expectedGeneration).toBe(state.generation);
      state.generation = `generation-${++state.publications + 1}`;
      return route.fulfill({
        json: {
          data: {
            publishGolOntology: {
              ontologyId: "communication.mail",
              sourceRevision: state.revision,
              generation: state.generation,
            },
          },
        },
      });
    }
    if (query.includes("golOntologySymbols"))
      return route.fulfill({
        json: {
          data: {
            golOntologySymbols: {
              generation: state.generation,
              symbols: [
                {
                  key: "communication.mail::Message@1.0.0",
                  name: "Message",
                  kind: "entity",
                  references: [],
                  properties: [
                    { key: "Message.title", name: "title", typeName: "String" },
                  ],
                },
              ],
            },
          },
        },
      });
    if (query.includes("golOntologySchema")) {
      expect(variables.generation).toBe(state.generation);
      expect(variables.fields).toEqual(["title"]);
      return route.fulfill({
        json: {
          data: {
            golOntologySchema: {
              type: "object",
              properties: { title: { type: "string" } },
              additionalProperties: false,
            },
          },
        },
      });
    }
    expect(query).not.toMatch(
      /pluginOntologies|ontologyWorkspace|saveOntologyDraft|publishOntology/,
    );
    return route.fulfill({ json: { data: {} } });
  });
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  const shell = await page.request.get("/login");
  await page.route(/\/ontology(?:\/[^?]*)?(?:\?.*)?$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  return state;
}

test("the Registry toolbar adapts to the workspace and Pengolo opens above its results", async ({
  page,
}, info) => {
  const state = await fixture(page, false);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/ontology");
  const main = page.getByRole("main");
  const heading = main.getByRole("heading", { name: "Ontologies", level: 1 });
  const search = page.getByRole("textbox", { name: "Search ontologies" });
  const searchRegion = page.getByRole("search", { name: "Ontologies" });
  const result = page.getByRole("link", { name: "Mail", exact: true });
  await expect(result).toBeVisible();
  await expect(
    searchRegion.getByText("1 ontology", { exact: true }),
  ).toBeVisible();
  const before = await Promise.all([
    main.boundingBox(),
    search.boundingBox(),
    result.boundingBox(),
  ]);
  const searchRatio = (before[1]?.width ?? 0) / (before[0]?.width ?? 1);
  expect(searchRatio).toBeGreaterThan(0.25);
  expect(searchRatio).toBeLessThan(0.5);
  expect((await searchRegion.boundingBox())?.x).toBe(
    (await heading.boundingBox())?.x,
  );

  const pengolo = page.getByRole("button", { name: "Pengolo", exact: true });
  await pengolo.click();
  const drawer = page.getByRole("complementary", { name: "Pengolo assistant" });
  await expect(drawer).toBeVisible();
  await expect(drawer).toHaveCSS("position", "fixed");
  expect(
    await drawer.evaluate((element) => element.parentElement === document.body),
  ).toBe(true);
  expect(
    await Promise.all([
      main.boundingBox(),
      search.boundingBox(),
      result.boundingBox(),
    ]),
  ).toEqual(before);
  await pengolo.click();
  await expect(drawer).toBeHidden();
  await page.screenshot({
    path: info.outputPath("registry-search-desktop.png"),
  });

  await search.fill("unknown ontology");
  await expect(result).toHaveCount(0);
  await expect(
    searchRegion.getByText("0 ontologies", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "No matching ontologies" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Clear ontology search" }).click();
  await expect(search).toHaveValue("");
  await expect(result).toBeVisible();

  state.listed = false;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  const empty = page.getByRole("heading", {
    name: "No authorized ontologies found.",
  });
  await expect(empty).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Registry documentation" }),
  ).toBeVisible();
  await expect(
    main.locator('svg[aria-hidden="true"].registry-illustration'),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("registry-empty-desktop.png"),
  });
  await page.setViewportSize({ width: 390, height: 844 });
  const mobileRegion = await searchRegion.boundingBox();
  const mobileSearch = await search.boundingBox();
  expect(mobileRegion?.x).toBe((await heading.boundingBox())?.x);
  expect(mobileSearch?.x ?? 0).toBeGreaterThan(mobileRegion?.x ?? 0);
  expect(
    (mobileSearch?.width ?? 0) / (mobileRegion?.width ?? 1),
  ).toBeGreaterThan(0.85);
  expect(
    await main.evaluate(
      (element) => element.scrollWidth <= element.clientWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: info.outputPath("registry-empty-mobile.png") });
});

test("GOL source validation precedes publishing and retains invalid drafts", async ({
  page,
}) => {
  const state = await fixture(page);
  await page.goto("/ontology/edit/communication.mail");
  await page.getByRole("button", { name: "Edit GOL", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "GOL source", exact: true });
  await editor.fill("broken");
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect.poll(() => state.saves).toBe(1);
  await page.getByRole("button", { name: "Validate", exact: true }).click();
  await expect(
    page.getByText("Expected declaration", { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Publish", exact: true }),
  ).toBeDisabled();
  await expect(editor).toHaveValue("broken");
  await editor.fill('ontology communication.mail version "1.0.0" {}');
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await page.getByRole("button", { name: "Validate", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Publish", exact: true }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Publish generation", exact: true })
    .click();
  await expect.poll(() => state.publications).toBe(1);
  await expect(page.getByText("generation-2", { exact: true })).toBeVisible();
});

test("read-only exploration never fetches source and previews authorized schemas", async ({
  page,
}, testInfo) => {
  const state = await fixture(page, false);
  await page.goto("/ontology/edit/communication.mail");
  await expect(
    page.getByRole("heading", { name: "Message", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Edit GOL", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "Preview JSON Schema", exact: true })
    .click();
  await expect(
    page.getByRole("region", { name: "JSON Schema", exact: true }),
  ).toContainText('"title"');
  await expect(page.locator("body")).not.toContainText("confidential_secret");
  expect(state.sourceReads).toBe(0);
  expect(
    (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze())
      .violations,
  ).toEqual([]);
  await page.screenshot({
    path: testInfo.outputPath("gol-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: testInfo.outputPath("gol-mobile.png"),
    fullPage: true,
  });
});

test("revocation clears cached metadata and schema previews", async ({
  page,
}) => {
  const state = await fixture(page, false);
  await page.goto("/ontology/edit/communication.mail");
  await page
    .getByRole("button", { name: "Preview JSON Schema", exact: true })
    .click();
  await expect(
    page.getByRole("region", { name: "JSON Schema", exact: true }),
  ).toBeVisible();
  state.revoked = true;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(
    page.getByRole("heading", { name: "Message", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("region", { name: "JSON Schema", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Mail", exact: true }),
  ).toHaveCount(0);
  expect(state.sourceReads).toBe(0);
});

test("a denied refresh removes a previously exposed projection without a manual invalidation event", async ({
  page,
}) => {
  const state = await fixture(page, false);
  await page.goto("/ontology/edit/communication.mail");
  const preview = page.getByRole("button", {
    name: "Preview JSON Schema",
    exact: true,
  });
  await preview.click();
  await expect(
    page.getByRole("region", { name: "JSON Schema", exact: true }),
  ).toBeVisible();
  state.revoked = true;
  await preview.click();
  await expect(
    page.getByRole("heading", { name: "Message", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("region", { name: "JSON Schema", exact: true }),
  ).toHaveCount(0);
  await expect(page.getByRole("alert")).toBeVisible();
});

test("an authorized direct ontology link works beyond the bounded catalog without fetching source", async ({
  page,
}) => {
  const state = await fixture(page, false, false);
  await page.goto("/ontology/edit/communication.mail");
  await expect(
    page.getByRole("heading", { name: "Message", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("generation-1", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "communication.mail", exact: true }),
  ).toBeVisible();
  expect(state.sourceReads).toBe(0);
});

test("retrying a source conflict preserves the draft and its original comparison revision", async ({
  page,
}, info) => {
  const state = await fixture(page);
  await page.setViewportSize({ width: 1280, height: 640 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/ontology/edit/communication.mail");
  await page.getByRole("button", { name: "Edit GOL", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "GOL source", exact: true });
  const unchanged = `// shared context\n${"// retained revision\n".repeat(90)}`;
  const draftSource = `own unfinished draft\n${unchanged}`;
  await editor.fill(draftSource);
  state.revision = "source-concurrent";
  const concurrentSource = `concurrently saved source\n${unchanged}`;
  state.source = concurrentSource;
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Save draft", exact: true }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect.poll(() => state.saveRevisions.length).toBe(2);
  expect(state.saveRevisions).toEqual(["source-1", "source-1"]);
  expect(state.source).toBe(concurrentSource);
  await expect(editor).toHaveValue(draftSource);
  const review = page.getByRole("button", {
    name: "Review latest sources",
    exact: true,
  });
  await review.click();
  const comparison = page.getByRole("dialog", {
    name: "Review latest sources",
    exact: true,
  });
  await expect(comparison).toContainText("concurrently saved source");
  await expect(comparison).toContainText("own unfinished draft");
  expect(
    (
      await new AxeBuilder({ page })
        .include("[open].ui-dialog--tearsheet")
        .analyze()
    ).violations,
  ).toEqual([]);
  const latest = comparison.getByRole("region", {
    name: "Latest saved sources",
  });
  const draft = comparison.getByRole("region", {
    name: "Your current draft",
  });
  const removed = latest.getByRole("listitem").filter({
    has: page.getByText("Removed line 1:", { exact: true }),
  });
  const added = draft.getByRole("listitem").filter({
    has: page.getByText("Added line 1:", { exact: true }),
  });
  await expect(removed.getByText("−", { exact: true })).toBeVisible();
  await expect(added.getByText("+", { exact: true })).toBeVisible();
  await expect(removed.locator("code")).toHaveText("concurrently saved source");
  await expect(added.locator("code")).toHaveText("own unfinished draft");
  const backgrounds = await Promise.all(
    [removed, added].map((line) =>
      line.evaluate((element) => getComputedStyle(element).backgroundColor),
    ),
  );
  expect(new Set(backgrounds).size).toBe(2);
  expect(backgrounds).not.toContain("rgba(0, 0, 0, 0)");
  await expect(comparison.getByText(/(?:Added|Removed) line 2:/)).toHaveCount(
    0,
  );
  const keep = comparison.getByRole("button", {
    name: "Keep my draft",
    exact: true,
  });
  const footerBefore = await keep.boundingBox();
  await expect(latest).toHaveAttribute("tabindex", "0");
  await latest.focus();
  await page.keyboard.press("End");
  await expect
    .poll(() => latest.evaluate((region) => region.scrollTop))
    .toBeGreaterThan(0);
  expect(await keep.boundingBox()).toEqual(footerBefore);
  await page.keyboard.press("Home");
  await expect
    .poll(() => latest.evaluate((region) => region.scrollTop))
    .toBe(0);
  await page.screenshot({
    path: info.outputPath("registry-comparison-desktop.png"),
  });
  await page.setViewportSize({ width: 390, height: 780 });
  await expect(keep).toBeInViewport();
  expect(
    await comparison.evaluate((dialog) => dialog.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: info.outputPath("registry-comparison-mobile.png"),
  });
  await page.keyboard.press("Escape");
  await expect(comparison).toBeHidden();
  await expect(editor).toBeFocused();
  await expect(editor).toHaveValue(draftSource);
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect.poll(() => state.saveRevisions.length).toBe(3);
  await review.click();
  await keep.click();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect.poll(() => state.saves).toBe(1);
  expect(state.saveRevisions).toEqual([
    "source-1",
    "source-1",
    "source-1",
    "source-concurrent",
  ]);
  expect(state.source).toBe(draftSource);
});
