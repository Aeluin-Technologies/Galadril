import { createHash } from "node:crypto";
import { operation, record, stringField } from "./wire.ts";
import { test, expect } from "@playwright/test";

test("Pengolo file drops announce their destination and preserve upload scope", async ({
  page,
}, testInfo) => {
  const projectId = "c".repeat(32);
  const inputs: Array<Record<string, unknown>> = [];
  let sent = 0;
  let refusal = "";
  const transferred = new Set<string>();
  const completed = new Set<string>();
  const payload = "Drag and drop fixture";
  const checksum = createHash("sha256").update(payload).digest("base64");
  const files = new Map<string, ReturnType<typeof file>>();
  function file(id: string, input: Record<string, unknown>) {
    return {
      id,
      ownerId: "owner",
      projectId: input.projectId ?? null,
      revision: 1,
      updatedAt: 1,
      expiresAt: Date.now() + 86400000,
      data: {
        name: String(input.name),
        mime: String(input.mime),
        size: Number(input.size),
        status: "ready",
        temporarySession: input.temporarySession ?? null,
        indexing: null,
        retrieval: { status: "ready", profileId: null, warnings: [] },
      },
    };
  }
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
  await page.route("**/staging/fixture-drop/*", async (route) => {
    const request = route.request();
    expect(request.method()).toBe("PUT");
    expect(request.postData()).toBe(payload);
    const headers = await request.allHeaders();
    expect(headers["if-none-match"]).toBe("*");
    expect(headers["x-amz-checksum-sha256"]).toBe(checksum);
    expect(headers["content-type"]).toBe("text/plain");
    expect("cookie" in headers || "authorization" in headers).toBe(false);
    const id = stringField(new URL(request.url()).pathname.split("/").at(-1));
    expect(files.has(id)).toBe(true);
    expect(transferred.has(id)).toBe(false);
    transferred.add(id);
    return route.fulfill({ status: 200, body: "" });
  });
  await page.route("**/graphql", (route) => {
    const { query, variables } = operation(route.request().postDataJSON());
    let data: Record<string, unknown> = {};
    if (query.includes("query Workspace"))
      data = {
        pengoloIdentity: {
          version: "drops",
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
        pengoloProjects: [
          {
            id: projectId,
            ownerId: "owner",
            projectId: null,
            revision: 1,
            updatedAt: 1,
            expiresAt: null,
            data: {
              name: "Research",
              icon: "folder",
              color: "#2563eb",
              shared: false,
              roles: [],
              contextMode: "project",
            },
          },
        ],
        pengoloChats: { items: [], after: null },
      };
    else if (query.includes("uploadDestinations"))
      data = {
        uploadDestinations: ["library", "project", "temporary"].map(
          (scope) => ({
            destination: scope,
            scope,
            groupId: null,
            pipelineId: null,
            revisionId: null,
            sourceId: null,
            capabilityId: null,
            capabilityVersion: null,
            formats: [{ mediaType: "text/plain", extensions: ["txt"] }],
            maxBytes: 65536,
            metadata: [],
            effects: ["store", "read", "extract", "index"],
          }),
        ),
      };
    else if (query.includes("beginPengoloUpload")) {
      if (refusal)
        return route.fulfill({
          json: {
            errors: [
              {
                message: "Private backend details",
                extensions: { code: refusal },
              },
            ],
          },
        });
      const input =
        variables.input === undefined ? {} : record(variables.input);
      expect(input.checksum).toBe(checksum);
      expect(input.size).toBe(Buffer.byteLength(payload));
      expect(input.mime).toBe("text/plain");
      expect(stringField(input.idempotencyKey)).toMatch(/^[a-f0-9-]{36}$/);
      inputs.push(input);
      const id = inputs.length.toString(16).padStart(32, "0");
      const uploaded = file(id, input);
      files.set(id, uploaded);
      data = {
        beginPengoloUpload: {
          file: {
            ...uploaded,
            data: { ...uploaded.data, status: "uploading", retrieval: null },
          },
          url: `/staging/fixture-drop/${id}`,
          headers: [
            { name: "if-none-match", value: "*" },
            { name: "content-type", value: "text/plain" },
            { name: "x-amz-checksum-sha256", value: checksum },
          ],
        },
      };
    } else if (query.includes("finishPengoloUpload")) {
      const input = record(variables.input);
      const id = stringField(input.id);
      expect(transferred.has(id)).toBe(true);
      const admitted = files.get(id);
      expect(input.temporarySession).toBe(admitted?.data.temporarySession);
      completed.add(id);
      data = { finishPengoloUpload: admitted };
    } else if (query.includes("pengoloLibrary"))
      data = {
        pengoloLibrary: {
          items: Array.from(files.values()).filter(
            (record) =>
              completed.has(record.id) &&
              record.projectId === (variables.project ?? null) &&
              !record.data.temporarySession,
          ),
          after: null,
        },
      };
    else if (query.includes("sendPengolo")) {
      sent++;
      data = {};
    } else if (query.includes("pengoloChats"))
      data = { pengoloChats: { items: [], after: null } };
    else if (query.includes("pengoloAgents")) data = { pengoloAgents: [] };
    else if (query.includes("pengoloOpenai"))
      data = { pengoloOpenai: { enabled: false, accounts: [] } };
    else if (query.includes("closePengoloTemporary"))
      data = { closePengoloTemporary: true };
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
  const transfer = (names: string[]) =>
    page.evaluateHandle((names) => {
      const data = new DataTransfer();
      names.forEach((name) =>
        data.items.add(
          new File(["Drag and drop fixture"], name, { type: "text/plain" }),
        ),
      );
      return data;
    }, names);
  await page.goto("/pengolo");
  await expect(
    page.getByRole("button", { name: "Model", exact: true }),
  ).toBeEnabled();
  const zone = page.locator(".p-workspace"),
    overlay = page.getByRole("status", {
      name: "Drop files to attach them to this message",
      exact: true,
    });
  const dropped = await transfer(["Dropped evidence.txt"]);
  await zone.dispatchEvent("dragenter", { dataTransfer: dropped });
  await expect(overlay).toBeVisible();
  await page
    .locator(".p-conversation")
    .dispatchEvent("dragenter", { dataTransfer: dropped });
  await page
    .locator(".p-conversation")
    .dispatchEvent("dragleave", { dataTransfer: dropped });
  await expect(overlay).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("pengolo-drop-feedback.png"),
    fullPage: true,
  });
  await zone.dispatchEvent("drop", { dataTransfer: dropped });
  await expect(overlay).toHaveCount(0);
  await expect(page.locator(".p-file-chips")).toContainText(
    "Dropped evidence.txt",
  );
  expect(inputs[0]?.projectId).toBeNull();
  expect(inputs[0]?.temporarySession).toBeNull();
  expect(sent).toBe(0);
  const text = await page.evaluateHandle(() => {
    const data = new DataTransfer();
    data.setData("text/plain", "Ordinary text");
    return data;
  });
  await zone.dispatchEvent("dragenter", { dataTransfer: text });
  await expect(overlay).toHaveCount(0);
  await page.getByRole("button", { name: "Saved chat", exact: true }).click();
  await page.getByRole("menuitem", { name: /^Temporary chat/ }).click();
  const temporary = await transfer(["Temporary evidence.txt"]);
  await zone.dispatchEvent("dragenter", { dataTransfer: temporary });
  await zone.dispatchEvent("drop", { dataTransfer: temporary });
  await expect(page.locator(".p-file-chips")).toContainText(
    "Temporary evidence.txt",
  );
  expect(inputs[1]?.temporarySession).toMatch(/^[a-f0-9]{32}$/);
  expect(inputs[1]?.projectId).toBeNull();
  await page.goto(`/pengolo/library?project=${projectId}`);
  const library = page.getByRole("region", {
    name: "File library",
    exact: true,
  });
  await expect(library).toBeVisible();
  await expect(
    library.getByRole("button", { name: "Upload files", exact: true }),
  ).toBeEnabled();
  const libraryDrop = await transfer(["Project evidence.txt"]);
  await zone.dispatchEvent("dragenter", { dataTransfer: libraryDrop });
  await expect(
    page.getByRole("status", {
      name: "Drop files to upload to Research",
      exact: true,
    }),
  ).toBeVisible();
  await zone.dispatchEvent("drop", { dataTransfer: libraryDrop });
  await expect(
    library.getByText("Project evidence.txt", { exact: true }),
  ).toBeVisible();
  expect(inputs[2]?.projectId).toBe(projectId);
  expect(inputs[2]?.temporarySession).toBeNull();
  expect(completed.size).toBe(3);
  expect(transferred).toEqual(completed);
  refusal = "REQUEST_FAILED";
  const rejected = await transfer(["Rejected evidence.txt"]);
  await zone.dispatchEvent("drop", { dataTransfer: rejected });
  const transfers = page.getByRole("region", { name: "File transfers" });
  await transfers.getByRole("button", { name: /1 failed/ }).click();
  await expect(transfers.getByRole("alert")).toContainText(
    "File unavailable. Check your access and the file requirements.",
  );
  await expect(
    page.getByText("Private backend details", { exact: true }),
  ).toHaveCount(0);
  await expect(
    library.getByText("Rejected evidence.txt", { exact: true }),
  ).toHaveCount(0);
  refusal = "FORBIDDEN";
  await zone.dispatchEvent("drop", { dataTransfer: rejected });
  await expect(transfers).toHaveCount(0);
  expect(completed.size).toBe(3);
  expect(transferred).toEqual(completed);
  expect(sent).toBe(0);
});
