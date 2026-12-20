import {
  test,
  expect,
  type BrowserContext,
  type Locator,
  type Page,
} from "@playwright/test";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { cookies, record as object, stringField } from "./wire.ts";

test.use({ actionTimeout: 15_000, navigationTimeout: 30_000 });

const fixture = object(JSON.parse(readFileSync("live-fixture.json", "utf8")));

async function expectCompletedGeneration(
  page: Page,
  context: BrowserContext,
  deadline: number,
): Promise<string> {
  const url = new URL(page.url());
  const chatId = url.pathname.split("/").at(-1);
  expect(chatId).toMatch(/^[a-f0-9]{32}$/);
  let status = "running";
  let title = "";
  let generationId = "";
  const remaining = deadline - Date.now();
  expect(
    remaining,
    "Generation exceeded its existing 90-second budget",
  ).toBeGreaterThan(0);
  await expect
    .poll(
      async () => {
        const response = await context.request.post(
          new URL("/graphql", url).href,
          {
            headers: { origin: url.origin },
            data: {
              query:
                "query Completion($id:String!) { pengoloChat(id:$id) { data { title activeGeneration messages(limit:1) { items { role status generationId } } } } }",
              variables: { id: chatId },
            },
          },
        );
        expect(response.status()).toBe(200);
        const result = object(await response.json());
        expect(result.errors).toBeUndefined();
        const chat = object(object(result.data).pengoloChat);
        const state = object(chat.data);
        if (typeof state.title !== "string")
          throw new Error("Invalid Gateway conversation title");
        title = state.title;
        expect(state).toHaveProperty("activeGeneration");
        if (state.activeGeneration !== null) return "active";
        const messages = object(state.messages).items;
        if (!Array.isArray(messages))
          throw new Error("Invalid Gateway messages");
        const message = object(messages.at(-1));
        expect(message.role).toBe("assistant");
        status = String(message.status);
        if (typeof message.generationId === "string")
          generationId = message.generationId;
        return status;
      },
      { timeout: remaining, intervals: [100, 250, 500] },
    )
    .toMatch(/^(completed|failed|cancelled)$/);
  expect(
    status,
    `Generation ${generationId || "unknown"} ended with ${status}`,
  ).toBe("completed");
  expect(title.trim()).not.toBe("");
  return title;
}

/** Observe the real ingress PUT without recording the signed URL or any credential. */
const submitEvidence = async (
  page: Page,
  input: Locator,
  name: string,
  text: string,
) => {
  const buffer = Buffer.from(text);
  const [response] = await Promise.all([
    page.waitForResponse(
      (item) =>
        item.request().method() === "PUT" &&
        new URL(item.url()).pathname.startsWith("/staging/"),
      { timeout: 30000 },
    ),
    input.setInputFiles({ name, mimeType: "text/plain", buffer }),
  ]);
  expect(new URL(response.url()).origin).toBe(new URL(page.url()).origin);
  expect(response.ok()).toBe(true);
  const headers = await response.request().allHeaders();
  expect("authorization" in headers || "cookie" in headers).toBe(false);
  expect(headers["content-type"]).toBe("text/plain");
  expect(headers["if-none-match"]).toBe("*");
  expect(
    headers["x-amz-checksum-sha256"] ===
      createHash("sha256").update(buffer).digest("base64"),
  ).toBe(true);
};

test("real Pengolo generation survives browser reload", async ({
  page,
  context,
  browser,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await context.addCookies(cookies(fixture.cookies));
  const workspaceResponse = page.waitForResponse(
    (response) => {
      const request = response.request();
      if (
        request.method() !== "POST" ||
        new URL(response.url()).pathname !== "/graphql"
      )
        return false;
      const query = object(request.postDataJSON()).query;
      return typeof query === "string" && query.includes("query Workspace");
    },
    { timeout: 15_000 },
  );
  const [workspace] = await Promise.all([
    workspaceResponse,
    page.goto("/pengolo"),
  ]);
  expect(workspace.status()).toBe(200);
  const result = object(await workspace.json());
  expect(result.errors).toBeUndefined();
  expect(object(result.data).pengoloModels).toMatchObject({
    defaultModel: "fixture",
    models: [{ alias: "fixture", reasoningEfforts: ["medium"] }],
  });
  const catalog = object(object(result.data).pengoloModels);
  if (!Array.isArray(catalog.models)) throw new Error("Invalid model catalog");
  const model = object(catalog.models[0]);
  await expect(
    page.getByRole("button", { name: "Model", exact: true }),
  ).toHaveText(String(model.model || model.alias));
  await submitEvidence(
    page,
    page.locator(".p-composer").getByLabel("Attach files", { exact: true }),
    "Browser evidence.txt",
    "Confidential operational evidence for the authorized library.",
  );
  await expect(page.locator(".p-composer")).toContainText(
    "Browser evidence.txt",
    { timeout: 60000 },
  );
  await page
    .getByRole("button", { name: "Add files and tools", exact: true })
    .click();
  await expect(
    page.getByRole("menuitem", { name: "Galadril Graph Context", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "Add files and tools", exact: true })
    .click();
  await page
    .getByLabel("Message Pengolo", { exact: true })
    .fill(stringField(fixture.prompt));
  const deadline = Date.now() + 90_000;
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page).toHaveURL(/\/pengolo\/[a-f0-9]{32}$/);
  await expect(
    page.getByRole("button", { name: "Stop generation", exact: true }),
  ).toBeVisible();
  const id = page.url();
  await page.reload();
  await expect(page).toHaveURL(id);
  await expectCompletedGeneration(page, context, deadline);
  const replayed = page.getByRole("article", { name: "Pengolo response" });
  await expect(replayed).toContainText('"reasoning_effort":"medium"', {
    timeout: Math.max(1, deadline - Date.now()),
  });
  await expect(replayed).toContainText('"run_python":2', {
    timeout: Math.max(1, deadline - Date.now()),
  });
  await expect(
    page.getByRole("button", { name: "Stop generation", exact: true }),
  ).not.toBeVisible();
  await page.setViewportSize({ width: 390, height: 740 });
  await expect(
    page.getByRole("button", { name: "Open Pengolo sidebar", exact: true }),
  ).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page
    .getByRole("button", { name: "Open Pengolo sidebar", exact: true })
    .click();
  await expect(page.locator(".p-sidebar")).not.toHaveClass(/closed/);
  await page.getByRole("button", { name: "Projects", exact: true }).hover();
  await page
    .getByRole("button", { name: "Create project", exact: true })
    .click();
  const projectDialog = page.getByRole("dialog", {
    name: "Create project",
    exact: true,
  });
  await expect(projectDialog).toBeVisible({ timeout: 15_000 });
  await projectDialog
    .getByLabel("Project name", { exact: true })
    .fill("Browser shared investigation");
  await projectDialog.getByRole("combobox", { name: /^Access/ }).click();
  await page
    .getByRole("option", {
      name: "Shared · selected Galadril roles",
      exact: true,
    })
    .click();
  await projectDialog
    .getByRole("textbox", { name: /^Roles/ })
    .fill("pengolo_reader");
  await projectDialog
    .getByRole("button", { name: "Save project", exact: true })
    .click();
  await expect(projectDialog).toBeHidden();
  const project = page
    .locator(".p-project")
    .filter({ hasText: "Browser shared investigation" });
  await project.locator("summary").click();
  await project
    .getByRole("link", {
      name: "Library for Browser shared investigation",
      exact: true,
    })
    .click();
  const library = page.getByRole("region", {
    name: "File library",
    exact: true,
  });
  await submitEvidence(
    page,
    library.locator('input[type="file"]'),
    "Shared evidence.txt",
    "Evidence shared only with the authorized project role.",
  );
  await expect(
    library.getByText("Shared evidence.txt", { exact: true }),
  ).toBeVisible({ timeout: 60000 });
  if (
    !(await project
      .getByRole("button", {
        name: "New chat in Browser shared investigation",
        exact: true,
      })
      .isVisible())
  )
    await project.locator("summary").click();
  await project
    .getByRole("button", {
      name: "New chat in Browser shared investigation",
      exact: true,
    })
    .click();
  await page
    .getByRole("button", { name: "Add files and tools", exact: true })
    .click();
  await page
    .getByRole("menuitem", { name: "Choose from library", exact: true })
    .click();
  const libraryPicker = page.getByRole("dialog", {
    name: "Attach from library",
    exact: true,
  });
  await libraryPicker
    .getByRole("button", { name: "Shared evidence.txt", exact: true })
    .click();
  await expect(libraryPicker).toBeHidden();
  await expect(page.locator(".p-composer .p-file-chips")).toContainText(
    "Shared evidence.txt",
  );
  await page
    .getByLabel("Message Pengolo", { exact: true })
    .fill(stringField(fixture.prompt));
  const sharedDeadline = Date.now() + 90_000;
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page).toHaveURL(/\/pengolo\/[a-f0-9]{32}$/);
  const sharedChatTitle = await expectCompletedGeneration(
    page,
    context,
    sharedDeadline,
  );
  await expect(
    page.getByRole("article", { name: "Pengolo response" }),
  ).toContainText('"reasoning_effort":"medium"', {
    timeout: Math.max(1, sharedDeadline - Date.now()),
  });
  await expect(
    page.getByRole("button", { name: "Stop generation", exact: true }),
  ).not.toBeVisible();
  const sharedUrl = page.url();
  const administratorContext = await browser.newContext();
  await administratorContext.addCookies(cookies(fixture.administratorCookies));
  const memberContext = await browser.newContext();
  try {
    await memberContext.addCookies(cookies(fixture.memberCookies));
    const member = await memberContext.newPage();
    await member.goto("/pengolo");
    await expect(
      member
        .locator(".p-project")
        .filter({ hasText: "Browser shared investigation" }),
    ).toHaveCount(0);
    for (const forbiddenUrl of [id, sharedUrl]) {
      await member.goto(forbiddenUrl);
      await expect(member.getByRole("alert")).toContainText(
        "no longer available",
      );
      await expect(
        member.getByRole("article", { name: "Pengolo response" }),
      ).toHaveCount(0);
    }
    await member.goto("/pengolo");
    const changeRole = async (operation: string) => {
      const response = await administratorContext.request.post(
        new URL("/graphql", page.url()).href,
        {
          headers: { origin: new URL(page.url()).origin },
          data: {
            query: `mutation { administration { ${operation}(userId:"${stringField(fixture.memberId)}",roleName:"pengolo_reader") } }`,
          },
        },
      );
      expect(response.status()).toBe(200);
      const result: unknown = await response.json();
      expect(result).not.toHaveProperty("errors");
    };
    await changeRole("assignRoleToUser");
    await member.bringToFront();
    const memberProject = member
      .locator(".p-project")
      .filter({ hasText: "Browser shared investigation" });
    await expect(memberProject).toBeVisible({ timeout: 25_000 });
    await memberProject.locator("summary").click();
    await expect(memberProject.locator(".p-chat-row")).toHaveCount(1);
    const memberConversation = memberProject.getByRole("button", {
      name: sharedChatTitle,
      exact: true,
    });
    await expect(memberConversation).toHaveCount(1);
    await memberConversation.click();
    await expect(
      member.getByRole("article", { name: "Pengolo response" }),
    ).toContainText('"reasoning_effort":"medium"');
    if (
      !(await memberProject
        .getByRole("link", {
          name: "Library for Browser shared investigation",
          exact: true,
        })
        .isVisible())
    )
      await memberProject.locator("summary").click();
    await memberProject
      .getByRole("link", {
        name: "Library for Browser shared investigation",
        exact: true,
      })
      .click();
    const memberLibrary = member.getByRole("region", {
      name: "File library",
      exact: true,
    });
    await expect(
      memberLibrary.getByText("Shared evidence.txt", { exact: true }),
    ).toBeVisible();
    await memberLibrary
      .getByRole("button", {
        name: "Actions for Shared evidence.txt",
        exact: true,
      })
      .click();
    await member
      .getByRole("menu", {
        name: "Actions for Shared evidence.txt",
        exact: true,
      })
      .getByRole("menuitem", { name: "Preview", exact: true })
      .click();
    await expect(
      member.getByRole("dialog", { name: "Shared evidence.txt", exact: true }),
    ).toBeVisible();
    await changeRole("unassignRoleFromUser");
    await member.bringToFront();
    await expect(memberProject).toHaveCount(0, { timeout: 25_000 });
    await expect(
      member.getByRole("dialog", { name: "Shared evidence.txt", exact: true }),
    ).toHaveCount(0);

    await expect(
      member.getByText("Shared evidence.txt", { exact: true }),
    ).toHaveCount(0);
    await member.goto(sharedUrl);
    await expect(member.getByRole("alert")).toContainText(
      "no longer available",
    );
  } finally {
    await Promise.all([memberContext.close(), administratorContext.close()]);
  }
  expect(errors).toEqual([]);
});
