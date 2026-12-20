import { graphQL, stagingHeaders } from "./graphql-fixture.ts";
import { record, text } from "../shared/records.ts";
import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import AxeBuilder from "@axe-core/playwright";

import { readFile } from "node:fs/promises";
import { join } from "node:path";
import JSZip from "jszip";

test("library selection groups actions, hides completed progress and starts an attachment-only draft", async ({
  page,
}, testInfo) => {
  let files = ["Evidence one", "Evidence two"].map((body, index) => ({
    id: String(index + 1).repeat(32),
    ownerId: "owner",
    projectId: null,
    revision: 1,
    updatedAt: 1,
    expiresAt: Date.now() + 86400000,
    data: {
      name: `Evidence ${index + 1}.txt`,
      mime: "text/plain",
      size: body.length,
      status: "ready",
      temporarySession: null,
      indexing: null,
      retrieval: { status: "ready", profileId: null, warnings: [] },
    },
  }));
  let deleted = 0;
  let invalidate: (() => void) | undefined;
  let stopped = 0;
  const project = {
    id: "c".repeat(32),
    ownerId: "owner",
    projectId: null,
    revision: 1,
    updatedAt: 1,
    expiresAt: null,
    data: {
      name: "Research",
      icon: "🧭",
      color: "#2563eb",
      shared: false,
      roles: [],
      contextMode: "project",
    },
  };
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "owner",
        tenant: "tenant",
        displayName: "Owner",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) => {
    socket.onMessage((message) => {
      const frame = record(JSON.parse(String(message)));
      const query = record(frame.payload).query;
      if (frame.type === "connection_init")
        socket.send(JSON.stringify({ type: "connection_ack" }));
      if (
        frame.type === "subscribe" &&
        typeof query === "string" &&
        query.includes("LibraryChanges")
      ) {
        invalidate = () =>
          socket.send(
            JSON.stringify({
              type: "next",
              id: frame.id,
              payload: { data: { pengoloLibraryChanges: true } },
            }),
          );
        invalidate();
      }
      if (frame.type === "complete" && String(frame.id).startsWith("library:"))
        stopped++;
    });
  });
  await page.route("**/fixture-file/*", (route) =>
    route.fulfill({
      body: route.request().url().endsWith("1")
        ? "Evidence one"
        : "Evidence two",
      contentType: "text/plain",
    }),
  );
  const staged = new Map<string, string>();
  const admitted: string[] = [];
  let queuedDocument: Record<string, unknown> | undefined;
  const sending = Promise.withResolvers<undefined>();
  const release = Promise.withResolvers<undefined>();
  await page.route("**/staging/transfer/*", async (route) => {
    expect(route.request().method()).toBe("PUT");
    if (route.request().postData() === "cancel.txt") {
      sending.resolve(undefined);
      await release.promise;
    }
    await route.fulfill({ status: 200, body: "" });
  });
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    let data: Record<string, unknown> = {};
    if (query.includes("query Workspace"))
      data = {
        pengoloIdentity: {
          version: "1",
          administrator: false,
          webSearchAvailable: false,
        },
        pengoloModels: {
          defaultModel: "local",
          models: [
            {
              alias: "local",
              model: "local",
              provider: "configured",
              reasoningEfforts: ["medium"],
            },
          ],
        },
        pengoloProjects: [project],
        pengoloChats: { items: [], after: null },
      };
    else if (query.includes("uploadDestinations")) {
      data = {
        uploadDestinations: [
          {
            destination: "Personal library",
            scope: "library",
            groupId: null,
            pipelineId: null,
            sourceId: null,
            revisionId: null,
            formats: [{ mediaType: "text/plain", extensions: ["txt"] }],
            metadata: [],
            effects: ["index"],
            maxBytes: 65536,
          },
        ],
      };
    } else if (
      query.includes("beginPengoloUpload") ||
      query.includes("finishPengoloUpload")
    ) {
      const input = record(variables.input);
      const begin = query.includes("beginPengoloUpload");
      const id = begin ? String(staged.size + 1).repeat(32) : text(input.id);
      if (begin && input.name === "blocked.txt")
        return route.fulfill({
          json: { errors: [{ extensions: { code: "REQUEST_FAILED" } }] },
        });
      if (begin) {
        expect(input).toMatchObject({
          mime: "text/plain",
          projectId: null,
          temporarySession: null,
        });
        expect(text(input.idempotencyKey)).toHaveLength(36);
        staged.set(id, text(input.name));
      }
      const name = text(staged.get(id));
      const file = {
        id,
        ownerId: "owner",
        projectId: null,
        revision: 1,
        updatedAt: 1,
        expiresAt: null,
        data: {
          name,
          mime: "text/plain",
          size: name.length,
          status: begin ? "uploading" : "ready",
          temporarySession: null,
          indexing: null,
          retrieval: null,
        },
      };
      if (begin)
        data = {
          beginPengoloUpload: {
            file,
            url: "/staging/transfer/" + id,
            headers: stagingHeaders(input),
          },
        };
      else {
        admitted.push(name);
        queuedDocument = {
          ...file,
          data: { ...file.data, indexing: { stage: "queued", percent: 0 } },
        };
        data = { finishPengoloUpload: file };
      }
    } else if (query.includes("query DocumentSearch"))
      data = { documentSearch: { hits: [], warnings: [] } };
    else if (query.includes("pengoloLibrary"))
      data = {
        pengoloLibrary: {
          items: queuedDocument ? [queuedDocument] : files,
          after: null,
        },
      };
    else if (query.includes("pengoloDownload"))
      data = {
        pengoloDownload: {
          url: `/fixture-file/${text(record(variables.input).id).startsWith("1") ? "1" : "2"}`,
        },
      };
    else if (query.includes("deletePengoloFile")) {
      deleted++;
      files = files.filter((file) => file.id !== record(variables.input).id);
      data = { deletePengoloFile: true };
    } else if (query.includes("pengoloChats"))
      data = { pengoloChats: { items: [], after: null } };
    else if (query.includes("pengoloOpenai"))
      data = {
        pengoloOpenai: {
          enabled: false,
          connected: false,
          quotaExhausted: false,
          selected: null,
          usageUrl: null,
          authorizationUrl: null,
          revocationConfirmed: null,
          accounts: [],
        },
      };
    return route.fulfill({ json: { data } });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/pengolo(?:\/library)?(?:\?.*)?$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pengolo/library");
  const library = page.getByRole("region", {
    name: "File library",
    exact: true,
  });
  await expect(
    library.getByText("Document indexed", { exact: true }),
  ).toHaveCount(2);
  await expect(library.getByRole("progressbar")).toHaveCount(0);
  const search = library.getByRole("searchbox", { name: "Search library" });
  await search.fill("Evidence");
  await expect(library.getByText("No matching passages.")).toBeVisible();
  await library.getByRole("button", { name: "Clear library search" }).click();
  await expect(search).toHaveValue("");
  await expect(
    library.getByText("Document indexed", { exact: true }),
  ).toHaveCount(2);
  await expect.poll(() => typeof invalidate).toBe("function");
  const original = files.at(0);
  expect(original).toBeDefined();
  if (!original || !invalidate) throw new Error("Library fixture not ready");
  files.push({
    ...original,
    id: "f".repeat(32),
    data: { ...original.data, name: "Published by another session.pdf" },
  });
  invalidate();
  await expect(
    library.getByText("Published by another session.pdf", { exact: true }),
  ).toBeVisible();
  files = files.filter((file) => file.id !== "f".repeat(32));
  invalidate();
  await expect(
    library.getByText("Published by another session.pdf", { exact: true }),
  ).toHaveCount(0);
  await expect(
    library.getByText("Refresh search index", { exact: true }),
  ).toHaveCount(0);
  await library
    .getByRole("button", { name: "Actions for Evidence 1.txt", exact: true })
    .click();
  await expect(
    page.getByRole("menuitem", { name: "Reindex", exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await library
    .getByRole("checkbox", { name: "Select Evidence 1.txt", exact: true })
    .check();
  await library
    .getByRole("checkbox", { name: "Select Evidence 2.txt", exact: true })
    .check();
  await expect(
    library.getByRole("toolbar", { name: "Selected documents", exact: true }),
  ).toContainText("2 selected");
  const download = page.waitForEvent("download");
  await library
    .getByRole("button", { name: "Download selected", exact: true })
    .click();
  const archiveDownload = await download;
  expect(archiveDownload.suggestedFilename()).toBe("Galadril-documents.zip");
  const archivePath = await archiveDownload.path();
  if (!archivePath) throw new Error("Missing downloaded archive");
  const archive = await JSZip.loadAsync(await readFile(archivePath));
  expect(Object.keys(archive.files)).toEqual([
    "1-Evidence 1.txt",
    "2-Evidence 2.txt",
  ]);
  expect(await archive.file("1-Evidence 1.txt")?.async("string")).toBe(
    "Evidence one",
  );
  expect(await archive.file("2-Evidence 2.txt")?.async("string")).toBe(
    "Evidence two",
  );
  await library
    .getByRole("button", { name: "Start chat", exact: true })
    .click();
  await expect(page).toHaveURL(/\/pengolo$/);
  await expect.poll(() => stopped).toBeGreaterThan(0);
  await expect(
    page.getByRole("button", { name: "Remove Evidence 1.txt", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Remove Evidence 2.txt", exact: true }),
  ).toBeVisible();
  await page.goto("/pengolo/library");
  await library
    .getByRole("checkbox", { name: "Select all documents", exact: true })
    .check();
  await page.screenshot({
    path: testInfo.outputPath("library-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze())
      .violations,
  ).toEqual([]);
  await page.screenshot({
    path: testInfo.outputPath("library-narrow.png"),
    fullPage: true,
  });
  await library
    .getByRole("button", { name: "Delete selected", exact: true })
    .click();
  expect(deleted).toBe(0);
  const confirm = page.getByRole("dialog", {
    name: "Delete selected documents?",
    exact: true,
  });
  await confirm
    .getByRole("button", { name: "Delete documents", exact: true })
    .click();
  await expect(
    library.getByText("No files yet", { exact: true }),
  ).toBeVisible();
  expect(deleted).toBe(2);
  await page.setViewportSize({ width: 1280, height: 850 });
  await library.evaluate((element) => {
    const transfer = new DataTransfer();
    for (const name of ["accept.txt", "cancel.txt", "bad.exe", "blocked.txt"])
      transfer.items.add(new File([name], name, { type: "text/plain" }));
    element.dispatchEvent(
      new DragEvent("drop", {
        dataTransfer: transfer,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  const transfers = page.getByRole("region", { name: "File transfers" });
  await transfers.getByRole("button", { name: /Transfers/ }).click();
  await sending.promise;
  try {
    await transfers
      .getByRole("button", { name: "Cancel transfer of cancel.txt" })
      .click();
    await expect(
      transfers.getByText("Cancelled", { exact: true }),
    ).toBeVisible();
    // Cancel is replaced by a dismiss icon under the pointer. Finish the hover interaction before testing keyboard focus.
    await page.mouse.move(1, 1);
    await expect.poll(() => deleted).toBe(3);
  } finally {
    release.resolve(undefined);
  }
  await expect(
    transfers.getByText("This format is not accepted here."),
  ).toBeVisible();
  await expect(
    transfers.getByText(
      "File unavailable. Check your access and the file requirements.",
    ),
  ).toBeVisible();
  await expect(
    transfers.getByRole("button", { name: "Retry transfer of blocked.txt" }),
  ).toHaveCount(0);
  expect(staged.size).toBe(2);
  await expect.poll(() => admitted).toEqual(["accept.txt"]);
  await expect(transfers.getByText("Admitted · Processing")).toBeVisible();
  const readyId = [...staged].find(([, name]) => name === "accept.txt")?.[0];
  if (!readyId) throw new Error("Missing admission");
  queuedDocument = undefined;
  files = [
    {
      ...original,
      id: readyId,
      data: { ...original.data, name: "accept.txt" },
    },
  ];
  invalidate();
  await expect(transfers.getByText("Indexed", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  const toggle = transfers.getByRole("button", { name: /Transfers/ });
  const dismiss = transfers.getByRole("button", {
    name: "Dismiss transfer of accept.txt",
  });
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await dismiss.focus();
  await expect(dismiss).toBeFocused();
  await expect(page.getByRole("tooltip")).toHaveCount(1);
  const help = transfers.getByRole("tooltip", {
    name: "Dismiss transfer of accept.txt",
  });
  await expect(help).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(help).toBeHidden();
  await expect(dismiss).toBeFocused();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await library
    .getByRole("checkbox", { name: "Select all documents", exact: true })
    .check();
  const toolbar = library.getByRole("toolbar", {
    name: "Selected documents",
    exact: true,
  });
  await expect(toolbar).toBeVisible();
  const bottom = await toolbar.evaluate(
    (el) => el.getBoundingClientRect().bottom,
  );
  const top = await toggle.evaluate((el) => el.getBoundingClientRect().top);
  expect(bottom).toBeLessThanOrEqual(top);
  await page.screenshot({
    path: testInfo.outputPath("library-transfers-mobile.png"),
  });
});

test("projects use colored Heroicons and confirm owner deletion", async ({
  page,
}) => {
  let removed = false;
  const project = {
    id: "c".repeat(32),
    ownerId: "owner",
    projectId: null,
    revision: 1,
    updatedAt: 1,
    expiresAt: null,
    data: {
      name: "Research",
      icon: "🧭",
      color: "#2563eb",
      shared: false,
      roles: [],
      contextMode: "project",
    },
  };
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "owner",
        tenant: "tenant",
        displayName: "Owner",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    let data: Record<string, unknown> = {};
    if (query.includes("query Workspace"))
      data = {
        pengoloIdentity: {
          version: "1",
          administrator: false,
          webSearchAvailable: false,
        },
        pengoloModels: {
          defaultModel: "local",
          models: [
            {
              alias: "local",
              model: "local",
              provider: "configured",
              reasoningEfforts: ["medium"],
            },
          ],
        },
        pengoloProjects: [project],
        pengoloChats: { items: [], after: null },
      };
    else if (query.includes("deletePengoloProject")) {
      expect(variables.input).toEqual({ id: project.id, revision: 1 });
      removed = true;
      data = { deletePengoloProject: true };
    } else if (query.includes("pengoloOpenai"))
      data = {
        pengoloOpenai: {
          enabled: false,
          connected: false,
          quotaExhausted: false,
          accounts: [],
        },
      };
    else if (query.includes("pengoloChats"))
      data = { pengoloChats: { items: [], after: null } };
    return route.fulfill({ json: { data } });
  });
  const shell = await page.request.get("/login");
  await page.route("**/pengolo", (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pengolo");
  const row = page.locator(".p-project").filter({ hasText: "Research" });
  await expect(row.locator('[data-project-icon="compass"] svg')).toBeVisible();
  await row
    .getByRole("button", { name: "Options for project Research", exact: true })
    .click();
  await page
    .getByRole("menuitem", { name: "Rename and permissions", exact: true })
    .click();
  const editor = page.getByRole("dialog", {
    name: "Edit project",
    exact: true,
  });
  const advanced = editor
    .locator("details")
    .filter({ has: page.getByText("Advanced", { exact: true }) });
  await expect(
    editor.getByText("Specialist context", { exact: true }),
  ).toBeHidden();
  await editor
    .getByRole("button", { name: "Customize project appearance", exact: true })
    .click();
  await expect(editor.getByLabel("Project color", { exact: true })).toHaveValue(
    project.data.color,
  );
  await expect(advanced).not.toHaveAttribute("open");
  await editor
    .getByRole("textbox", { name: "Project name", exact: true })
    .click();
  await expect(
    editor.getByRole("button", { name: "Use Scale icon", exact: true }),
  ).toBeHidden();
  await editor
    .getByRole("button", { name: "Customize project appearance", exact: true })
    .click();
  await expect(
    editor.getByRole("textbox", { name: "Custom project emoji", exact: true }),
  ).toHaveCount(0);
  await expect(
    editor.getByRole("button", { name: "Use Scale icon", exact: true }),
  ).toBeVisible();
  await editor.getByRole("button", { name: "Cancel", exact: true }).click();
  await row
    .getByRole("button", { name: "Options for project Research", exact: true })
    .click();
  const action = page.getByRole("menuitem", {
    name: "Delete project",
    exact: true,
  });
  await expect(action.locator("svg")).toHaveCount(1);
  await action.click();
  expect(removed).toBe(false);
  const confirmation = page.getByRole("dialog", {
    name: "Delete project?",
    exact: true,
  });
  await confirmation
    .getByRole("button", { name: "Delete project", exact: true })
    .click();
  await expect(row).toHaveCount(0);
  expect(removed).toBe(true);
});

for (const outcome of [
  "allowed",
  "denied",
  "cancelled",
  "revoked",
  "appearance",
  "collision",
  "retired",
]) {
  test(`signing confirmation respects the latest document access (${outcome})`, async ({
    page,
  }) => {
    const { PDF } = await import("@libpdf/core");
    const pdf = PDF.create();
    pdf.addPage();
    const original = Buffer.from(await pdf.save());
    const id = "d".repeat(32);
    const password = "a separate signing test password";
    const visibleMark = outcome === "appearance";
    const competingVault =
      outcome === "collision"
        ? await import("../app/utils/signing-vault.ts").then(
            ({ createSigningVault }) =>
              createSigningVault(
                { tenant: "tenant", subject: "owner" },
                password,
              ),
          )
        : undefined;
    const accessStarted = Promise.withResolvers<undefined>();
    const releaseAccess = Promise.withResolvers<undefined>();
    const events: string[] = [];
    let accessChecks = 0;
    let refuse = outcome === "denied";
    let envelope: string | null = null;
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
      socket.onMessage((message) => {
        if (record(JSON.parse(String(message))).type === "connection_init")
          socket.send(JSON.stringify({ type: "connection_ack" }));
      }),
    );
    await page.route(/\/signing-consent\.pdf(?:\?.*)?$/, (route) =>
      route.fulfill({
        contentType: "application/pdf",
        body: route.request().method() === "HEAD" ? undefined : original,
      }),
    );
    await page.route("**/graphql", async (route) => {
      const { query, variables } = graphQL(route.request().postDataJSON());
      let data: Record<string, unknown> = {};
      if (query.includes("pengoloDownload(")) {
        expect(record(variables.input).id).toBe(id);
        accessChecks++;
        if (accessChecks > 1) {
          events.push("check access");
          accessStarted.resolve(undefined);
          if (outcome === "cancelled") await releaseAccess.promise;
          if (refuse || (outcome === "revoked" && accessChecks > 2))
            return route.fulfill({
              json: {
                errors: [{ message: "Document access denied in fixture" }],
              },
            });
        }
        data = {
          pengoloDownload: {
            url: "/signing-consent.pdf",
            name: "Review.pdf",
            mime: "application/pdf",
          },
        };
      } else if (query.includes("createPengoloSigningVault(")) {
        events.push("create vault");
        envelope = text(variables.envelope);
        expect(envelope).not.toContain(password);
        if (competingVault) envelope = JSON.stringify(competingVault);
        data = { createPengoloSigningVault: !competingVault };
      } else if (query.includes("pengoloSigningVault")) {
        data = { pengoloSigningVault: envelope };
      } else if (query.includes("pengoloHandwrittenSignatureTrace")) {
        expect(visibleMark).toBe(true);
        data = {
          pengoloHandwrittenSignatureTrace: JSON.stringify([
            [
              [100, 500],
              [500, 100],
              [900, 650],
            ],
          ]),
        };
      } else if (query.includes("pengoloDocumentProfile")) {
        data = {
          pengoloDocumentProfile: {
            firstName: "Camille",
            lastName: "Martin",
            email: "fixture@example.org",
          },
        };
      } else if (query.includes("pengoloHandwrittenSignatures")) {
        data = {
          pengoloHandwrittenSignatures: visibleMark
            ? [
                {
                  id: "a".repeat(32),
                  label: "Fixture mark",
                  includeCaption: true,
                },
              ]
            : [],
        };
      } else if (query.includes("query Workspace")) {
        data = {
          pengoloIdentity: {
            version: "1",
            administrator: false,
            webSearchAvailable: false,
          },
          pengoloModels: { defaultModel: "local", models: [] },
          pengoloProjects: [],
          pengoloChats: { items: [], after: null },
        };
      }
      await route.fulfill({ json: { data } });
    });
    await page.addInitScript(() =>
      localStorage.setItem(
        "galadril_onboarding_state",
        JSON.stringify({ isTutorialCompleted: true }),
      ),
    );
    const shell = await page.request.get("/login");
    await page.route(`**/mcp/sign/${id}`, (route) =>
      route.request().isNavigationRequest()
        ? route.fulfill({ response: shell })
        : route.continue(),
    );
    await page.goto(`/mcp/sign/${id}`);
    const dialog = page.getByRole("dialog", { name: "Sign PDF", exact: true });
    if (visibleMark) {
      const canvas = dialog.getByRole("button", {
        name: "Place signature on page 1",
      });
      await expect(canvas).toBeEnabled();
      await canvas.press("Enter");
      await expect(
        dialog.getByRole("button", { name: "Move signature box" }),
      ).toBeVisible();
    }
    await dialog
      .getByRole("button", { name: "Continue to authentication" })
      .click();
    await expect(
      dialog.getByText("Signing confirms this version of the PDF."),
    ).toBeVisible();
    const unlock = dialog.getByLabel("Signing password", { exact: true });
    const confirm = dialog.getByLabel("Confirm signing password");
    const sign = dialog.getByRole("button", { name: "Sign PDF", exact: true });
    const download = dialog.getByRole("button", {
      name: "Download signed PDF",
    });
    await expect(sign).toBeDisabled();
    await unlock.fill(password);
    await confirm.fill(password);
    await sign.click();

    if (outcome === "cancelled") {
      try {
        await accessStarted.promise;
        await page.goto("/login");
        await expect(dialog).toBeHidden();
        expect(events).toEqual(["check access"]);
        expect(envelope).toBeNull();
      } finally {
        releaseAccess.resolve(undefined);
      }
      return;
    }

    if (outcome === "revoked") {
      await expect(
        dialog.getByText("The PDF could not be signed."),
      ).toBeVisible();
      await expect(unlock).toHaveValue("");
      await expect(download).toBeHidden();
      expect(events).toEqual(["check access", "create vault", "check access"]);
      return;
    }

    if (outcome === "collision") {
      await expect(
        dialog.getByText(/The signing key could not be set up/),
      ).toBeVisible();
      await expect(confirm).toBeHidden();
      await expect(unlock).toHaveValue("");
      await unlock.fill(password);
      await sign.click();
    }
    if (outcome === "denied") {
      await expect(
        dialog.getByText("The PDF could not be signed."),
      ).toBeVisible();
      await expect(unlock).toHaveValue("");
      await expect(confirm).toHaveValue("");
      await expect(download).toBeHidden();
      expect(events).toEqual(["check access"]);
      expect(envelope).toBeNull();

      refuse = false;
      await unlock.fill(password);
      await confirm.fill(password);
      await sign.click();
    }
    await expect(download).toBeVisible();
    const waiting = page.waitForEvent("download");
    await download.click();
    const output = await waiting;
    const signedPath = await output.path();
    if (!signedPath) throw new Error("Missing signed test download");
    const signed = await readFile(signedPath);
    expect(signed.subarray(0, original.length)).toEqual(original);
    const signedPdf = await PDF.load(signed);
    const field = signedPdf.getForm()?.getSignatureFields()[0];
    expect(field?.isSigned()).toBe(true);
    if (visibleMark) {
      const widget = field?.getWidgets()[0];
      const ink = widget?.getNormalAppearance();
      expect(widget?.width).toBeGreaterThan(0);
      if (!ink) throw new Error("Missing signature appearance");
      expect(new TextDecoder().decode(ink.getDecodedData())).toContain(
        Buffer.from("Camille Martin", "latin1").toString("hex"),
      );
    }
    if (outcome === "retired") {
      const revoked = await page.evaluate((downloadUrl) => {
        let revoked = false;
        const revokeObjectURL = URL.revokeObjectURL;
        URL.revokeObjectURL = (url) => {
          if (url === downloadUrl) revoked = true;
          revokeObjectURL(url);
        };
        try {
          window.dispatchEvent(new Event("pengolo-access-invalidated"));
          return revoked;
        } finally {
          URL.revokeObjectURL = revokeObjectURL;
        }
      }, output.url());
      expect(revoked).toBe(true);
    }
    if (outcome === "denied") {
      expect(events).toEqual([
        "check access",
        "check access",
        "create vault",
        "check access",
      ]);
    } else {
      expect(events.filter((event) => event === "create vault")).toHaveLength(
        1,
      );
      expect(events.at(-1)).toBe("check access");
    }
  });
}

test("sign Tectonic PDFs with the same encrypted account key", async ({
  page,
}, testInfo) => {
  test.skip(
    process.env.GALADRIL_SIGNING_E2E !== "1",
    "Requires cached Tectonic bundle and pdfsig",
  );
  const { assertSignedPdf, compileSigningPdf, signingTrace } =
    await import("./signing-fixture.ts");
  const { mkdir } = await import("node:fs/promises");
  const dir = testInfo.outputPath("signing");
  await mkdir(dir, { recursive: true });
  const variants = [true, false, false].map((visible, index) => ({
    custom: index === 2,
    bytes: compileSigningPdf(dir, visible),
    visible,
    id: String(index + 1).repeat(32),
    name: visible
      ? "With field.pdf"
      : index === 2
        ? "Custom field.pdf"
        : "Without field.pdf",
  }));
  const authenticator = await page.context().newCDPSession(page);
  await authenticator.send("WebAuthn.enable");
  await authenticator.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      ctap2Version: "ctap2_1",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      hasPrf: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });
  const password = "a separate strong signing password";
  let envelope: string | null = null;
  let enrollments = 0;
  let marksRead = 0;
  let firstCertificate: string | undefined;
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "owner",
        tenant: "tenant",
        displayName: "Owner",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage((message) => {
      if (record(JSON.parse(String(message))).type === "connection_init")
        socket.send(JSON.stringify({ type: "connection_ack" }));
    }),
  );
  await page.route("**/signing-fixture/*", (route) => {
    const file = variants.find(({ id }) =>
      new URL(route.request().url()).pathname.endsWith(id),
    );
    if (!file) return route.abort();
    return route.fulfill({
      contentType: "application/pdf",
      body: route.request().method() === "HEAD" ? undefined : file.bytes,
    });
  });
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    let data: Record<string, unknown> = {};
    if (query.includes("query Workspace")) {
      data = {
        pengoloIdentity: {
          version: "1",
          administrator: false,
          webSearchAvailable: false,
        },
        pengoloModels: { defaultModel: "local", models: [] },
        pengoloProjects: [],
        pengoloChats: { items: [], after: null },
      };
    } else if (query.includes("pengoloLibrary(")) {
      data = {
        pengoloLibrary: {
          after: null,
          items: variants.map((file) => ({
            id: file.id,
            ownerId: "owner",
            projectId: null,
            revision: 1,
            updatedAt: 1,
            expiresAt: null,
            data: {
              name: file.name,
              mime: "application/pdf",
              size: file.bytes.length,
              status: "ready",
              temporarySession: null,
              retrieval: { status: "ready", warnings: [] },
            },
          })),
        },
      };
    } else if (query.includes("pengoloDownload(")) {
      data = {
        pengoloDownload: {
          url: `/signing-fixture/${record(variables.input).id}`,
        },
      };
    } else if (query.includes("createPengoloSigningVault(")) {
      expect(envelope).toBeNull();
      expect(typeof variables.envelope).toBe("string");
      expect(variables.envelope).not.toContain(password);
      envelope = text(variables.envelope);
      enrollments++;
      data = { createPengoloSigningVault: true };
    } else if (query.includes("pengoloDocumentProfile")) {
      data = {
        pengoloDocumentProfile: {
          firstName: "Camille",
          lastName: "Martin",
          email: "fixture@example.org",
        },
      };
    } else if (query.includes("pengoloSigningVault")) {
      data = { pengoloSigningVault: envelope };
    } else if (query.includes("pengoloHandwrittenSignatureTrace")) {
      marksRead++;
      data = { pengoloHandwrittenSignatureTrace: JSON.stringify(signingTrace) };
    } else if (query.includes("pengoloHandwrittenSignatures")) {
      data = {
        pengoloHandwrittenSignatures: [
          {
            id: "a".repeat(32),
            label: "My mark",
            createdAt: 1,
            includeCaption: true,
          },
        ],
      };
    }
    return route.fulfill({ json: { data } });
  });
  const shell = await page.request.get("/login");
  await page.route(
    /(?:\/pengolo(?:\/library)?|\/mcp\/sign\/[a-f0-9]{32})(?:\?.*)?$/,
    (route) =>
      route.request().isNavigationRequest()
        ? route.fulfill({ response: shell })
        : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  const libraryUrl = new URL("/pengolo/library", shell.url());
  if (libraryUrl.hostname === "127.0.0.1") libraryUrl.hostname = "localhost";
  await page.goto(libraryUrl.href);
  for (const variant of variants) {
    if (variant.custom) {
      await page.addInitScript(() => {
        PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable =
          async () => false;
      });
      await page.goto(new URL(`/mcp/sign/${variant.id}`, libraryUrl).href);
    } else {
      await page
        .getByRole("button", { name: `Actions for ${variant.name}` })
        .click();
      await page
        .getByRole("menuitem", { name: "Sign PDF", exact: true })
        .click();
    }
    const dialog = page.getByRole("dialog", { name: "Sign PDF", exact: true });
    if (variant.custom) {
      const canvas = dialog.getByRole("button", {
        name: "Place signature on page 1",
      });
      await expect(canvas).toBeEnabled();
      await canvas.focus();
      await canvas.press("Enter");
      const move = dialog.getByRole("button", { name: "Move signature box" });
      const resize = dialog.getByRole("button", {
        name: "Resize signature box",
      });
      await expect(move).toBeVisible();
      const before = await move.boundingBox();
      if (!before) throw new Error("Missing placement rectangle");
      const center = {
        x: before.x + before.width / 2,
        y: before.y + before.height / 2,
      };
      await page.mouse.move(center.x, center.y);
      await page.mouse.down();
      await page.mouse.move(center.x + 20, center.y - 12, { steps: 3 });
      await page.mouse.up();
      await resize.press("ArrowDown");
      const after = await move.boundingBox();
      expect(after?.x).toBeGreaterThan(before.x);
      expect(after?.height).toBeGreaterThan(before.height);
      await page.screenshot({
        path: testInfo.outputPath("signature-placement.png"),
      });
      const secondPage = dialog.getByRole("button", {
        name: "Place signature on page 2",
      });
      await secondPage.scrollIntoViewIfNeeded();
      await expect(secondPage).toBeEnabled();
    }
    await dialog
      .getByRole("button", { name: "Continue to authentication" })
      .click();
    const sign = dialog.getByRole("button", {
      name:
        variant.visible || variant.custom ? "Sign PDF" : "Sign with passkey",
      exact: true,
    });
    if (variant.visible || variant.custom) await expect(sign).toBeDisabled();
    await page.screenshot({
      path: testInfo.outputPath(
        variant.visible
          ? "signature-authentication.png"
          : variant.custom
            ? "signature-password.png"
            : "signature-passkey.png",
      ),
    });
    if (variant.visible) {
      await dialog
        .getByLabel("Signing password", { exact: true })
        .fill(password);
      await dialog.getByLabel("Confirm signing password").fill(password);
      await dialog
        .getByRole("checkbox", {
          name: "Also enable unlock with a compatible passkey",
        })
        .check();
    } else if (variant.custom) {
      const input = dialog.getByLabel("Signing password", { exact: true });
      await input.fill("incorrect signing password");
      await sign.click();
      await expect(
        dialog.getByText("The signing key could not be unlocked."),
      ).toBeVisible();
      await input.fill(password);
    } else {
      await expect(
        dialog.getByLabel("Signing password", { exact: true }),
      ).toHaveCount(0);
    }
    await sign.click();
    const downloadButton = dialog.getByRole("button", {
      name: "Download signed PDF",
    });
    await expect(downloadButton).toBeVisible({ timeout: 20000 });
    const download = page.waitForEvent("download", { timeout: 20000 });
    await downloadButton.click();
    const output = await download;
    const path = join(dir, output.suggestedFilename());
    await output.saveAs(path);
    const certificate = await assertSignedPdf(
      path,
      variant.bytes,
      variant.visible || variant.custom,
      variant.custom ? { page: 0 } : undefined,
      variant.visible || variant.custom ? "Camille Martin" : undefined,
    );
    if (firstCertificate) expect(certificate).toBe(firstCertificate);
    else firstCertificate = certificate;
    await dialog.getByRole("button", { name: "Close dialog" }).click();
  }
  expect(enrollments).toBe(1);
  expect(marksRead).toBe(2);
});
