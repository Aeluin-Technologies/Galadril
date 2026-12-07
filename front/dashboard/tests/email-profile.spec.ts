import { graphQL } from "./graphql-fixture.ts";
import { parseObject, text } from "../shared/records.ts";
import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";

test.use({ channel: "chromium" });

test("legacy draft links route to Mail settings without requesting approval", async ({
  page,
}) => {
  const accountId = "a".repeat(32);
  const draftId = "d".repeat(32);
  const oldLink = `/mcp/email/${accountId}/${draftId}/1`;
  const operations: string[] = [];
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
    if (!query.includes("emailOperation"))
      return route.fulfill({ json: { data: {} } });
    operations.push(text(parseObject(variables.request).operation));
    return route.fulfill({ json: { data: { emailOperation: "[]" } } });
  });
  const shell = await page.request.get("/login");
  await page.route(`**${oldLink}`, (route) =>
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
  await page.goto(oldLink);
  await expect(
    page.getByRole("heading", { name: "Email accounts", exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/settings\/user#email$/);
  expect(
    operations.every(
      (operation) => operation === "accounts" || operation === "providers",
    ),
  ).toBe(true);
});

function previewPdf(): Buffer {
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    "<< /Length 50 >>\nstream\nBT /F1 12 Tf 20 100 Td (Authorized preview) Tj ET\nendstream",
  ];
  let pdf = "%PDF-1.4\n";
  const offsets = [0];
  objects.forEach((object, index) => {
    offsets.push(Buffer.byteLength(pdf));
    pdf += `${index + 1} 0 obj\n${object}\nendobj\n`;
  });
  const xref = Buffer.byteLength(pdf);
  pdf += `xref\n0 6\n0000000000 65535 f \n${offsets
    .slice(1)
    .map((offset) => String(offset).padStart(10, "0") + " 00000 n ")
    .join(
      "\n",
    )}\ntrailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(pdf);
}

test("Pengolo keeps historical proposals and documents available in read-only mode", async ({
  page,
}) => {
  const proposal = {
    type: "email_draft",
    id: "b".repeat(32),
    to: ["recipient@example.org"],
    cc: [],
    bcc: ["hidden@example.org"],
    subject: "Hello",
    body: "A reviewed draft",
    reply_source: { account: "a".repeat(32), message: "e".repeat(32) },
  };
  const chatId = "c".repeat(32);
  const message = {
    id: "m",
    role: "assistant",
    text: "Prepared an email for review.",
    status: "completed",
    emailDrafts: [JSON.stringify(proposal)],
    fileIds: ["d".repeat(32)],
    generationId: "f".repeat(32),
    activityKinds: [],
    evidence: [{ resourceType: "pengolo_file", resourceId: "d".repeat(32) }],
  };
  const chat = {
    id: chatId,
    ownerId: "owner",
    projectId: null,
    expiresAt: null,
    revision: 1,
    updatedAt: 1,
    data: {
      title: "Email",
      pinned: false,
      activeGeneration: null,
      messages: { items: [message], after: null },
    },
  };
  const operations: string[] = [];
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
  await page.route("**/fixture-preview*", (route) =>
    route.fulfill({
      body: previewPdf(),
      contentType: "application/pdf",
      headers: {
        "x-frame-options": "SAMEORIGIN",
        "content-security-policy":
          "frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
      },
    }),
  );
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("emailOperation")) {
      operations.push(text(parseObject(variables.request).operation));
      return route.fulfill({
        json: { errors: [{ extensions: { code: "EMAIL_FAILED" } }] },
      });
    }
    if (query.includes("pengoloDownload"))
      return route.fulfill({
        json: {
          data: {
            pengoloDownload: {
              url: "/fixture-preview",
              name: "Charte des examens et règles de délibération universitaires.pdf",
              mime: "application/pdf",
              size: 800,
            },
          },
        },
      });
    if (query.includes("query Agents"))
      return route.fulfill({
        json: {
          data: {
            pengoloAgents: [
              {
                id: "e".repeat(32),
                ownerId: "",
                projectId: null,
                revision: 1,
                updatedAt: 0,
                data: {
                  name: "Email correspondence",
                  mission: "Compose a reviewed email",
                  skillIds: ["utils.skill.email"],
                  readOnly: true,
                  pluginId: "utils",
                },
              },
            ],
            scribeCapabilities: {
              capabilities: [
                {
                  id: "utils.skill.email",
                  kind: "SKILL",
                  execution: "REGISTERED",
                  pluginId: "utils",
                  name: "Email correspondence",
                  description: "Compose a reviewed email",
                  compatibility: { allowedModels: [], requires: [] },
                },
              ],
            },
          },
        },
      });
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
        pengoloProjects: [],
        pengoloChats: { items: [chat], after: null },
        activeChat: chat,
      };
    else if (query.includes("pengoloChat(")) data = { pengoloChat: chat };
    else if (query.includes("pengoloChats"))
      data = { pengoloChats: { items: [chat], after: null } };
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
  await page.route(`**/pengolo/${chatId}`, (route) =>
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
  await page.goto(`/pengolo/${chatId}`);
  const body = page.getByText("A reviewed draft", { exact: true });
  await expect(body).toBeVisible({ timeout: 30000 });
  await expect(
    page.getByText("hidden@example.org", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Subject", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Show conversation", exact: true }),
  ).toHaveCount(0);
  await expect(page.getByText("Work completed", { exact: true })).toHaveCount(
    0,
  );
  await expect(
    page.getByText("View work and calculations", { exact: true }),
  ).toHaveCount(0);
  await expect(
    page
      .getByRole("button", { name: "Copy response", exact: true })
      .locator("svg"),
  ).toHaveCount(1);
  await expect(page.getByText("pengolo file", { exact: false })).toHaveCount(0);
  await page
    .getByRole("button", {
      name: "Charte des examens et règles de délibération universitaires.pdf",
      exact: true,
    })
    .click();
  const preview = page.getByRole("dialog", {
    name: "Charte des examens et règles de délibération universitaires.pdf",
    exact: true,
  });
  await expect(preview.locator("iframe")).toHaveAttribute("src", /^blob:/);
  await expect
    .poll(() => page.frames().some((frame) => frame.url().startsWith("blob:")))
    .toBe(true);
  const width = await preview.evaluate(
    (element) => element.getBoundingClientRect().width,
  );
  expect(width).toBeGreaterThan(800);
  await expect(
    preview.getByRole("button", { name: "Download", exact: true }),
  ).toBeEnabled();
  await preview
    .getByRole("button", { name: "Close dialog", exact: true })
    .click();
  await expect(
    page.getByRole("checkbox", { name: "Track opening signals", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "Add files and tools", exact: true })
    .click();
  await page
    .getByRole("menuitem", { name: "Specialist teams", exact: true })
    .click();
  const picker = page.getByRole("dialog", {
    name: "Specialist teams",
    exact: true,
  });
  await expect(
    picker.getByRole("textbox", { name: "Name", exact: true }),
  ).toHaveCount(0);
  await expect(
    picker.getByText("Email & correspondence", { exact: true }),
  ).toHaveCount(0);
  await expect(
    picker.getByRole("button", {
      name: "Your custom specialists",
      exact: true,
    }),
  ).toHaveCount(0);
  await picker.getByRole("button", { name: "Done", exact: true }).click();
  await expect(picker).not.toBeVisible();
  await expect(
    page.getByRole("button", { name: "Send email", exact: true }),
  ).toHaveCount(0);
  await page.reload();
  await expect(body).toBeVisible();
  expect(operations).toEqual([]);
});
