import { graphQL } from "./graphql-fixture.ts";
import {
  configurationPath,
  expectExtensionOperation,
  extensionMarketplace,
  extensionQuery,
  extensionSession,
  installExtensionShell,
  mailboxExtension,
} from "./extension-fixture.ts";
import { record, text, parseObject } from "../shared/records.ts";
import { expect, type Page } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import AxeBuilder from "@axe-core/playwright";

test("account settings show the saved document profile and edit one row", async ({
  page,
}, testInfo) => {
  const release = mailboxExtension();
  let profile = {
    revision: 7,
    firstName: "Camille",
    lastName: "Martin",
    email: "camille@example.test",
    address: "10 rue Exemple",
    requireMcpEmailReview: true,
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
    const body = graphQL(route.request().postDataJSON());
    const discovery = extensionQuery(route, body, [release]);
    if (discovery) return discovery;
    if (body.query.includes("pengoloHandwrittenSignatures")) {
      return route.fulfill({
        json: { data: { pengoloHandwrittenSignatures: [] } },
      });
    }
    if (body.query.includes("savePengoloDocumentProfile")) {
      const expected = {
        revision: profile.revision,
        firstName: "Dominique",
        lastName: profile.lastName,
        email: profile.email,
        address: profile.address,
      };
      expect(body.variables.input).toEqual(expected);
      profile = { ...profile, ...expected, revision: profile.revision + 1 };
      return route.fulfill({
        json: { data: { savePengoloDocumentProfile: true } },
      });
    }
    return route.fulfill({
      json: { data: { pengoloDocumentProfile: profile } },
    });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/settings\/user(?:\?.*)?$/, (route) =>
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
  await page.goto("/settings/user#account");
  await expect(
    page.getByRole("heading", { name: "General", exact: true }),
  ).toBeVisible({ timeout: 60000 });
  await expect(page.getByRole("link", { name: /Email accounts/ })).toHaveCount(
    0,
  );
  await expect(page.getByText("Camille", { exact: true })).toBeVisible();
  const edit = page.getByRole("button", { name: "Edit First name" });
  await edit.click();
  const dialog = page.getByRole("dialog", { name: "Edit First name" });
  const input = dialog.getByRole("textbox", { name: "First name" });
  await expect(input).toBeFocused();
  await input.fill("Cancelled");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(edit).toBeFocused();
  await expect(page.getByText("Camille", { exact: true })).toBeVisible();
  await edit.click();
  await expect(input).toHaveValue("Camille");
  await input.fill("Dominique");
  await dialog.getByRole("button", { name: "Save", exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(
    page.getByRole("status").filter({ hasText: "Details saved." }),
  ).toBeVisible();
  await page.reload();
  await expect(page.getByText("Dominique", { exact: true })).toBeVisible();
  await expect(page.getByText("Capacity", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Title", { exact: true })).toHaveCount(0);
  expect(profile.requireMcpEmailReview).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("account-wide.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("button", { name: "Edit First name" }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("account-narrow.png") });
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(page.getByText("Dominique", { exact: true })).toHaveCount(0);
});

test("personal instructions load, save and survive navigation without exposing an owner selector", async ({
  page,
}, testInfo) => {
  let preferences = { revision: 0, instructions: "" };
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
    const body = graphQL(route.request().postDataJSON());
    if (body.query.includes("updatePengoloPreferences")) {
      expect(Object.keys(record(body.variables.input)).sort()).toEqual([
        "instructions",
        "revision",
      ]);
      expect(record(body.variables.input).revision).toBe(preferences.revision);
      preferences = {
        revision: preferences.revision + 1,
        instructions: text(record(body.variables.input).instructions),
      };
      return route.fulfill({
        json: { data: { updatePengoloPreferences: preferences } },
      });
    }
    if (body.query.includes("pengoloPreferences"))
      return route.fulfill({
        json: { data: { pengoloPreferences: preferences } },
      });
    return route.fulfill({ json: { data: {} } });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/settings\/user(?:\?.*)?$/, (route) =>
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
  await page.goto("/settings/user#personalization");
  const field = page.getByRole("textbox", {
    name: "Personal instructions",
    exact: true,
  });
  await expect(field).toBeEnabled({ timeout: 30_000 });
  await field.fill("Réponds en français, avec un ton sobre.");
  await page
    .getByRole("button", { name: "Save instructions", exact: true })
    .click();
  await expect(
    page.getByRole("status").filter({ hasText: "Instructions saved" }),
  ).toBeVisible();
  await page.reload();
  await expect(field).toHaveValue("Réponds en français, avec un ton sobre.");
  await page.screenshot({
    path: testInfo.outputPath("personal-instructions-wide.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(field).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: testInfo.outputPath("personal-instructions-narrow.png"),
    fullPage: true,
  });
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(field).toHaveValue("");
  await expect(field).toBeDisabled();
});

const installMailFixture = async (page: Page) => {
  await installExtensionShell(
    page,
    /\/(?:settings\/email|marketplace)(?:\?.*)?$/,
  );
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("tenant", "owner") }),
  );
  return mailboxExtension();
};

test("the registered mail consent callback preserves only the installed configuration route", async ({
  page,
}) => {
  const release = await installMailFixture(page);
  const operations: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const discovery =
      extensionQuery(route, input, [release]) ??
      extensionMarketplace(route, input, [release]);
    if (discovery) return discovery;
    if (!input.query.includes("extensionOperation"))
      return route.fulfill({ json: { data: {} } });
    expectExtensionOperation(input, release);
    operations.push(parseObject(input.variables.request).operation);
    return route.fulfill({ json: { data: { extensionOperation: "[]" } } });
  });

  await page.goto("/settings/email?code=fixture-code&state=unbound");
  await expect(
    page.getByText("Authorization could not be completed."),
  ).toBeVisible();
  await expect(page).toHaveURL(
    new URL(configurationPath(release, "email"), page.url()).href,
  );
  await expect(
    page.getByRole("heading", { name: "Email accounts", exact: true }),
  ).toBeVisible();
  expect(operations).not.toContain("consent_complete");
});

test("the email wizard sends each approved operation after confirmation", async ({
  page,
}, info) => {
  const release = await installMailFixture(page);
  const requests: Record<string, unknown>[] = [];
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const available =
      extensionQuery(route, input, [release]) ??
      extensionMarketplace(route, input, [release]);
    if (available) return available;
    if (!input.query.includes("extensionOperation"))
      return route.fulfill({ json: { data: {} } });

    expectExtensionOperation(input, release);
    const request = parseObject(input.variables.request);
    const operation = text(request.operation);
    requests.push(request);
    let response: unknown;
    switch (operation) {
      case "settings_accounts":
      case "consent_providers":
        response = [];
        break;
      case "settings_discover":
        response = {
          imap_host: "imap.example.org",
          smtp_host: "smtp.example.org",
          smtp_port: 587,
        };
        break;
      case "settings_validate":
      case "settings_create":
        response = { ok: true };
        break;
      default:
        throw new Error("Unapproved operation in the email fixture");
    }
    return route.fulfill({
      json: { data: { extensionOperation: JSON.stringify(response) } },
    });
  });
  await page.goto("/settings/email");
  await expect(page).toHaveURL(
    new URL(configurationPath(release, "email"), page.url()).href,
  );
  await expect(
    page.getByRole("heading", { name: "Email accounts", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Connect an email account", exact: true })
    .click();
  await page
    .getByRole("textbox", { name: "Email address", exact: true })
    .fill("person@example.org");
  await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  expect(requests.map(({ operation }) => operation)).not.toContain(
    "settings_discover",
  );

  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(
    page.getByRole("textbox", { name: "IMAP server", exact: true }),
  ).toHaveValue("imap.example.org");
  await page.screenshot({
    path: info.outputPath("studio-servers.png"),
    animations: "disabled",
  });
  await expect(page.getByText("Step 2 of 3", { exact: true })).toBeVisible();
  expect(
    requests.find(({ operation }) => operation === "settings_discover"),
  ).toMatchObject({
    address: "person@example.org",
  });
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  const password = page.getByLabel("Password", { exact: true });
  await expect(password).toHaveValue("");
  await expect(
    page.getByText("survey.input.mailbox", { exact: true }).last(),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Connection name", exact: true })
    .fill("Support");
  await page
    .getByRole("textbox", { name: "Username", exact: true })
    .fill("fixture-user");
  await password.fill("discard-on-back");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Back", exact: true })
    .click();
  await expect(password).toHaveCount(0);
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(password).toHaveValue("");
  await password.fill("fixture-password");
  expect(requests.every((request) => !Object.hasOwn(request, "password"))).toBe(
    true,
  );
  await page
    .getByRole("button", { name: "Save connection", exact: true })
    .click();
  await expect
    .poll(() =>
      requests.find(({ operation }) => operation === "settings_create"),
    )
    .toMatchObject({
      name: "Support",
      address: "person@example.org",
      imap_host: "imap.example.org",
      username: "fixture-user",
      password: "fixture-password",
    });
  expect(
    requests.find(({ operation }) => operation === "settings_validate"),
  ).toMatchObject({ imap_host: "imap.example.org" });
  await expect(page.getByText("fixture-password", { exact: true })).toHaveCount(
    0,
  );
});

test("authorized mail settings rotate credentials without displaying stored secrets or sending controls", async ({
  page,
}, testInfo) => {
  const release = await installMailFixture(page);
  const id = "a".repeat(32);
  const account = {
    id,
    account: id,
    account_revision: 1,
    name: "Support",
    address: "support@example.org",
    imap_host: "imap.example.org",
    smtp_host: "smtp.example.org",
    smtp_port: 465,
    folders: "INBOX",
    poll_seconds: 120,
    enabled: true,
    ingest: false,
    can_edit: true,
    can_delete: false,
    can_grant: false,
    can_reveal: false,
    can_use: true,
    sync_status: "ok",
    last_sync: 1700000000,
  };
  const rotations: Record<string, unknown>[] = [];
  const collections: Record<string, unknown>[] = [];
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const available =
      extensionQuery(route, input, [release]) ??
      extensionMarketplace(route, input, [release]);
    if (available) return available;
    if (!input.query.includes("extensionOperation"))
      return route.fulfill({ json: { data: {} } });
    expectExtensionOperation(input, release);
    const request = parseObject(input.variables.request);
    let response: unknown;
    switch (request.operation) {
      case "consent_providers":
        response = [];
        break;
      case "settings_accounts":
        response = [{ ...account, password: "stored-value-must-not-render" }];
        break;
      case "settings_rotate":
        rotations.push(request);
        account.account_revision++;
        response = { ok: true };
        break;
      case "settings_update_collection":
        collections.push(request);
        account.ingest = request.ingest === true;
        account.account_revision++;
        response = { ok: true };
        break;
      default:
        throw new Error("Unexpected operation in the email account fixture");
    }
    return route.fulfill({
      json: { data: { extensionOperation: JSON.stringify(response) } },
    });
  });

  await page.goto(configurationPath(release, "email"));
  await expect(
    page.getByRole("heading", { name: "Email accounts", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("support@example.org", { exact: true }).first(),
  ).toBeVisible();
  await expect(page.getByText("stored-value-must-not-render")).toHaveCount(0);
  await page.screenshot({
    path: testInfo.outputPath("studio-accounts.png"),
    animations: "disabled",
  });
  await page
    .getByRole("row", { name: /Support/ })
    .getByRole("button", { name: /Open Support/ })
    .click();
  await page
    .getByRole("button", { name: "Change password", exact: true })
    .click();

  const password = page.getByLabel("Password", { exact: true });
  await expect(password).toHaveValue("");
  await expect(
    page.getByText("survey.input.mailbox", { exact: true }).last(),
  ).toBeVisible();
  await password.fill("replacement-password");
  expect(rotations).toHaveLength(0);
  await page
    .getByRole("button", { name: "Save password", exact: true })
    .click();
  await expect
    .poll(() => rotations)
    .toEqual([
      {
        operation: "settings_rotate",
        account: id,
        account_revision: 1,
        imap_host: "imap.example.org",
        password: "replacement-password",
      },
    ]);
  await expect(
    page.getByRole("button", {
      name: /Reveal credentials|Send email|Edit draft/,
    }),
  ).toHaveCount(0);
  await expect(
    page.getByText("replacement-password", { exact: true }),
  ).toHaveCount(0);
  const passwordDialog = page.getByRole("dialog").filter({
    has: page.getByRole("heading", { name: "Change password", exact: true }),
  });
  await expect(passwordDialog).toBeVisible();
  await expect(password).toHaveValue("");
  await password.press("Escape");
  await expect(passwordDialog).toBeHidden();
  await page
    .getByRole("row", { name: /Support/ })
    .getByRole("button", { name: /Open Support/ })
    .click();
  await page
    .getByRole("button", { name: "Edit collection", exact: true })
    .click();
  await page
    .getByRole("checkbox", { name: "Send messages to pipelines" })
    .check();
  await page
    .getByRole("button", { name: "Save collection settings", exact: true })
    .click();
  await expect
    .poll(() => collections)
    .toEqual([
      expect.objectContaining({
        operation: "settings_update_collection",
        account_revision: 2,
        ingest: true,
      }),
    ]);
  expect(
    (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze())
      .violations,
  ).toEqual([]);
  await page.screenshot({
    path: testInfo.outputPath("email-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByText("survey.input.mailbox", { exact: true }).last(),
  ).toBeVisible();
  expect(
    (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze())
      .violations,
  ).toEqual([]);
  await page.screenshot({
    path: testInfo.outputPath("email-narrow.png"),
    fullPage: true,
  });
});

test("legacy email reference routes cannot trigger a mailbox operation", async ({
  page,
}) => {
  const reference = `GDR-${"B".repeat(32)}`;
  const operations: string[] = [];
  const release = mailboxExtension();
  await installExtensionShell(page, /\/email\/GDR-[A-F0-9]{32}$/);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("tenant", "reader") }),
  );
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const discovery = extensionQuery(route, input, [release]);
    if (discovery) return discovery;
    if (input.query.includes("extensionOperation"))
      operations.push(text(parseObject(input.variables.request).operation));
    return route.fulfill({ json: { data: {} } });
  });

  await page.goto(`/email/${reference}`);
  await expect(
    page.getByText(
      "Resources could not be loaded. Check your access and try again.",
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Email accounts", exact: true }),
  ).toHaveCount(0);
  expect(operations).toEqual([]);
});

test("a handwritten mark can be saved, previewed, and removed", async ({
  page,
}, testInfo) => {
  const id = "a".repeat(32);
  let mark:
    | { id: string; label: string; createdAt: number; includeCaption: boolean }
    | undefined;
  let trace: string | undefined;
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
    if (query.includes("createPengoloHandwrittenSignature")) {
      trace = text(record(variables.input).trace);
      const ink: unknown = JSON.parse(trace);
      if (record(variables.input).label === "Imported mark") {
        expect(text(record(ink).png)).toMatch(/^[A-Za-z0-9_-]+$/);
        expect(
          Buffer.from(text(record(ink).png), "base64url").readUInt32BE(12),
        ).toBe(0x49484452);
      } else {
        expect(ink).toHaveLength(1);
      }
      mark = {
        id,
        label: text(record(variables.input).label),
        createdAt: 1,
        includeCaption: false,
      };
      return route.fulfill({
        json: { data: { createPengoloHandwrittenSignature: mark } },
      });
    }
    if (query.includes("updatePengoloHandwrittenSignatureCaption")) {
      expect(variables.id).toBe(id);
      if (!mark) throw new Error("Missing fixture mark");
      if (typeof variables.includeCaption !== "boolean")
        throw new Error("Missing boolean caption setting");
      mark = { ...mark, includeCaption: variables.includeCaption };
      return route.fulfill({
        json: { data: { updatePengoloHandwrittenSignatureCaption: true } },
      });
    }
    if (query.includes("deletePengoloHandwrittenSignature")) {
      expect(variables.id).toBe(id);
      mark = undefined;
      trace = undefined;
      return route.fulfill({
        json: { data: { deletePengoloHandwrittenSignature: true } },
      });
    }
    if (query.includes("pengoloHandwrittenSignatureTrace")) {
      expect(variables.id).toBe(id);
      return route.fulfill({
        json: { data: { pengoloHandwrittenSignatureTrace: trace } },
      });
    }
    if (query.includes("pengoloHandwrittenSignatures"))
      return route.fulfill({
        json: { data: { pengoloHandwrittenSignatures: mark ? [mark] : [] } },
      });
    return route.fulfill({
      json: {
        data: {
          pengoloDocumentProfile: {
            revision: 0,
            firstName: "",
            lastName: "",
            email: "",
            address: "",
            requireMcpEmailReview: false,
          },
        },
      },
    });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/settings\/user(?:\?.*)?$/, (route) =>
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
  await page.goto("/settings/user#account");
  await expect(page.getByText("No saved signatures.")).toBeVisible({
    timeout: 60_000,
  });
  const add = page.getByRole("button", { name: "Add signature", exact: true });
  const drawing = page.getByRole("dialog", { name: "Add signature" });
  const label = drawing.getByRole("textbox", { name: "Signature label" });
  await expect(
    page.getByRole("textbox", { name: "Signature label" }),
  ).toHaveCount(0);
  await add.click();
  await label.fill("Discard this");
  await drawing.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(drawing).toBeHidden();
  await expect(add).toBeFocused();
  await add.click();
  await expect(label).toHaveValue("");
  await label.fill("My mark");
  const pad = drawing.getByRole("img", { name: "Signature drawing area" });
  await pad.scrollIntoViewIfNeeded();
  const bounds = await pad.boundingBox();
  if (!bounds) throw new Error("Missing signature drawing area");
  await page.mouse.move(bounds.x + 25, bounds.y + 25);
  await page.mouse.down();
  await page.mouse.move(bounds.x + 80, bounds.y + 50, { steps: 4 });
  await page.mouse.up();
  await page.screenshot({
    path: testInfo.outputPath("signature-drawing-wide.png"),
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(drawing).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("signature-drawing-narrow.png"),
  });
  await drawing.getByRole("button", { name: "Save signature" }).click();
  await expect(drawing).toBeHidden();
  await expect(add).toBeFocused();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page
    .getByRole("region", { name: "Handwritten signatures" })
    .screenshot({
      path: testInfo.outputPath("signature-list.png"),
    });
  await page.getByRole("button", { name: "My mark", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "My mark" })).toBeVisible();
  await expect(
    page.getByRole("img", { name: "Saved signature preview" }),
  ).toBeVisible();
  await page
    .getByRole("heading", { name: "Handwritten signatures" })
    .scrollIntoViewIfNeeded();
  const mention = page.getByRole("checkbox", {
    name: "Include electronic signature note",
  });
  await expect(mention).not.toBeChecked();
  await mention.check();
  await expect.poll(() => mark?.includeCaption).toBe(true);
  await page.getByRole("button", { name: "Close dialog" }).click();
  await page.getByRole("button", { name: "My mark", exact: true }).click();
  await expect(mention).toBeChecked();
  await page.screenshot({ path: testInfo.outputPath("signature-wide.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByRole("img", { name: "Saved signature preview" })
    .scrollIntoViewIfNeeded();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("signature-narrow.png") });
  await page
    .getByRole("button", { name: "Remove signature", exact: true })
    .click();
  await page.getByRole("button", { name: "Confirm removal" }).click();
  await expect(page.getByText("No saved signatures.")).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await add.click();
  await label.fill("Imported mark");
  await drawing.getByRole("button", { name: "Upload", exact: true }).click();
  const input = drawing.locator('input[type="file"]');
  await input.setInputFiles({
    name: "invalid.svg",
    mimeType: "image/svg+xml",
    buffer: Buffer.from("<svg/>"),
  });
  await expect(drawing.getByRole("alert")).toBeVisible();
  const sample = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 320;
    canvas.height = 160;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Missing canvas");
    ctx.strokeStyle = "#182740";
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.moveTo(70, 117);
    ctx.bezierCurveTo(100, 10, 180, 15, 127, 103);
    ctx.bezierCurveTo(145, 96, 158, 64, 175, 88);
    ctx.quadraticCurveTo(200, 113, 235, 62);
    ctx.stroke();
    return canvas.toDataURL("image/png").split(",")[1] ?? "";
  });
  const dataTransfer = await page.evaluateHandle((base64) => {
    const transfer = new DataTransfer();
    const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
    transfer.items.add(
      new File([bytes], "signature.png", { type: "image/png" }),
    );
    return transfer;
  }, sample);
  const dropZone = drawing.locator("[data-file-drop]");
  const dropOverlay = dropZone.getByRole("status", {
    name: "Drop your signature here",
  });
  await dropZone.dispatchEvent("dragenter", { dataTransfer });
  await dropZone.dispatchEvent("dragover", { dataTransfer });
  await expect(dropOverlay).toBeVisible();
  await dropZone.dispatchEvent("drop", { dataTransfer });
  await dataTransfer.dispose();
  await expect(dropOverlay).toBeHidden();
  const preview = drawing.getByRole("img", { name: "Saved signature preview" });
  await expect(preview).toBeVisible();
  await expect
    .poll(() =>
      preview.evaluate(
        (image) => image instanceof HTMLImageElement && image.naturalWidth,
      ),
    )
    .toBeGreaterThan(0);
  await drawing.screenshot({
    path: testInfo.outputPath("signature-import.png"),
  });
  await drawing.getByRole("button", { name: "Save signature" }).click();
  await expect(drawing).toBeHidden();
  await page
    .getByRole("button", { name: "Imported mark", exact: true })
    .click();
  await expect(
    page
      .getByRole("dialog", { name: "Imported mark" })
      .getByRole("img", { name: "Saved signature preview" }),
  ).toBeVisible();
});
