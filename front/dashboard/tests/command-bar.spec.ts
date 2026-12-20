import { readCssColors, readThemeColor } from "../../ui/src/testing.ts";
import { expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { test } from "../../testing/browser-test.ts";
import { record, text } from "../shared/records.ts";
import { graphQL, stagingHeaders } from "./graphql-fixture.ts";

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
  "library",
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
      if (!query.includes("query UploadDestinations"))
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
                  uploadDestinations: [
                    {
                      destination:
                        outcome === "library" ? "library" : "Evidence",
                      scope: outcome === "library" ? "library" : "pipeline",
                      groupId: "default",
                      pipelineId: "profile",
                      revisionId: "published",
                      sourceId: "input",
                      formats: [
                        { mediaType: "text/plain", extensions: ["txt"] },
                      ],
                      maxBytes: 65536,
                      metadata: [],
                      effects: ["admission"],
                    },
                  ],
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
      body?.includes("query UploadDestinations") === true;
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
    if (outcome === "allowed" || outcome === "library") {
      await expect(staging).toBeVisible();
      await expect(palette).toBeHidden();
    } else if (outcome === "denied") {
      await expect(
        palette.getByText("Permission denied: insufficient privileges."),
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

test("upload binds the published source, retries only the interrupted file and clears on revocation", async ({
  page,
}, info) => {
  const reservations: string[] = [];
  const puts: string[] = [];
  const admitted: string[] = [];
  const keys = new Map<string, string>();
  await page.route("**/staging/private/*", (route) => {
    const request = route.request();
    expect(request.method()).toBe("PUT");
    expect(request.headers()["if-none-match"]).toBe("*");
    const name = request.url().split("/").at(-1);
    expect(request.postData()).toBe(name);
    puts.push(name ?? "");
    if (
      name === "retry.txt" &&
      reservations.filter((item) => item === name).length === 1
    )
      return route.fulfill({ status: 503, body: "" });
    return route.fulfill({ status: 200, body: "" });
  });
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    const reply = (data: Record<string, unknown>) =>
      route.fulfill({ json: { data } });
    if (query.includes("uploadDestinations"))
      return reply({
        uploadDestinations: [
          {
            destination: "Evidence",
            scope: "pipeline",
            groupId: "inbox",
            pipelineId: "intake",
            revisionId: "published",
            sourceId: "notes",
            formats: [{ mediaType: "text/plain", extensions: ["txt"] }],
            maxBytes: 64,
            metadata: ["custom.case"],
            effects: ["extract"],
          },
        ],
      });
    if (query.includes("requestStagingUpload")) {
      const declaration = record(variables.declaration);
      expect(variables.group).toBe("inbox");
      expect(declaration).toMatchObject({
        pipelineId: "intake",
        revisionId: "published",
        sourceId: "notes",
        mime: "text/plain",
        metadata: [{ name: "custom.case", value: "A12" }],
      });
      const name = text(declaration.name);
      const key = text(declaration.idempotencyKey);
      expect(key).toHaveLength(36);
      expect(text(declaration.checksum)).toHaveLength(44);
      expect(declaration.size).toBe(name.length);
      expect(keys.get(name) ?? key).toBe(key);
      keys.set(name, key);
      expect(query).toContain("stageStatus");
      const replay = reservations.includes(name);
      reservations.push(name);
      if (replay)
        return reply({
          requestStagingUpload: {
            stageStatus: "verifying",
            uploadUrl: "",
            headers: [],
            stagingKey: "private/" + name,
          },
        });
      return reply({
        requestStagingUpload: {
          stageStatus: "reserved",
          uploadUrl: "/staging/private/" + name,
          headers: stagingHeaders(declaration),
          stagingKey: "private/" + name,
        },
      });
    }
    if (query.includes("completeUpload")) {
      const name = text(variables.name);
      expect(variables).toMatchObject({
        group: "inbox",
        key: "private/" + name,
      });
      admitted.push(name);
      return reply({ completeUpload: "private/raw/" + name });
    }
    return reply({ golOntologies: [], golOntologyCanManage: false });
  });
  await startDashboard(page);
  const palette = await openPalette(page);
  await palette
    .getByText("Upload a document or image", { exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "Upload a resource" });
  const choose = dialog.getByRole("button", { name: "Choose files" });
  await choose.focus();
  const [picker] = await Promise.all([
    page.waitForEvent("filechooser"),
    choose.press("Enter"),
  ]);
  await picker.setFiles(
    ["first.txt", "retry.txt", "bad.exe"].map((name) => ({
      name,
      mimeType: "text/plain",
      buffer: Buffer.from(name),
    })),
  );
  const submit = dialog.getByRole("button", {
    name: "Upload files",
    exact: true,
  });
  await expect(submit).toBeDisabled();
  await expect(dialog.getByRole("alert")).toContainText("format");
  await dialog.getByRole("button", { name: "Remove bad.exe" }).click();
  await expect(submit).toBeDisabled();
  await dialog.getByRole("textbox", { name: /case/ }).fill("A12");
  await expect(submit).toBeEnabled();
  expect(reservations).toHaveLength(0);
  expect(
    (
      await new AxeBuilder({ page })
        .include("dialog[open]")
        .withTags(["wcag2a", "wcag2aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.screenshot({ path: info.outputPath("upload-confirm.png") });
  await submit.click();
  await expect(dialog).toBeHidden();
  const transfers = page.getByRole("region", { name: "File transfers" });
  await expect
    .poll(() => reservations.slice().sort())
    .toEqual(["first.txt", "retry.txt"]);
  await expect(transfers).toBeVisible();
  await expect(transfers).toContainText("1 failed");
  await transfers.getByRole("button", { name: /1 failed/ }).click();
  await expect(transfers.getByText("Verified and admitted")).toHaveCount(1);
  expect(admitted).toEqual(["first.txt"]);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: info.outputPath("upload-interrupted-mobile.png"),
  });
  await transfers
    .getByRole("button", { name: "Retry transfer of retry.txt" })
    .click();
  await expect(transfers.getByText("Verified and admitted")).toHaveCount(2);
  expect(admitted).toEqual(["first.txt", "retry.txt"]);
  expect(reservations).toHaveLength(3);
  expect(puts.sort()).toEqual(["first.txt", "retry.txt"]);
  await expect(transfers).not.toContainText("private/");
  expect(
    (
      await new AxeBuilder({ page })
        .include('section[aria-label="File transfers"]')
        .withTags(["wcag2a", "wcag2aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(transfers).toHaveCount(0);
});
