import { readCssColors, readThemeColor } from "../../ui/src/testing.ts";
import { required } from "./support.ts";
import { readFile, writeFile } from "node:fs/promises";
import { gzipSync } from "node:zlib";
import { graphQL } from "./graphql-fixture.ts";
import { record, text, parseObject } from "../shared/records.ts";
import { expect, type Page } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import AxeBuilder from "@axe-core/playwright";
import { parse, Kind } from "graphql";
import type { GenerationReplay } from "../app/utils/pengolo-api.ts";
import type { ChartSpec } from "../app/utils/pengolo-markdown.ts";

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => console.error(error.stack));
  page.on("console", (message) => {
    if (message.type() === "error") console.error(message.text());
  });
});

async function mockDashboard(
  page: Page,
  libraryItems: object[] = [],
  overrides: Record<string, unknown> & {
    pengoloStream?: GenerationReplay;
  } = {},
) {
  const shell = await page.request.get("/login");
  for (const path of [
    "/pengolo",
    "/pengolo?*",
    "/pengolo/*",
    "/settings/sso",
    "/builder",
    "/ontology",
    "/pipeline",
  ])
    await page.route(`**${path}`, (route) =>
      route.request().isNavigationRequest()
        ? route.fulfill({ response: shell })
        : route.continue(),
    );
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "ui-user",
        tenant: "ui-tenant",
        displayName: "Alex Morgan",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.route("**/auth/start", (route) =>
    route.fulfill({
      json: { local: true, redirect: "/oauth2/auth?fixture=ui" },
    }),
  );
  await page.route("**/oauth2/auth?fixture=ui", (route) =>
    route.fulfill({ status: 302, headers: { location: "/login?flow=ui" } }),
  );
  await page.route("**/login?flow=ui", (route) =>
    route.request().isNavigationRequest()
      ? route.continue()
      : route.fulfill({ body: "Flow prepared" }),
  );
  await page.route("**/auth/local/flow?flow=ui", (route) =>
    route.fulfill({
      json: {
        action: "/identity/self-service/login?flow=ui",
        method: "post",
        nodes: [
          {
            type: "input",
            attributes: {
              name: "csrf_token",
              type: "hidden",
              value: "fixture-csrf",
            },
            meta: {},
          },
          {
            type: "input",
            attributes: { name: "password", type: "password", required: true },
            meta: { label: { text: "Password" } },
          },
          {
            type: "input",
            attributes: { name: "method", type: "submit", value: "password" },
            meta: {},
          },
        ],
      },
    }),
  );
  await page.route("**/identity/self-service/login?flow=ui", async (route) => {
    const request = route.request();
    const fields = await new Request(request.url(), {
      method: "POST",
      headers: { "content-type": request.headers()["content-type"] ?? "" },
      body: new Uint8Array(request.postDataBuffer() ?? []),
    }).formData();
    expect(fields.get("csrf_token")).toBe("fixture-csrf");
    expect(fields.get("method")).toBe("password");
    await route.fulfill({ status: 200, body: "Fixture sign-in completed" });
  });
  await page.route("**/", (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.fulfill({ body: "Signed in" }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage((raw) => {
      const request = parseObject(String(raw));
      if (request.type === "connection_init")
        socket.send(JSON.stringify({ type: "connection_ack" }));
      if (
        request.type === "subscribe" &&
        text(record(request.payload).query).includes("pengoloStream") &&
        overrides.pengoloStream
      )
        socket.send(
          JSON.stringify({
            id: request.id,
            type: "next",
            payload: { data: { pengoloStream: overrides.pengoloStream } },
          }),
        );
    }),
  );
  let personLabel = "Alex";
  let roleLabel = "analyst";
  await page.route("**/graphql", (route) => {
    const payload = graphQL(route.request().postDataJSON());
    if (payload.query.includes("setDirectoryDisplayName")) {
      expect(payload.variables.id).toBe(
        payload.variables.kind === "role" ? "analyst" : "ui-user",
      );
      if (payload.variables.kind === "role")
        roleLabel = text(payload.variables.name);
      else personLabel = text(payload.variables.name);
      return route.fulfill({
        json: { data: { administration: { setDirectoryDisplayName: true } } },
      });
    }
    if (payload.query.includes("mutation savePengoloProject")) {
      const input = record(payload.variables.input);
      expect(input.id).toBe("project-fixture");
      return route.fulfill({
        json: {
          data: {
            savePengoloProject: {
              id: input.id,
              ownerId: "ui-user",
              revision: 2,
              data: input,
            },
          },
        },
      });
    }
    const requestedFields = parse(payload.query).definitions.flatMap(
      (definition) =>
        definition.kind === Kind.OPERATION_DEFINITION
          ? definition.selectionSet.selections.flatMap((selection) =>
              selection.kind === Kind.FIELD
                ? [selection.alias?.value ?? selection.name.value]
                : [],
            )
          : [],
    );
    const respond = (response: { json: { data: Record<string, unknown> } }) =>
      route.fulfill({
        json: {
          data: Object.fromEntries(
            requestedFields.map((name) => [
              name,
              name === "activeChat" && !payload.variables?.withChat
                ? null
                : (overrides[name] ?? response.json.data[name] ?? null),
            ]),
          ),
        },
      });
    return respond({
      json: {
        data: {
          pengoloIdentity: {
            version: "ui",
            administrator: true,
            webSearchAvailable: true,
          },
          pengoloModels: {
            defaultModel: "fixture",
            models: [
              {
                alias: "fixture",
                model: "Fixture model",
                provider: "fixture",
                reasoningEfforts: ["medium"],
              },
            ],
          },
          pengoloProjects: [
            {
              id: "project-fixture",
              ownerId: "ui-user",
              revision: 1,
              data: {
                name: "Operations",
                icon: "📁",
                color: "#d97706",
                shared: false,
                roles: [],
                contextMode: "project",
              },
            },
          ],
          pengoloChats: {
            items: [
              {
                id: "chat-fixture",
                ownerId: "ui-user",
                projectId: null,
                revision: 1,
                data: { title: "Daily review", pinned: false },
              },
            ],
            after: null,
          },
          pengoloLibrary: { items: libraryItems, after: null },
          pengoloAgents: [],
          scribeCapabilities: { capabilities: [] },
          administration: {
            ssoSettings: {
              organizationName: "Galadril",
              organization_name: "Galadril",
              passkey_mfa: false,
              permission_import: false,
              connections: [],
            },
            users: {
              items: [
                {
                  userId: "ui-user",
                  email: "alex@example.test",
                  displayName: personLabel,
                  isActive: true,
                },
              ],
              after: null,
            },
            roles: {
              items: [{ roleName: "analyst", displayName: roleLabel }],
              after: null,
            },
            accessGraph: {
              nodes: [
                {
                  id: "user:ui-user",
                  label: personLabel,
                  kind: "user",
                  resourceId: "ui-user",
                },
                {
                  id: "role:analyst",
                  label: roleLabel,
                  kind: "role",
                  resourceId: "analyst",
                },
                {
                  id: "document:report",
                  label: "Quarterly report",
                  kind: "document",
                  resourceId: "report",
                },
              ],
              edges: [
                {
                  source: "user:ui-user",
                  target: "role:analyst",
                  relation: "member",
                },
                {
                  source: "role:analyst",
                  target: "document:report",
                  relation: "owner",
                },
                {
                  source: "role:analyst",
                  target: "document:report",
                  relation: "reader",
                },
              ],
              truncated: false,
            },
            cedarPolicies: [],
          },
        },
      },
    });
  });
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
}

async function signIn(page: Page) {
  await mockDashboard(page);
  // Playwright routes only the first URL of a redirect chain; the fixture models its terminal response.
  await page.addInitScript(() => {
    const request = window.fetch.bind(window);
    window.fetch = async (input, options) => {
      const response = await request(input, options);
      const target = new URL(
        input instanceof Request ? input.url : String(input),
        location.origin,
      );
      if (
        target.pathname === "/identity/self-service/login" &&
        target.searchParams.get("flow") === "ui" &&
        response.ok
      )
        Object.defineProperty(response, "url", {
          value: `${location.origin}/`,
        });
      return response;
    };
  });
  await page.goto("/login");
  await page
    .getByRole("textbox", { name: "Work email", exact: true })
    .fill("ui@example.test");
  await page.getByRole("button", { name: "Continue", exact: true }).click();

  const password = page.locator('input[name="password"]');
  // The login step focuses its field after the entering transition.
  await expect(password).toBeFocused();
  await password.fill("Fixture-only-password");
  await expect(password).toHaveValue("Fixture-only-password");
  const [submitted] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname === "/identity/self-service/login",
    ),
    page.getByRole("button", { name: "Sign in", exact: true }).click(),
  ]);
  expect(submitted.ok()).toBe(true);
  await expect(page).toHaveURL((url) => url.pathname === "/");
  await expect(page.getByLabel("Account menu")).toBeVisible();
}

test("login stays accessible and responsive with shared controls", async ({
  page,
}, info) => {
  await page.goto("/login");
  await expect(
    page.getByRole("heading", { name: "Sign in to Galadril" }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Work email" }),
  ).toHaveAttribute("data-ui", "input");
  await expect(page.getByRole("heading")).toHaveCount(1);
  await expect(page.getByRole("complementary")).toHaveCount(0);
  await expect(page.getByRole("button")).toHaveCount(1);
  await expect(page.getByRole("contentinfo")).toHaveCount(0);
  await expect(
    page.getByText("Your work email. Your organization’s sign-in.", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByText("Your organization manages your credentials and access.", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.locator("[data-auth-decoration]")).toHaveAttribute(
    "aria-hidden",
    "true",
  );
  const panel = page.getByRole("region", { name: "Sign in to Galadril" });
  await expect(panel).toBeInViewport({ ratio: 1 });
  expect(await readCssColors(panel, "background-color")).not.toEqual(
    await readCssColors(page.getByRole("main"), "background-color"),
  );
  expect(
    (
      await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.screenshot({
    path: info.outputPath("login-desktop.png"),
    fullPage: true,
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: info.outputPath("login-mobile.png"),
    fullPage: true,
    animations: "disabled",
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("password flow retains CSRF and submitter values before mounting the workspace", async ({
  page,
}) => {
  await signIn(page);
  await page.getByLabel("Account menu").click();
  await expect(
    page.getByRole("link", { name: "Administration", exact: true }),
  ).toBeVisible();
});

test("administration disclosures, spacing and graph selections remain actionable", async ({
  page,
}, info) => {
  await mockDashboard(page);
  await page.goto("/settings/sso#users");
  const advanced = page.getByText("Link an existing account · advanced", {
    exact: true,
  });
  await advanced.click();
  await expect(
    page.getByLabel("Company domain", { exact: true }),
  ).toBeVisible();
  await advanced.click();
  await expect(page.getByLabel("Company domain", { exact: true })).toBeHidden();
  await page.getByRole("link", { name: /Sign-in & security/ }).click();
  const instructions = page.getByRole("button", {
    name: "Get verification instructions",
  });
  const next = page.getByRole("button", { name: "Continue", exact: true });
  const first = await instructions.boundingBox();
  const second = await next.boundingBox();
  expect(
    first &&
      second &&
      (second.y >= first.y + first.height || second.x >= first.x + first.width),
  ).toBe(true);
  await page.getByRole("link", { name: /Permissions/ }).click();
  await page.getByRole("button", { name: /Manage roles and people/ }).click();
  await page.locator(".vue-flow__node").filter({ hasText: "analyst" }).click();
  await expect(
    page.getByRole("dialog", { name: "Access for analyst" }),
  ).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Who needs access?" }),
  ).toContainText("analyst");
  await expect(
    page.getByRole("button", { name: "Edit general access rules" }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Display name", exact: true })
    .fill("Data analysts");
  await page
    .getByRole("button", { name: "Save display name", exact: true })
    .click();
  await expect(
    page.getByRole("dialog", { name: "Access for Data analysts" }),
  ).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Who needs access?" }),
  ).toContainText("Data analysts");
  await page.getByRole("dialog").evaluate((element) => (element.scrollTop = 0));
  await page.screenshot({
    path: info.outputPath("permissions-desktop.png"),
    fullPage: true,
  });
  await page
    .getByRole("button", { name: "Close access editor", exact: true })
    .click();
  await page.locator(".vue-flow__node").filter({ hasText: "Alex" }).click();
  await expect(
    page.getByRole("combobox", { name: "Who needs access?" }),
  ).toContainText("Alex");
  await page
    .getByRole("textbox", { name: "Display name", exact: true })
    .fill("Alex Morgan");
  await page
    .getByRole("button", { name: "Save display name", exact: true })
    .click();
  await expect(
    page.getByRole("dialog", { name: "Access for Alex Morgan" }),
  ).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: /Manage roles and people/ }).click();
  await expect(
    page.locator(".vue-flow__node").filter({ hasText: "Data analysts" }),
  ).toBeVisible();
  await expect(
    page.locator(".vue-flow__node").filter({ hasText: "Alex Morgan" }),
  ).toBeVisible();
});

test("member permissions isolate pending reads and retry within the open panel", async ({
  page,
}) => {
  await mockDashboard(page);
  const firstStarted = Promise.withResolvers<undefined>();
  const releaseFirst = Promise.withResolvers<undefined>();
  const firstSettled = Promise.withResolvers<undefined>();
  let secondAttempts = 0;
  await page.route("**/graphql", async (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("assignedRoles(userId:")) {
      if (variables.subject === "alex") {
        firstStarted.resolve(undefined);
        await releaseFirst.promise;
        try {
          await route.fulfill({
            json: { errors: [{ message: "Earlier member read failed" }] },
          });
        } finally {
          firstSettled.resolve(undefined);
        }
        return;
      }

      expect(variables.subject).toBe("blair");
      secondAttempts++;
      if (secondAttempts === 1)
        return route.fulfill({
          json: { errors: [{ message: "Current member read failed" }] },
        });

      return route.fulfill({
        json: {
          data: {
            administration: {
              roles: {
                items: [{ roleName: "reviewer", displayName: "Reviewer" }],
                assignedRoles: ["reviewer"],
                after: null,
              },
            },
          },
        },
      });
    }

    if (query.includes("users(search:"))
      return route.fulfill({
        json: {
          data: {
            administration: {
              users: {
                items: [
                  { userId: "alex", displayName: "Alex", isActive: true },
                  { userId: "blair", displayName: "Blair", isActive: true },
                ],
                after: null,
              },
            },
          },
        },
      });

    return route.fallback();
  });

  await page.goto("/settings/sso#users");
  await page.getByRole("button", { name: "Manage Alex" }).click();
  try {
    await firstStarted.promise;
    const firstPanel = page.getByRole("dialog", { name: "Access for Alex" });
    await expect(
      firstPanel.getByText("Loading roles…", { exact: true }),
    ).toHaveAttribute("role", "status");
    await firstPanel.getByRole("button", { name: "Done" }).click();
    await page.getByRole("button", { name: "Manage Blair" }).click();
    const panel = page.getByRole("dialog", { name: "Access for Blair" });
    const retry = panel.getByRole("button", { name: "Try again" });
    await expect(retry).toBeVisible({ timeout: 5_000 });
    await expect(panel.getByRole("alert")).toContainText(
      "Roles could not be loaded. Retry your search.",
    );
    await retry.click();
    await expect(
      panel.getByRole("checkbox", { name: "Reviewer" }),
    ).toBeChecked();
    expect(secondAttempts).toBe(2);
    releaseFirst.resolve(undefined);
    await firstSettled.promise;
    await expect(panel.getByRole("alert")).toBeHidden();
    await page.evaluate(() =>
      window.dispatchEvent(new Event("pengolo-access-invalidated")),
    );
    await expect(panel).toBeHidden();
  } finally {
    releaseFirst.resolve(undefined);
  }
});

test("the people directory only paginates results for the current search", async ({
  page,
}) => {
  await mockDashboard(page);
  const searchStarted = Promise.withResolvers<undefined>();
  const releaseSearch = Promise.withResolvers<undefined>();
  const requests: Record<string, unknown>[] = [];
  await page.route("**/graphql", async (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (!query.includes("users(search:")) return route.fallback();

    requests.push(variables);
    const searched = variables.search === "Blair";
    if (searched && !variables.after) {
      searchStarted.resolve(undefined);
      await releaseSearch.promise;
    }

    const name = variables.after ? "Blair Miles" : searched ? "Blair" : "Alex";
    return route.fulfill({
      json: {
        data: {
          administration: {
            users: {
              items: [{ userId: name, displayName: name, isActive: true }],
              after: variables.after
                ? null
                : searched
                  ? "blair-page"
                  : "all-page",
            },
          },
        },
      },
    });
  });

  await page.goto("/settings/sso#users");
  const loadMore = page.getByRole("button", { name: "Load more people" });
  await expect(loadMore).toBeVisible();
  await page.clock.install();
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1_000));

  try {
    await page.getByRole("searchbox", { name: "Search people" }).fill("Blair");
    await expect(loadMore).toBeHidden({ timeout: 1_000 });
    await expect(
      page.getByRole("button", { name: "Manage Alex" }),
    ).toBeVisible();

    await page.clock.runFor(250);
    await searchStarted.promise;
    await expect(
      page.getByRole("button", { name: "Manage Alex" }),
    ).toBeVisible();
    await expect(loadMore).toBeHidden();
  } finally {
    releaseSearch.resolve(undefined);
    await page.clock.resume();
  }

  await expect(
    page.getByRole("button", { name: "Manage Blair", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Manage Alex" })).toBeHidden();
  await loadMore.click();
  await expect(
    page.getByRole("button", { name: "Manage Blair Miles" }),
  ).toBeVisible();
  expect(requests).toEqual([
    { search: null, after: null },
    { search: "Blair", after: null },
    { search: "Blair", after: "blair-page" },
  ]);
});

test("a failed people page keeps the existing results and can be retried", async ({
  page,
}) => {
  await mockDashboard(page);
  const attemptedCursors: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (!query.includes("users(search:")) return route.fallback();

    if (variables.after) {
      attemptedCursors.push(variables.after);
      if (attemptedCursors.length === 1)
        return route.fulfill({
          json: { errors: [{ message: "Directory replica unavailable" }] },
        });
    }

    const name = variables.after ? "Blair" : "Alex";
    return route.fulfill({
      json: {
        data: {
          administration: {
            users: {
              items: [{ userId: name, displayName: name, isActive: true }],
              after: variables.after ? null : "next-page",
            },
          },
        },
      },
    });
  });

  await page.goto("/settings/sso#users");
  const loadMore = page.getByRole("button", { name: "Load more people" });
  const alex = page.getByRole("button", { name: "Manage Alex" });
  const feedback = page.getByRole("alert", { name: "Administration feedback" });

  await loadMore.click();
  await expect(feedback).toHaveText(
    "More people could not be loaded. Try again.",
  );
  await expect(alex).toBeVisible();

  await loadMore.click();
  await expect(feedback).toBeHidden();
  await expect(alex).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Manage Blair" }),
  ).toBeVisible();
  expect(attemptedCursors).toEqual(["next-page", "next-page"]);
});

for (const protocol of ["HTTP", "GraphQL"]) {
  test(`directory access refusal clears rendered people (${protocol})`, async ({
    page,
  }) => {
    await mockDashboard(page);
    await page.route("**/graphql", (route) => {
      const { query, variables } = graphQL(route.request().postDataJSON());
      if (!query.includes("users(search:")) return route.fallback();

      if (variables.after)
        return protocol === "HTTP"
          ? route.fulfill({ status: 403 })
          : route.fulfill({
              json: {
                errors: [
                  {
                    message: "Directory access no longer allowed",
                    extensions: { code: "FORBIDDEN" },
                  },
                ],
              },
            });

      return route.fulfill({
        json: {
          data: {
            administration: {
              users: {
                items: [
                  { userId: "alex", displayName: "Alex", isActive: true },
                ],
                after: "next-page",
              },
            },
          },
        },
      });
    });

    await page.goto("/settings/sso#users");
    const loadMore = page.getByRole("button", { name: "Load more people" });
    const alex = page.getByRole("button", { name: "Manage Alex" });
    await expect(alex).toBeVisible();
    await loadMore.click();

    await expect(
      page.getByRole("alert", { name: "Administration feedback" }),
    ).toBeVisible();
    await expect(alex).toBeHidden({ timeout: 1_000 });
    await expect(loadMore).toBeHidden();
  });
}

test("access map connections expose names and actions to keyboard users", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/settings/sso#permissions");
  await page.getByRole("button", { name: /Manage roles and people/ }).click();

  const map = page.getByRole("region", { name: "Access map" });
  const membership = map.getByRole("group", {
    name: "From User: Alex to Role: analyst. Has role.",
    exact: true,
  });
  await expect(membership).toBeVisible({ timeout: 5_000 });
  const gridMarks = map.locator("pattern circle");
  await map.evaluate((element) => {
    element.style.setProperty("--ui-layer-border", "var(--ui-info)");
  });
  await expect
    .poll(() => readCssColors(gridMarks, "fill"))
    .toEqual([await readThemeColor(map, "--ui-info")]);
  await map.evaluate((element) => {
    element.style.removeProperty("--ui-layer-border");
  });
  await expect(
    map.getByRole("group", {
      name: "From Role: analyst to Document: Quarterly report. 2 permissions.",
      exact: true,
    }),
  ).toBeVisible();

  await page
    .getByRole("searchbox", { name: "Find people, roles or resources" })
    .focus();
  await page.keyboard.press("Tab");
  await expect(membership).toBeFocused();
  await page.keyboard.press("Enter");
  const editor = page.getByRole("dialog", { name: "Access for Alex" });
  await expect(editor).toBeVisible();
  await expect(
    editor.getByRole("combobox", { name: "Role to assign" }),
  ).toContainText("analyst");
  await editor.getByRole("button", { name: "Close access editor" }).click();
  await expect(membership).toBeFocused();

  const role = map.getByRole("group", { name: "Role: analyst", exact: true });
  await role.press("Space");
  await expect(
    page.getByRole("dialog", { name: "Access for analyst" }),
  ).toBeVisible();
});

test("access map does not reuse a data grant when selecting another subject", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/settings/sso#permissions");
  await page.getByRole("button", { name: /Manage roles and people/ }).click();

  const map = page.getByRole("region", { name: "Access map" });
  await map
    .getByRole("group", {
      name: "From Role: analyst to Document: Quarterly report. 2 permissions.",
      exact: true,
    })
    .press("Enter");
  const analyst = page.getByRole("dialog", { name: "Access for analyst" });
  await expect(
    analyst.getByRole("combobox", { name: "Data resource" }),
  ).toContainText("Quarterly report");
  await analyst.getByRole("button", { name: "Close access editor" }).click();

  await map
    .getByRole("group", {
      name: "From User: Alex to Role: analyst. Has role.",
      exact: true,
    })
    .press("Enter");
  const alex = page.getByRole("dialog", { name: "Access for Alex" });
  await expect(
    alex.getByRole("combobox", { name: "Role to assign" }),
  ).toContainText("analyst");
  await expect(
    alex.getByRole("combobox", { name: "Data resource" }),
  ).toContainText("Choose a visible resource");
  await expect(
    alex.getByRole("button", { name: "Grant data access" }),
  ).toBeDisabled();
});

test("access map pagination uses the cursor returned for the current search", async ({
  page,
}) => {
  await mockDashboard(page);
  const searchStarted = Promise.withResolvers<undefined>();
  const releaseSearch = Promise.withResolvers<undefined>();
  const pages: Record<string, unknown>[] = [];
  await page.route("**/graphql", async (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("accessGraph(search:")) {
      const searched = variables.search === "report";
      if (searched) {
        searchStarted.resolve(undefined);
        await releaseSearch.promise;
      }

      return route.fulfill({
        json: {
          data: {
            administration: {
              accessGraph: {
                nodes: [
                  {
                    id: "document:report",
                    label: "Quarterly report",
                    kind: "document",
                    resourceId: "report",
                  },
                ],
                edges: [],
                truncated: false,
              },
              users: {
                items: [],
                after: searched ? "report-users" : "all-users",
              },
              roles: {
                items: [],
                after: searched ? "report-roles" : "all-roles",
              },
            },
          },
        },
      });
    }

    if (variables.after) {
      pages.push(variables);
      return route.fulfill({
        json: {
          data: {
            administration: { users: { items: [], after: null } },
          },
        },
      });
    }

    return route.fallback();
  });

  await page.goto("/settings/sso#permissions");
  await page.getByRole("button", { name: /Manage roles and people/ }).click();
  const morePeople = page.getByRole("button", { name: "Load more people" });
  const moreRoles = page.getByRole("button", { name: "Load more roles" });
  await expect(morePeople).toBeVisible();
  await expect(moreRoles).toBeVisible();

  await page
    .getByRole("searchbox", { name: "Find people, roles or resources" })
    .fill("report");
  try {
    await searchStarted.promise;
    await expect(
      page.getByText("Quarterly report", { exact: false }),
    ).toBeVisible();
    await expect(morePeople).toBeHidden({ timeout: 1_000 });
    await expect(moreRoles).toBeHidden();
  } finally {
    releaseSearch.resolve(undefined);
  }

  await morePeople.click();
  await expect(morePeople).toBeHidden();
  expect(pages).toEqual([{ search: "report", after: "report-users" }]);
});

test("access map drops denied data and ignores replies from an invalidated scope", async ({
  page,
}) => {
  await mockDashboard(page);
  const searchStarted = Promise.withResolvers<undefined>();
  const releaseSearch = Promise.withResolvers<undefined>();
  const searchSettled = Promise.withResolvers<undefined>();
  let graphResponse: "normal" | "delayed" | "FORBIDDEN" | "UNAUTHENTICATED" =
    "normal";
  await page.route("**/graphql", async (route) => {
    const { query } = graphQL(route.request().postDataJSON());
    if (query.includes("query AccessMapProjectNames"))
      return route.fulfill({
        json: { errors: [{ extensions: { code: "FORBIDDEN" } }] },
      });
    if (!query.includes("accessGraph(search:")) return route.fallback();

    if (graphResponse === "normal") return route.fallback();
    if (graphResponse !== "delayed")
      return route.fulfill({
        json: {
          errors: [
            {
              message: "Internal directory refusal",
              extensions: { code: graphResponse },
            },
          ],
        },
      });

    searchStarted.resolve(undefined);
    await releaseSearch.promise;
    try {
      await route.fulfill({
        json: {
          data: {
            administration: {
              accessGraph: {
                nodes: [
                  {
                    id: "document:delayed",
                    label: "Previous access scope",
                    kind: "document",
                    resourceId: "delayed",
                  },
                ],
                edges: [],
                truncated: false,
              },
              users: { items: [], after: null },
              roles: { items: [], after: null },
            },
          },
        },
      });
    } finally {
      searchSettled.resolve(undefined);
    }
  });

  await page.goto("/settings/sso#permissions");
  const open = page.getByRole("button", { name: /Manage roles and people/ });
  const map = page.getByRole("region", { name: "Access map" });
  const report = map.getByRole("group", {
    name: "Document: Quarterly report",
    exact: true,
  });
  const reload = page.getByRole("button", { name: "Reload access map" });
  await open.click();
  await expect(report).toBeVisible();

  for (const [code, feedback] of [
    ["FORBIDDEN", "Your administrator access does not allow this change."],
    ["UNAUTHENTICATED", "Your session needs verification."],
  ] as const) {
    graphResponse = code;
    await reload.click();
    await expect(page.getByRole("alert", { name: "Feedback" })).toContainText(
      feedback,
    );
    await expect(report).toBeHidden();

    graphResponse = "normal";
    await reload.click();
    await expect(report).toBeVisible();
  }

  graphResponse = "delayed";
  await page
    .getByRole("searchbox", { name: "Find people, roles or resources" })
    .fill("delayed");
  try {
    await searchStarted.promise;
    await report.click();
    const editor = page.getByRole("dialog", {
      name: "Access for Quarterly report",
    });
    await expect(editor).toBeVisible();
    await page.evaluate(() =>
      window.dispatchEvent(new Event("pengolo-access-invalidated")),
    );
    await expect(editor).toBeHidden();
    await expect(map).toBeHidden();
  } finally {
    graphResponse = "normal";
    releaseSearch.resolve(undefined);
  }
  await searchSettled.promise;
  await open.click();
  await expect(report).toBeVisible();
  await expect(page.getByText("Previous access scope")).toBeHidden();
});

test("saved policies discard denied and superseded scope data", async ({
  page,
}) => {
  await mockDashboard(page);
  const delayedRequest = Promise.withResolvers<undefined>();
  const releaseDelayed = Promise.withResolvers<undefined>();
  const delayedSettled = Promise.withResolvers<undefined>();
  let response: "normal" | "denied" | "delayed" | "current" = "normal";
  await page.route("**/graphql", async (route) => {
    const { query } = graphQL(route.request().postDataJSON());
    if (!query.includes("cedarPolicies {")) return route.fallback();

    if (response === "denied")
      return route.fulfill({
        json: { errors: [{ extensions: { code: "FORBIDDEN" } }] },
      });

    const id = {
      normal: "private-hours",
      delayed: "previous-scope-policy",
      current: "current-scope-policy",
    }[response];
    const reply = () =>
      route.fulfill({
        json: {
          data: {
            administration: {
              cedarPolicies: [
                {
                  id,
                  content: `// ${id}\nforbid(principal, action, resource);`,
                  active: true,
                },
              ],
            },
          },
        },
      });

    if (response !== "delayed") return reply();
    delayedRequest.resolve(undefined);
    await releaseDelayed.promise;
    try {
      await reply();
    } finally {
      delayedSettled.resolve(undefined);
    }
  });

  await page.goto("/settings/sso#permissions");
  const showRules = page.getByRole("button", {
    name: /Set general access rules/,
  });
  const back = page.getByRole("button", { name: "All permission options" });
  const savedRules = page.getByRole("heading", { name: "Saved rules" });
  await showRules.click();
  await expect(savedRules).toBeVisible();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const source = page.locator("#cedar-code");
  await expect(source).toHaveValue(/private-hours/);

  response = "denied";
  await back.click();
  await showRules.click();
  await expect(page.getByRole("alert", { name: "Feedback" })).toContainText(
    "Your administrator access does not allow this change.",
  );
  await expect(savedRules).toBeHidden();
  await page.getByRole("button", { name: "Cedar code" }).click();
  await expect(source).toHaveValue("");

  response = "delayed";
  await back.click();
  await showRules.click();
  try {
    await delayedRequest.promise;
    await page.evaluate(() =>
      window.dispatchEvent(new Event("pengolo-access-invalidated")),
    );
    await expect(showRules).toBeVisible();
  } finally {
    response = "current";
    releaseDelayed.resolve(undefined);
  }
  await delayedSettled.promise;
  await showRules.click();
  await expect(
    page.getByText("current-scope-policy", { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByText("previous-scope-policy", { exact: false }),
  ).toBeHidden();
});

const mockPermissionImport = async (
  page: Page,
  importsEnabled: () => boolean = () => true,
) => {
  await mockDashboard(page);
  await page.route("**/graphql", (route) => {
    const { query } = graphQL(route.request().postDataJSON());
    if (!query.includes("permission_import: permissionImport"))
      return route.fallback();
    return route.fulfill({
      json: {
        data: {
          administration: {
            ssoSettings: {
              organization_name: "Galadril",
              passkey_mfa: false,
              permission_import: importsEnabled(),
              connections: [
                {
                  connection_id: "research",
                  domain: "research.example.test",
                  enabled: true,
                },
                {
                  connection_id: "operations",
                  domain: "operations.example.test",
                  enabled: true,
                },
              ],
            },
          },
        },
      },
    });
  });
};

const openPermissionImport = async (page: Page) => {
  await page.goto("/settings/sso#permissions");
  await page
    .getByRole("button", { name: /Import permissions automatically/ })
    .click();
};

test("permission synchronization edits a saved connection without changing its saved draft", async ({
  page,
}) => {
  await mockPermissionImport(page);
  const saved = {
    connectionId: "research",
    claim: "raw.research_groups",
    enabled: true,
    mappings: [{ externalGroup: "Research team", roleName: "analyst" }],
  };
  const writes: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("configureRoleSync")) {
      writes.push(variables.configuration);
      return route.fulfill({
        json: { data: { administration: { configureRoleSync: true } } },
      });
    }
    if (!query.includes("roleSyncConfigurations")) return route.fallback();
    return route.fulfill({
      json: {
        data: {
          administration: {
            roleSyncConfigurations: [saved],
            roles: {
              items: [{ roleName: "analyst", displayName: "Analyst" }],
              after: null,
            },
            users: { items: [], after: null },
          },
        },
      },
    });
  });

  await openPermissionImport(page);
  const connection = page.getByRole("combobox", {
    name: "Company sign-in connection",
  });
  const selectConnection = async (domain: string) => {
    await connection.click();
    await page.getByRole("option", { name: domain }).click();
    await expect(page.getByRole("listbox")).toBeHidden({ timeout: 3_000 });
  };
  await selectConnection("research.example.test");
  await page.getByText("Provider attribute · advanced").click();
  const claim = page.getByRole("textbox", { name: "Group attribute" });
  await expect(claim).toHaveValue("raw.research_groups");
  await claim.fill("raw.unsaved");

  await selectConnection("operations.example.test");
  await expect(claim).toHaveValue("raw.groups");
  await selectConnection("research.example.test");
  await expect(claim).toHaveValue("raw.research_groups");

  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(
    page.getByRole("textbox", { name: "Company group" }),
  ).toHaveValue("Research team");
  await page
    .getByRole("textbox", { name: "Company group" })
    .fill("Research leads");
  await page.getByRole("button", { name: "Review matches" }).click();
  await page.getByRole("button", { name: "Save synchronization" }).click();
  await expect(
    page.getByRole("status", { name: "Administration feedback" }),
  ).toContainText("Company role synchronization saved.");
  expect(writes).toEqual([
    {
      ...saved,
      mappings: [{ externalGroup: "Research leads", roleName: "analyst" }],
    },
  ]);

  await selectConnection("operations.example.test");
  await selectConnection("research.example.test");
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(
    page.getByRole("textbox", { name: "Company group" }),
  ).toHaveValue("Research leads");
});

test("permission import reports a partial result and keeps the reviewed input for correction", async ({
  page,
}) => {
  await mockPermissionImport(page);
  const writes: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("importPermissions(manifest:")) {
      writes.push(variables.manifest);
      return route.fulfill({
        json: {
          data: {
            administration: {
              importPermissions: { applied: 1, complete: false, failedAt: 1 },
            },
          },
        },
      });
    }
    if (!query.includes("roleSyncConfigurations")) return route.fallback();
    return route.fulfill({
      json: {
        data: {
          administration: {
            roleSyncConfigurations: [],
            roles: { items: [], after: null },
            users: { items: [], after: null },
          },
        },
      },
    });
  });
  const changes = [
    { user: "lex", role: "analyst", enabled: true },
    { user: "blair", role: "analyst", enabled: false },
  ];
  const code = JSON.stringify({
    version: 1,
    operations: changes.map((change) => ({
      kind: "role_assignment",
      ...change,
    })),
  });
  await openPermissionImport(page);
  await page.getByRole("button", { name: "Code", exact: true }).click();
  const manifest = page.getByRole("textbox", { name: "Permission manifest" });
  await manifest.fill(code);
  await page.getByRole("button", { name: "Review changes" }).click();
  const review = page.getByRole("dialog", {
    name: "Apply these access changes?",
  });
  await expect(review).toBeVisible();
  expect(writes).toEqual([]);
  await review.getByRole("button", { name: "Confirm" }).click();
  await expect(review).toBeHidden();
  await expect(page.getByRole("alert", { name: "Feedback" })).toContainText(
    "1 changes applied; change 2 could not be applied. Earlier changes remain applied.",
  );
  await expect(manifest).toHaveValue(code);
  expect(writes).toEqual([
    {
      version: 1,
      operations: changes.map((roleAssignment) => ({ roleAssignment })),
    },
  ]);
});

test("permission import leaves an invalidated configuration and forgets its previous cursor", async ({
  page,
}) => {
  await mockPermissionImport(page);
  const loadStarted = Promise.withResolvers<undefined>();
  const releaseLoad = Promise.withResolvers<undefined>();
  const loadSettled = Promise.withResolvers<undefined>();
  let pageCursor = "previous-people";
  await page.route("**/graphql", async (route) => {
    const { query } = graphQL(route.request().postDataJSON());
    if (!query.includes("roleSyncConfigurations")) return route.fallback();

    const cursor = pageCursor;
    if (cursor === "previous-people") {
      loadStarted.resolve(undefined);
      await releaseLoad.promise;
    }
    try {
      await route.fulfill({
        json: {
          data: {
            administration: {
              roleSyncConfigurations: [],
              roles: { items: [], after: null },
              users: { items: [], after: cursor || null },
            },
          },
        },
      });
    } finally {
      if (cursor === "previous-people") loadSettled.resolve(undefined);
    }
  });

  await openPermissionImport(page);
  const enter = page.getByRole("button", {
    name: /Import permissions automatically/,
  });
  try {
    await loadStarted.promise;
    await page.evaluate(() =>
      window.dispatchEvent(new Event("pengolo-access-invalidated")),
    );
    await expect(enter).toBeVisible({ timeout: 1_000 });
  } finally {
    releaseLoad.resolve(undefined);
  }
  await loadSettled.promise;

  pageCursor = "";
  await enter.click();
  const code = page.getByRole("button", { name: "Code", exact: true });
  await code.click();
  const manifest = page.getByRole("textbox", { name: "Permission manifest" });
  await manifest.fill("draft from the previous authority");
  await expect(
    page.getByRole("button", { name: "Load more people" }),
  ).toBeHidden();

  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(enter).toBeVisible();
  await enter.click();
  await code.click();
  await expect(manifest).toHaveValue("");
});

const configurationDirectory = {
  roleSyncConfigurations: [],
  roles: {
    items: [{ roleName: "analyst", displayName: "Analyst" }],
    after: null,
  },
  users: {
    items: [{ userId: "alex", displayName: "Alex Fixture", isActive: true }],
    after: "more-import-people",
  },
};

test("permission import preserves its visual draft on a transient directory error and closes it on refusal", async ({
  page,
}) => {
  await mockPermissionImport(page);
  const cursors: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("roleSyncConfigurations"))
      return route.fulfill({
        json: { data: { administration: configurationDirectory } },
      });
    if (!query.includes("users(search:") || !variables.after)
      return route.fallback();

    cursors.push(variables.after);
    return route.fulfill({
      json: {
        errors: [
          {
            extensions: {
              code: cursors.length === 1 ? "UNAVAILABLE" : "FORBIDDEN",
            },
          },
        ],
      },
    });
  });

  await openPermissionImport(page);
  const morePeople = page.getByRole("button", { name: "Load more people" });
  await expect(morePeople).toBeVisible();
  await page.getByRole("button", { name: /Assign a role/ }).click();
  const person = page.getByRole("combobox", { name: "Person" });
  await person.click();
  await page.getByRole("option", { name: "Alex Fixture" }).click();
  const role = page.getByRole("combobox", { name: "Role", exact: true });
  await role.click();
  await page.getByRole("option", { name: "Analyst" }).click();
  await expect(
    page.getByRole("button", { name: "Review changes" }),
  ).toBeEnabled();

  const feedback = page.getByRole("alert", { name: "Feedback" });
  await morePeople.click();
  await expect(feedback).toHaveText("More people could not be loaded.");
  await expect(person).toContainText("Alex Fixture");
  await expect(role).toContainText("Analyst");
  await expect(morePeople).toBeVisible();

  await morePeople.click();
  await expect(feedback).toContainText(
    "Your administrator access does not allow this change.",
  );
  const enter = page.getByRole("button", {
    name: /Import permissions automatically/,
  });
  await expect(enter).toBeVisible({ timeout: 1_000 });
  await expect(person).toBeHidden();
  expect(cursors).toEqual(["more-import-people", "more-import-people"]);

  await enter.click();
  await expect(morePeople).toBeVisible();
  await expect(person).toBeHidden();
  await expect(
    page.getByRole("button", { name: "Review changes" }),
  ).toBeDisabled();
});

test("permission import sends a reviewed manifest only on confirmation and offers a retry after transport failure", async ({
  page,
}) => {
  await mockPermissionImport(page);
  const writes: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("roleSyncConfigurations"))
      return route.fulfill({
        json: { data: { administration: configurationDirectory } },
      });
    if (!query.includes("importPermissions(manifest:")) return route.fallback();

    writes.push(variables.manifest);
    return writes.length === 1
      ? route.fulfill({ status: 503 })
      : route.fulfill({
          json: {
            data: {
              administration: {
                importPermissions: {
                  applied: 1,
                  complete: true,
                  failedAt: null,
                },
              },
            },
          },
        });
  });

  await openPermissionImport(page);
  await page.getByRole("button", { name: "Code", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "Permission manifest" });
  const review = page.getByRole("button", { name: "Review changes" });
  await editor.fill('{"version":2,"operations":[]}');
  await review.click();
  await expect(page.getByRole("alert", { name: "Feedback" })).toContainText(
    "Complete each permission change or correct the configuration",
  );
  expect(writes).toEqual([]);

  const roleAssignment = { user: "alex", role: "analyst", enabled: true };
  const manifest = JSON.stringify({
    version: 1,
    operations: [{ kind: "role_assignment", ...roleAssignment }],
  });
  const dialog = page.getByRole("dialog", {
    name: "Apply these access changes?",
  });
  await editor.fill(manifest);
  await review.click();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  await expect(editor).toHaveValue(manifest);
  expect(writes).toEqual([]);

  const approved = { version: 1, operations: [{ roleAssignment }] };
  await review.click();
  const confirm = dialog.getByRole("button", { name: "Confirm" });
  await confirm.click();
  await expect(dialog.getByRole("alert")).toContainText(
    "The permission configuration could not be imported.",
    { timeout: 3_000 },
  );
  await expect(dialog).toBeVisible();
  expect(writes).toEqual([approved]);

  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(
    page.getByRole("status", { name: "Administration feedback" }),
  ).toHaveText("1 access changes applied.");
  expect(writes).toEqual([approved, approved]);
});

test("permission import settings change only after confirmation and refresh from the server", async ({
  page,
}) => {
  let enabled = true;
  await mockPermissionImport(page, () => enabled);
  const writes: unknown[] = [];
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("roleSyncConfigurations"))
      return route.fulfill({
        json: { data: { administration: configurationDirectory } },
      });
    if (!query.includes("setPermissionImport(")) return route.fallback();

    writes.push(variables.enabled);
    enabled = variables.enabled === true;
    return route.fulfill({
      json: { data: { administration: { setPermissionImport: true } } },
    });
  });

  await openPermissionImport(page);
  const allow = page.getByRole("checkbox", {
    name: "Allow permission imports",
  });
  await expect(allow).toBeChecked();
  await allow.click();
  const disable = page.getByRole("dialog", {
    name: "Turn off permission imports?",
  });
  await disable.getByRole("button", { name: "Cancel" }).click();
  await expect(allow).toBeChecked();
  expect(writes).toEqual([]);

  await allow.click();
  await disable.getByRole("button", { name: "Confirm" }).click();
  await expect(allow).not.toBeChecked();
  await expect(
    page.getByRole("status", { name: "Administration feedback" }),
  ).toContainText(
    "Permission import disabled. Existing access stays in place.",
  );

  await allow.click();
  const enable = page.getByRole("dialog", {
    name: "Allow permission imports?",
  });
  await enable.getByRole("button", { name: "Confirm" }).click();
  await expect(allow).toBeChecked();
  await expect(
    page.getByRole("status", { name: "Administration feedback" }),
  ).toContainText("Permission import enabled for your organization.");
  expect(writes).toEqual([false, true]);
});

test("Pengolo row actions, project editing and tool menus preserve their contracts", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  const options = page.getByRole("button", {
    name: "Options for project Operations",
    exact: true,
  });
  await expect(options).toHaveCSS("opacity", "1");
  await expect(options).toHaveCSS("pointer-events", "auto");
  await options.click();
  await page.getByRole("menuitem", { name: "Rename and permissions" }).click();
  await expect(
    page.getByRole("dialog", { name: "Edit project" }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Project name", exact: true }),
  ).toHaveValue("Operations");
  await page
    .getByRole("textbox", { name: "Project name", exact: true })
    .fill("Research operations");
  await page.getByRole("button", { name: "Save project", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Edit project" })).toBeHidden();
  await expect(page.locator(".p-project-title")).toContainText(
    "Research operations",
  );
  const row = page.locator(".p-chat-row").filter({ hasText: "Daily review" });
  await expect(
    row.getByRole("button", { name: "Daily review", exact: true }),
  ).toBeVisible();
  const remove = page.getByRole("button", {
    name: "Delete Daily review",
    exact: true,
  });
  await page.mouse.move(0, 0);
  await expect(remove).toHaveCSS("opacity", "0");
  await row.hover();
  await expect(remove).toHaveCSS("opacity", "1");
  await page.getByRole("button", { name: "Add files and tools" }).click();
  const specialist = page.getByRole("menuitem", { name: "Specialist teams" });
  await expect(specialist.locator("svg")).toHaveCount(1);
  const attach = page.getByRole("menuitem", {
    name: "Attach files",
    exact: true,
  });
  const first = await specialist.boundingBox();
  const second = await attach.boundingBox();
  expect(first && second && second.y >= first.y + first.height).toBe(true);
  await expect(
    page.getByRole("menuitem", { name: "Galadril Graph Context" }),
  ).toHaveCount(0);
});

test("workspace preserves search hierarchy, navigation alignment and composer layout", async ({
  page,
}, info) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  const search = page.locator('[data-tour="search"]');
  await expect(search).toBeVisible();
  expect(await readCssColors(search, "background-color")).not.toContain(
    await readThemeColor(search, "--ui-primary"),
  );
  await search.click();
  await expect(
    page.getByRole("dialog", { name: "Search Galadril", exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("dialog", { name: "Search Galadril", exact: true }),
  ).toBeHidden();
  const nav = page.getByRole("navigation", { name: "Pengolo workspace" });
  await expect(nav.getByRole("link", { name: "Scheduled" })).toBeVisible();
  const icons = await nav
    .locator("svg")
    .evaluateAll((elements) =>
      elements.map((element) => element.getBoundingClientRect().left),
    );
  expect(Math.max(...icons) - Math.min(...icons)).toBeLessThan(2);
  const prompt = page.getByRole("textbox", {
    name: "Message Pengolo",
    exact: true,
  });
  const composer = page.locator(".p-composer");
  const promptBox = await page.locator(".p-composer-entry").boundingBox();
  const composerBox = await composer.boundingBox();
  expect(
    promptBox && composerBox && promptBox.width > composerBox.width * 0.5,
  ).toBe(true);
  await expect(composer).not.toHaveClass(/expanded/);
  await prompt.fill("Review current operations");
  await expect(
    page.getByRole("button", { name: "Send message", exact: true }),
  ).toBeEnabled();
  await page.screenshot({
    path: info.outputPath("workspace-desktop.png"),
    fullPage: true,
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: info.outputPath("workspace-mobile.png"),
    fullPage: true,
    animations: "disabled",
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("administration schema mismatches explain the update required instead of suggesting retries", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.route("**/graphql", (route) =>
    graphQL(route.request().postDataJSON()).query.includes("accessGraph")
      ? route.fulfill({
          status: 400,
          json: {
            errors: [
              {
                message: 'Unknown field "displayName" on type "Role"',
                locations: [{ line: 1, column: 307 }],
              },
            ],
          },
        })
      : route.fallback(),
  );
  await page.goto("/settings/sso#permissions");
  await page.getByRole("button", { name: /Manage roles and people/ }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({
        hasText:
          "This page is incompatible with the administration service. Ask your administrator to complete the update, then reload this page.",
      })
      .first(),
  ).toBeVisible();
});

test("library explains an extraction credential failure and keeps the document available", async ({
  page,
}, info) => {
  await mockDashboard(page, [
    {
      id: "file-credential-fixture",
      ownerId: "ui-user",
      projectId: null,
      revision: 1,
      expiresAt: Date.now() + 86400000,
      data: {
        name: "Exam charter.pdf",
        status: "ready",
        mime: "application/pdf",
        size: 194560,
        indexing: { stage: "failed", percent: 95 },
        retrieval: {
          status: "ready",
          warnings: [
            "graph_extraction_unavailable",
            "graph_extraction_unauthorized",
          ],
        },
      },
    },
  ]);
  await page.goto("/pengolo");
  await page.getByRole("link", { name: "Library", exact: true }).click();
  const library = page.getByRole("region", {
    name: "File library",
    exact: true,
  });
  await expect(
    library.getByText("Exam charter.pdf", { exact: true }),
  ).toBeVisible();
  await expect(
    library.getByText(
      "The extraction service rejected its credentials. The document remains available, but some search features are incomplete. Ask your administrator to update the credentials, then retry indexing.",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(
    page.getByText("Publishing search index", { exact: false }),
  ).toHaveCount(0);
  await page.screenshot({
    path: info.outputPath("indexing-credentials-desktop.png"),
    fullPage: true,
  });
  await page
    .getByRole("button", { name: "Collapse Pengolo sidebar", exact: true })
    .click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    library.getByText("Exam charter.pdf", { exact: true }),
  ).toBeInViewport();
  await page.screenshot({
    path: info.outputPath("indexing-credentials-mobile.png"),
    fullPage: true,
    animations: "disabled",
  });
});

test("Studio serves Galadril amber in its shell and primary actions", async ({
  page,
}, info) => {
  await mockDashboard(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute(
    "data-ui-theme",
    "galadril",
  );
  const action = page.getByRole("link", { name: "Create a flow" });
  const shell = page.locator("[data-ui=shell-header]");
  const amberPrimary = await readThemeColor(action, "--ui-primary");
  const shellColor = await readThemeColor(shell, "--cds-background");
  await expect
    .poll(() => readCssColors(action, "background-color"))
    .toEqual([amberPrimary]);
  await expect
    .poll(() => readCssColors(action, "color"))
    .toEqual([await readThemeColor(action, "--ui-on-primary")]);
  const statusTokens = () =>
    Promise.all(
      (
        [
          "--ui-info",
          "--ui-success",
          "--ui-warning",
          "--ui-danger",
          "--ui-chart-color-1",
        ] as const
      ).map((token) => readThemeColor(action, token)),
    );
  const amberStatus = await statusTokens();
  expect(new Set(amberStatus).size).toBe(5);
  await page.evaluate(() => delete document.documentElement.dataset.uiTheme);
  const carbonPrimary = await readThemeColor(action, "--ui-primary");
  expect(carbonPrimary).not.toBe(amberPrimary);
  await expect
    .poll(() => readCssColors(action, "background-color"))
    .toEqual([carbonPrimary]);
  expect(await statusTokens()).toEqual(amberStatus);
  expect(await readThemeColor(shell, "--cds-background")).toBe(shellColor);
  expect(await readCssColors(shell, "background-color")).toEqual([shellColor]);
  await page.evaluate(
    () => (document.documentElement.dataset.uiTheme = "galadril"),
  );
  await action.focus();
  await expect(action).toBeFocused();
  await expect
    .poll(() => readCssColors(action, "border-top-color"))
    .toEqual([await readThemeColor(action, "--ui-focus")]);
  await action.hover();
  await expect
    .poll(() => readCssColors(action, "background-color"))
    .toEqual([await readThemeColor(action, "--ui-primary-hover")]);
  await page.mouse.move(0, 0);
  await action.blur();
  const desktopA11y = await new AxeBuilder({ page })
    .include("main")
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(desktopA11y.violations).toEqual([]);
  await page.screenshot({
    path: info.outputPath("studio-amber-home-desktop.png"),
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(action).toBeVisible();
  expect(
    await page
      .getByRole("main")
      .evaluate((element) => element.scrollWidth <= element.clientWidth),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("studio-amber-home-mobile.png"),
  });
});

test("a new Pengolo project uses the theme while existing projects keep their colors", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  await page.evaluate(() => {
    document.documentElement.style.setProperty(
      "--ui-project-default-color",
      "#005d5d",
    );
  });
  await page.getByRole("button", { name: "Projects", exact: true }).hover();
  await page
    .getByRole("button", { name: "Create project", exact: true })
    .click({ timeout: 5000 });
  const create = page.getByRole("dialog", { name: "Create project" });
  await create
    .getByRole("button", { name: "Customize project appearance" })
    .click();
  const input = (dialog: typeof create) =>
    dialog.locator('input[aria-label="Project color"]');
  await expect(input(create)).toHaveValue("#005d5d");
  await create.getByRole("button", { name: "Cancel", exact: true }).click();

  await page
    .getByRole("button", {
      name: "Options for project Operations",
      exact: true,
    })
    .click();
  await page.getByRole("menuitem", { name: "Rename and permissions" }).click();
  const edit = page.getByRole("dialog", { name: "Edit project" });
  await edit
    .getByRole("button", { name: "Customize project appearance" })
    .click();
  await expect(input(edit)).toHaveValue("#d97706");
});

test("Studio serves IBM Plex Sans and Mono to the browser", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  const loaded = await page.evaluate(async () =>
    Promise.all(
      ["Sans", "Mono"].map(async (face) => {
        const fonts = await document.fonts.load(
          `14px 'IBM Plex ${face}'`,
          "Galadril",
        );
        return fonts.some((font) => font.status === "loaded");
      }),
    ),
  );
  expect(loaded).toEqual([true, true]);
});

test("Dashboard Builder keeps its widgets editable on mobile and preserves their exported layout", async ({
  page,
}, info) => {
  await mockDashboard(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/builder");
  const indicator = page.getByRole("group", {
    name: "New Indicator",
    exact: true,
  });
  await indicator.getByRole("button", { name: "Edit", exact: true }).click();
  const config = page.getByRole("dialog", { name: "Configure: Card" });
  await expect(config).toBeVisible();
  const widgetModal = page.locator("cds-modal[open]");
  const title = widgetModal.getByRole("textbox", {
    name: "Title",
    exact: true,
  });
  await expect(title).toBeFocused();
  await title.fill("Processed events");
  await widgetModal
    .getByRole("textbox", { name: "Value", exact: true })
    .fill("128,402");
  await widgetModal
    .getByRole("textbox", { name: "Trend (%)", exact: true })
    .fill("+12.8");
  await title.press("Enter");
  await expect(config).toBeHidden();
  const metric = page.getByRole("group", {
    name: "Processed events",
    exact: true,
  });
  await expect(metric.getByText("128,402", { exact: true })).toBeVisible();
  await expect(metric.getByText("+12.8%", { exact: true })).toBeVisible();

  const addWidget = page.getByRole("button", {
    name: "Add a widget",
    exact: true,
  });
  for (const [option, widget, message] of [
    ["Alerts List", "New Alerts", "No alerts to display."],
    ["Objects List", "New Objects", "No objects to display."],
  ] as const) {
    await addWidget.click();
    await page.getByRole("menuitem", { name: option, exact: true }).click();
    await expect(
      page.getByRole("group", { name: widget, exact: true }).getByText(message),
    ).toBeVisible();
  }
  const exportDashboard = async () => {
    const pending = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "Save Dashboard", exact: true })
      .click();
    return parseObject(await readFile(await (await pending).path(), "utf8"));
  };
  const desktopExport = await exportDashboard();
  expect(desktopExport).toMatchObject({
    layout: expect.arrayContaining([
      expect.objectContaining({
        type: "Card",
        config: {
          title: "Processed events",
          value: "128,402",
          trend: "+12.8",
          iconRef: "ChartBarIcon",
        },
      }),
    ]),
  });
  await page.screenshot({
    path: info.outputPath("studio-builder-widgets-desktop.png"),
    fullPage: true,
  });

  await page.setViewportSize({ width: 390, height: 844 });
  const canvas = page.getByRole("region", { name: "Dashboard canvas" });
  const objects = page.getByRole("group", { name: "New Objects", exact: true });
  await expect
    .poll(async () => {
      const [metricBounds, objectBounds, canvasBounds] = await Promise.all([
        metric.boundingBox(),
        objects.boundingBox(),
        canvas.boundingBox(),
      ]);
      if (!metricBounds || !objectBounds || !canvasBounds) return null;

      return {
        aligned:
          Math.abs(metricBounds.x - objectBounds.x) < 1 &&
          Math.abs(metricBounds.width - objectBounds.width) < 1,
        fullWidth: metricBounds.width > canvasBounds.width * 0.85,
        stacked: metricBounds.y + metricBounds.height <= objectBounds.y,
        fits: await canvas.evaluate(
          (element) => element.scrollWidth <= element.clientWidth,
        ),
      };
    })
    .toEqual({ aligned: true, fullWidth: true, stacked: true, fits: true });
  const editObjects = objects.getByRole("button", {
    name: "Edit",
    exact: true,
  });
  await editObjects.press("Enter");
  const objectsConfig = page.getByRole("dialog", {
    name: "Configure: Objects",
  });
  await expect(objectsConfig).toBeVisible();
  const objectsTitle = widgetModal.getByRole("textbox", {
    name: "Component Title",
  });
  await expect(objectsTitle).toBeFocused();
  await expect(objectsTitle).toHaveValue("New Objects");
  await page.keyboard.press("Escape");
  await expect(objectsConfig).toBeHidden();
  await expect(editObjects).toBeFocused();
  expect(await exportDashboard()).toEqual(desktopExport);
  await page.screenshot({
    path: info.outputPath("studio-builder-widgets-mobile.png"),
    fullPage: true,
  });
});

test("the Dashboard Builder toolbar moves widgets on the desktop grid", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/builder");
  const metric = page.getByRole("group", {
    name: "New Indicator",
    exact: true,
  });
  const handle = metric.locator(".builder-widget__handle");
  await expect(handle).toBeVisible();
  const initial = await metric.boundingBox();
  const grab = await handle.boundingBox();
  if (!initial || !grab) throw new Error("Missing dashboard drag handle");
  const x = grab.x + grab.width / 2;
  const y = grab.y + grab.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + initial.width / 2, y, { steps: 6 });
  await page.mouse.up();
  await expect
    .poll(async () => (await metric.boundingBox())?.x ?? 0)
    .toBeGreaterThan(initial.x);
});

test("Dashboard Builder renders its map on a named Carbon layer", async ({
  page,
}, info) => {
  await mockDashboard(page);
  await page.goto("/builder");
  const addWidget = page.getByRole("button", { name: "Add a widget" });
  await expect(addWidget).toBeVisible();
  await addWidget.click();
  const mapWidget = page.getByRole("menuitem", {
    name: "World Map",
    exact: true,
  });
  await expect(mapWidget).toBeVisible();
  await mapWidget.click();
  const map = page.getByRole("region", { name: "Global Supply Chain" });
  await expect(map.locator("canvas").first()).toBeVisible();
  await expect(map.getByText("Click a country to drill down")).toHaveCount(0);
  await expect(map.getByRole("status")).toHaveCount(0);
  await expect(map).toBeInViewport();
  await expect
    .poll(() => readCssColors(map, "background-color"))
    .toEqual([await readThemeColor(map, "--ui-layer")]);
  await map.screenshot({
    path: info.outputPath("studio-builder-carbon-map.png"),
  });
});

const chatFixtureId = "a".repeat(32);
function chatFixture(modelAlias = "small", generation: string | null = null) {
  return {
    id: chatFixtureId,
    ownerId: "ui-user",
    projectId: null,
    revision: 1,
    updatedAt: 1,
    data: {
      title: "Saved conversation",
      pinned: false,
      activeGeneration: generation,
      generationContext: {
        modelAlias,
        graphContext: null,
        webSearch: false,
        agentIds: [],
      },
      messages: {
        items: [
          {
            id: "message-fixture",
            role: "assistant",
            text: "Choose your answer below.",
            status: "completed",
            evidence: [],
          },
        ],
        after: null,
      },
    },
  };
}

const deliveryChart = {
  type: "bar",
  title: "Workspace deliveries",
  labels: ["Monday", "Tuesday"],
  series: [{ name: "Deliveries", values: [0, 12] }],
} satisfies ChartSpec;

const chartChat = (charts: readonly ChartSpec[] = [deliveryChart]) => {
  const chat = chatFixture("fixture");
  const message = {
    ...chat.data.messages.items[0],
    text: charts
      .map(
        (chart) =>
          "\x60\x60\x60chart\n" + JSON.stringify(chart) + "\n\x60\x60\x60",
      )
      .join("\n\n"),
  };
  return {
    ...chat,
    data: { ...chat.data, messages: { items: [message], after: null } },
  };
};

test("Measure the production CSS loaded by Studio pages", async ({
  page,
}, info) => {
  test.skip(
    process.env.GALADRIL_UI_TEST_DEV === "1",
    "requires production CSS assets",
  );
  const chat = chartChat();
  await mockDashboard(page, [], { activeChat: chat, pengoloChat: chat });
  const measure = async (label: string) => {
    const snapshot = await page.evaluate(() => ({
      urls: [
        ...new Set(
          performance
            .getEntriesByType("resource")
            .map(({ name }) => name)
            .filter((url) => new URL(url).pathname.endsWith(".css")),
        ),
      ],
      linked: Array.from(document.styleSheets, (sheet) => sheet.href),
      scripts: [
        ...new Set(
          performance
            .getEntriesByType("resource")
            .map(({ name }) => new URL(name))
            .filter(
              ({ origin, pathname }) =>
                origin === location.origin && /\.m?js$/.test(pathname),
            )
            .map(({ href }) => href),
        ),
      ],
      inlineCss: Array.from(
        document.querySelectorAll("style"),
        (style) => style.textContent,
      ).join("\n"),
    }));
    const assets = await Promise.all(
      snapshot.urls.map(async (url) => {
        const response = await page.request.get(url);
        expect(response.ok()).toBe(true);
        const body = await response.body();
        const content = body.toString("utf8");
        return {
          asset: new URL(url).pathname,
          raw: body.byteLength,
          gzip: gzipSync(body).byteLength,
          carbonCore: content.includes(".cds--btn"),
          carbonCharts: content.includes(".cds--chart-holder"),
          tailwind: content.includes("--tw-translate-x"),
          stylesheet: snapshot.linked.includes(url),
        };
      }),
    );
    const scripts = await Promise.all(
      snapshot.scripts.map(async (url) => {
        const response = await page.request.get(url);
        expect(response.ok()).toBe(true);
        const body = await response.body();
        return {
          asset: new URL(url).pathname,
          raw: body.byteLength,
          gzip: gzipSync(body).byteLength,
        };
      }),
    );
    return {
      label,
      assets,
      scripts,
      inlineRaw: Buffer.byteLength(snapshot.inlineCss),
    };
  };

  const pages = [];
  for (const [label, url, title] of [
    ["Home", "/", "Get started with Galadril"],
    ["Registry", "/ontology", "Ontologies"],
    ["Pipelines", "/pipeline", "Pipelines"],
    ["Builder", "/builder", "Dashboard builder"],
  ] as const) {
    await page.goto(url);
    await expect(
      page.getByRole("heading", { name: title, level: 1 }),
    ).toBeVisible();
    pages.push(await measure(label));
  }
  await page.getByRole("button", { name: "Add a widget" }).click();
  await page.getByRole("menuitem", { name: "Line Chart", exact: true }).click();
  await expect(
    page.getByText("No data to display.", { exact: true }),
  ).toBeVisible();
  pages.push(await measure("Builder with a chart"));
  await page.getByRole("button", { name: "Add a widget" }).click();
  await page.getByRole("menuitem", { name: "World Map", exact: true }).click();
  await expect(
    page
      .getByRole("region", { name: "Global Supply Chain" })
      .locator("canvas")
      .first(),
  ).toBeVisible();
  pages.push(await measure("Builder with a chart and map"));

  await page.goto("/pengolo/" + chatFixtureId);
  const figure = page.getByRole("figure", { name: deliveryChart.title });
  await expect(
    figure.getByRole("img", { name: deliveryChart.title }),
  ).toBeVisible();
  pages.push(await measure("Pengolo with a chart"));
  await writeFile(
    info.outputPath("studio-production-css.json"),
    JSON.stringify(pages, null, 2),
  );
});

const questionFixture = {
  type: "question",
  id: "question-fixture",
  questions: [
    {
      header: "Sources",
      question: "Quel tableau souhaitez-vous ?",
      multi_select: false,
      options: [
        {
          label: "Comparatif des options",
          description: "Comparer les avantages et les contraintes.",
        },
        {
          label: "Chronologie détaillée",
          description: "Présenter les dates et les étapes.",
        },
      ],
    },
  ],
};

test("Pengolo charts use the live categorical palette and retain exact values and exports", async ({
  page,
}) => {
  const withChart = chartChat();
  await mockDashboard(page, [], {
    activeChat: withChart,
    pengoloChat: withChart,
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const figure = page.getByRole("figure", { name: deliveryChart.title });
  const graph = figure.getByRole("img", { name: deliveryChart.title });
  const marks = graph.locator("rect, path");
  await expect(graph).toBeVisible();
  const firstColor = await readThemeColor(graph, "--ui-chart-color-1");
  await expect.poll(() => readCssColors(marks, "fill")).toContain(firstColor);
  await page.evaluate(() => {
    document.documentElement.dataset.uiTheme = "galadril";
  });
  expect(await readThemeColor(graph, "--ui-chart-color-1")).toBe(firstColor);
  await expect.poll(() => readCssColors(marks, "fill")).toContain(firstColor);
  const secondColor = await readThemeColor(graph, "--ui-chart-color-2");
  expect(secondColor).not.toBe(firstColor);
  await page.evaluate(() => {
    document.documentElement.style.setProperty(
      "--ui-chart-color-1",
      "var(--ui-chart-color-2)",
    );
  });
  await expect.poll(() => readCssColors(marks, "fill")).toContain(secondColor);
  await expect
    .poll(() => readCssColors(marks, "fill"))
    .not.toContain(firstColor);

  const png = page.waitForEvent("download");
  await figure.getByRole("button", { name: "Download image" }).click();
  const image = await png;
  expect(image.suggestedFilename()).toBe("pengolo-chart.png");
  expect(
    (await readFile(await image.path())).subarray(0, 8).toString("hex"),
  ).toBe("89504e470d0a1a0a");
  await figure.getByRole("button", { name: "View as table" }).click();
  await expect(
    figure.getByRole("cell", { name: "0", exact: true }),
  ).toBeVisible();
  await expect(
    figure.getByRole("cell", { name: "12", exact: true }),
  ).toBeVisible();
  await expect(
    figure.getByRole("button", { name: "Download image" }),
  ).toBeDisabled();
  const spreadsheet = page.waitForEvent("download");
  await figure.getByRole("button", { name: "Download Excel" }).click();
  expect((await spreadsheet).suggestedFilename()).toBe("pengolo-chart.xlsx");

  await page.setViewportSize({ width: 390, height: 844 });
  await figure.getByRole("button", { name: "View chart" }).click();
  await expect(graph).toBeVisible();
  expect(
    await figure.evaluate(
      (element) => element.scrollWidth <= element.clientWidth,
    ),
  ).toBe(true);
});

test("Pengolo renders Carbon line, pie and donut charts and keeps multi-series pie charts available", async ({
  page,
}) => {
  const charts: ChartSpec[] = [
    { ...deliveryChart, title: "Daily trend", type: "line" },
    { ...deliveryChart, title: "Delivery share", type: "pie" },
    { ...deliveryChart, title: "Delivery shares by day", type: "donut" },
    {
      ...deliveryChart,
      title: "Multiple distributions",
      type: "pie",
      series: [...deliveryChart.series, { name: "Requests", values: [9, 2] }],
    },
  ];
  const chat = chartChat(charts);
  await mockDashboard(page, [], { activeChat: chat, pengoloChat: chat });
  await page.goto("/pengolo/" + chatFixtureId);
  for (const name of [
    "Daily trend",
    "Delivery share",
    "Delivery shares by day",
  ]) {
    const figure = page.getByRole("figure", { name, exact: true });
    await expect(figure.getByRole("img", { name, exact: true })).toBeVisible();
    await expect(
      figure.getByRole("button", { name: "Download image" }),
    ).toBeEnabled();
  }
  const combined = page.getByRole("figure", { name: "Multiple distributions" });
  await expect(combined.locator("canvas").first()).toBeVisible();
  await combined.getByRole("button", { name: "View as table" }).click();
  await expect(
    combined.getByRole("columnheader", { name: "Requests" }),
  ).toBeVisible();
  await expect(
    combined.getByRole("cell", { name: "9", exact: true }),
  ).toBeVisible();
});

test("Pengolo interleaves collapsed checks with a readable timeline and risk table", async ({
  page,
}, info) => {
  const chat = chatFixture("fixture");
  const intro = "What the document establishes.\n\n";
  const fence = (kind: string, body: unknown) =>
    "\x60\x60\x60" + kind + "\n" + JSON.stringify(body) + "\n\x60\x60\x60\n\n";
  const message = {
    ...chat.data.messages.items[0],
    text:
      intro +
      fence("timeline", {
        title: "Sample project chronology",
        items: [
          {
            label: "10 March",
            detail: "Delivery recorded in the sample report",
            source: "Sample report, p. 3",
          },
        ],
      }) +
      fence("risk", {
        title: "Provisional assessment",
        items: [
          {
            label: "Handover",
            detail: "Sign-off remains unconfirmed",
            level: "serious",
          },
        ],
      }) +
      fence("reasoning", {
        title: "From rule to consequence",
        items: [{ label: "Rule", detail: "Check the applicable version" }],
        outcomes: [
          { label: "If verified", detail: "Assess the effect" },
          { label: "If disputed", detail: "Obtain the original exhibit" },
        ],
      }) +
      "![Tracking](https://tracker.invalid/private-value)",
    toolCheckpoints: [{ offset: intro.length, operation: "web" }],
  };
  await mockDashboard(page, [], {
    activeChat: {
      ...chat,
      data: { ...chat.data, messages: { items: [message], after: null } },
    },
    pengoloChat: {
      ...chat,
      data: { ...chat.data, messages: { items: [message], after: null } },
    },
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const response = page.getByRole("article", { name: "Pengolo response" });
  const checks = response.locator("details.p-thinking");
  await expect(checks.locator("summary")).toHaveCSS("list-style-type", "none");
  await expect(checks).not.toHaveAttribute("open");
  await expect(response.getByText("Web search", { exact: true })).toBeHidden();
  await checks.getByText("Reasoning", { exact: true }).click();
  await expect(checks.getByText("Web search", { exact: true })).toBeVisible();
  await expect(response.getByRole("table")).toContainText("Serious");
  await expect(response.getByText("Sample report, p. 3")).toBeVisible();
  await expect(
    response.getByRole("list", { name: "Possible consequences" }),
  ).toContainText("If disputed");
  await expect(response.locator("img")).toHaveCount(0);
  await checks.getByText("Reasoning", { exact: true }).click();
  await response.screenshot({
    path: info.outputPath("progressive-response-desktop.png"),
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(response.getByRole("table")).toBeVisible();
  await response.screenshot({
    path: info.outputPath("progressive-response-mobile.png"),
    animations: "disabled",
  });
});

test("Pengolo keeps removable web search inside the prompt row", async ({
  page,
}, info) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  const prompt = page.getByRole("textbox", {
    name: "Message Pengolo",
    exact: true,
  });
  const enable = async () => {
    await page.getByRole("button", { name: "Add files and tools" }).click();
    await page.getByRole("menuitem", { name: "Web search" }).click();
  };
  await enable();
  const remove = page.getByRole("button", {
    name: "Disable web search",
    exact: true,
  });
  const row = page.locator(".p-composer-input");
  await expect(row.getByRole("textbox")).toBeVisible();
  await expect(
    row.getByRole("button", { name: "Disable web search" }),
  ).toBeVisible();
  await expect(remove.locator(".p-tool-remove")).toHaveCSS("opacity", "0");
  await remove.hover();
  await expect(remove.locator(".p-tool-remove")).toHaveCSS("opacity", "1");
  await prompt.fill("Compare public sources");
  await prompt.press("ControlOrMeta+A");
  await prompt.press("ArrowLeft");
  await prompt.press("Backspace");
  await expect(remove).toHaveCount(0);
  await expect(prompt).toHaveText("Compare public sources");
  await enable();
  await prompt.press("ControlOrMeta+A");
  await prompt.press("ArrowLeft");
  await prompt.press("Delete");
  await expect(remove).toHaveCount(0);
  await expect(prompt).toHaveText("Compare public sources");
  await enable();
  await page.mouse.move(0, 0);
  await page.locator(".p-composer").screenshot({
    path: info.outputPath("inline-web-desktop.png"),
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(remove).toBeInViewport();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.locator(".p-composer").screenshot({
    path: info.outputPath("inline-web-mobile.png"),
    animations: "disabled",
  });
  await remove.click();
  await expect(remove).toHaveCount(0);
  await expect(
    page.getByText("Connected to your Galadril workspace", { exact: true }),
  ).toHaveCount(0);
});

test("Pengolo aligns short prompts with a combined model menu and expands long prompts", async ({
  page,
}, info) => {
  await mockDashboard(page, [], {
    pengoloModels: {
      defaultModel: "gpt-6.1-sol",
      models: [
        {
          alias: "gpt-6.1-sol",
          model: "gpt-6.1-sol",
          provider: "openai",
          reasoningEfforts: ["medium"],
        },
        {
          alias: "gpt-6-astra",
          model: "gpt-6-astra",
          provider: "openai",
          reasoningEfforts: ["medium"],
        },
      ],
    },
  });
  await page.goto("/pengolo");
  const prompt = page.getByRole("textbox", {
    name: "Message Pengolo",
    exact: true,
  });
  const model = page.getByRole("button", { name: "Model", exact: true });
  await prompt.fill("Compare public sources");
  await expect(model).toBeVisible();
  await expect(prompt).toBeEditable();
  const promptBox = await prompt.boundingBox();
  const modelBox = await model.boundingBox();
  expect(promptBox && modelBox).toBeTruthy();
  expect(
    Math.abs(
      required(promptBox).y +
        required(promptBox).height / 2 -
        (required(modelBox).y + required(modelBox).height / 2),
    ),
  ).toBeLessThan(3);
  await expect(
    page.locator(".p-composer").getByText("Medium", { exact: true }),
  ).toHaveCount(0);
  await model.click();
  await expect(
    page.getByRole("menuitem", { name: "Deep investigation", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("menuitem", { name: /Thinking effort/ }),
  ).toBeDisabled();
  await expect(
    page.getByRole("menuitem", { name: /Thinking effort/ }),
  ).toContainText("Medium");
  await page.getByRole("menu").screenshot({
    path: info.outputPath("model-menu-desktop.png"),
    animations: "disabled",
  });
  await page
    .getByRole("menuitem", { name: "GPT-6 Astra", exact: true })
    .click();
  await expect(model).toContainText("GPT-6 Astra");
  await page.locator(".p-composer").screenshot({
    path: info.outputPath("single-row-composer.png"),
    animations: "disabled",
  });
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Web search" }).click();
  await prompt.fill(
    "Compare the available public sources and explain the uncertain points. ".repeat(
      20,
    ),
  );
  await expect(page.locator(".p-composer")).toHaveClass(/expanded/);
  const rowWidth = required(
    await page.locator(".p-composer-input").boundingBox(),
  ).width;
  await prompt.evaluate((element) => {
    element.scrollTop = 0;
    element.dispatchEvent(new Event("scroll"));
  });
  expect(required(await prompt.boundingBox()).width).toBeGreaterThan(
    rowWidth * 0.9,
  );
  const lines = await prompt.evaluate((element) =>
    Array.from(element.getClientRects(), (rect) => ({
      x: rect.x,
      width: rect.width,
    })),
  );
  const toolLine = await page.locator(".p-tool-label").evaluate((element) => {
    const text = Array.from(element.childNodes).find(
      (node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim(),
    );
    if (!text) throw new Error("Missing tool label");
    const range = document.createRange();
    range.selectNode(text);
    return range.getBoundingClientRect().y;
  });
  const promptLine = await prompt.evaluate((element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    return range.getClientRects()[0]?.y;
  });
  expect(promptLine).toBeDefined();
  expect(Math.abs(toolLine - required(promptLine))).toBeLessThan(2);
  expect(lines.length).toBeGreaterThan(1);
  expect(required(lines[1]).x).toBeLessThan(required(lines[0]).x);
  await expect
    .poll(async () => (await prompt.boundingBox())?.height ?? 0)
    .toBeGreaterThan(required(promptBox).height);
  expect((await model.boundingBox())?.y ?? 0).toBeGreaterThan(
    (await prompt.boundingBox())?.y ?? Infinity,
  );
  await page.locator(".p-composer-entry").evaluate((element) => {
    element.scrollTop = 0;
  });
  await page.locator(".p-composer").screenshot({
    path: info.outputPath("expanded-composer-desktop.png"),
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.locator(".p-composer").screenshot({
    path: info.outputPath("expanded-composer-mobile.png"),
    animations: "disabled",
  });
});

test("Pengolo attaches a library document by clicking its compact row", async ({
  page,
}, info) => {
  const file = {
    id: "d".repeat(32),
    ownerId: "ui-user",
    projectId: null,
    revision: 1,
    data: {
      name: "Public report.pdf",
      mime: "application/pdf",
      size: 2048,
      status: "ready",
      indexing: { stage: "completed" },
    },
  };
  await mockDashboard(page, [file], {
    pengoloDownload: {
      name: file.data.name,
      mime: file.data.mime,
      size: file.data.size,
      url: "/fixture-file",
    },
  });
  await page.route("**/fixture-file*", (route) =>
    route.fulfill({
      contentType: "application/pdf",
      body: Buffer.from(
        "JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCAzMDAgMTgwXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA1IDAgUiA+PiA+PiAvQ29udGVudHMgNCAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL0xlbmd0aCA1NSA+PgpzdHJlYW0KQlQgL0YxIDE2IFRmIDM1IDEwMCBUZCAoUHVibGljIHJlcG9ydCAtIHByZXZpZXcpIFRqIEVUCmVuZHN0cmVhbQplbmRvYmoKNSAwIG9iago8PCAvVHlwZSAvRm9udCAvU3VidHlwZSAvVHlwZTEgL0Jhc2VGb250IC9IZWx2ZXRpY2EgPj4KZW5kb2JqCnhyZWYKMCA2CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAwOSAwMDAwMCBuIAowMDAwMDAwMDU4IDAwMDAwIG4gCjAwMDAwMDAxMTUgMDAwMDAgbiAKMDAwMDAwMDI0MSAwMDAwMCBuIAowMDAwMDAwMzQ1IDAwMDAwIG4gCnRyYWlsZXIKPDwgL1NpemUgNiAvUm9vdCAxIDAgUiA+PgpzdGFydHhyZWYKNDE1CiUlRU9GCg==",
        "base64",
      ),
    }),
  );
  await page.goto("/pengolo");
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Choose from library" }).click();
  const dialog = page.getByRole("dialog", { name: "Attach from library" });
  await expect(dialog.getByText("Search options", { exact: true })).toHaveCount(
    0,
  );
  await expect(dialog.getByText(/Your personal library/)).toHaveCount(0);
  await expect(
    dialog.getByText("Document indexed", { exact: true }),
  ).toHaveCount(0);
  await expect(
    dialog.getByRole("button", { name: "Attach", exact: true }),
  ).toHaveCount(0);
  await dialog.screenshot({
    path: info.outputPath("compact-library-desktop.png"),
    animations: "disabled",
  });
  await dialog
    .getByRole("button", { name: "Public report.pdf", exact: true })
    .click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".p-composer .p-file-chips")).toContainText(
    "Public report.pdf",
  );
  const chip = page
    .locator(".p-composer .p-file-chips")
    .getByRole("button", { name: "Public report.pdf", exact: true });
  await chip.click();
  const preview = page.getByRole("dialog", {
    name: "Public report.pdf",
    exact: true,
  });
  await expect(preview).toBeVisible();
  await expect(preview.locator("iframe")).toBeVisible();
  await preview.screenshot({
    path: info.outputPath("selected-file-preview.png"),
    animations: "disabled",
  });
  await preview
    .getByRole("button", { name: "Close dialog", exact: true })
    .click();
  await expect(chip).toBeVisible();
});

test("Pengolo folds live tasks into Thinking without hiding questions", async ({
  page,
}) => {
  const task = {
    type: "plan",
    operation: "upsert",
    task: {
      id: "check",
      content: "Check public sources",
      active_form: "Checking public sources",
      status: "in_progress",
    },
  };
  const chat = chatFixture("fixture", "run-fixture");
  const runningChat = {
    ...chat,
    data: {
      ...chat.data,
      messages: {
        ...chat.data.messages,
        items: chat.data.messages.items.map((message) => ({
          ...message,
          toolCheckpoints: [{ offset: 0, operation: "web" }],
        })),
      },
    },
  };
  await mockDashboard(page, [], {
    activeChat: runningChat,
    pengoloChat: runningChat,
    pengoloStream: {
      generationId: "run-fixture",
      status: "running",
      canAnswer: true,
      message: null,
      chatRevision: null,
      chatUpdatedAt: null,
      events: [
        { sequence: 1, kind: "tool", content: "web" },
        { sequence: 2, kind: "activity", content: JSON.stringify(task) },
        {
          sequence: 3,
          kind: "activity",
          content: JSON.stringify(questionFixture),
        },
      ],
    },
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const web = page.getByRole("button", {
    name: "Disable web search",
    exact: true,
  });
  await expect(web).toBeDisabled();
  await web.hover({ force: true });
  await expect(web.locator(".p-tool-globe")).toHaveCSS("opacity", "1");
  await expect(web.locator(".p-tool-remove")).toHaveCSS("opacity", "0");
  const thinking = page.locator(".p-agent-activity details.p-thinking");
  await expect(thinking).not.toHaveAttribute("open");
  await expect(
    page.getByText("Checking public sources", { exact: true }),
  ).toBeHidden();
  await expect(
    page.getByRole("region", {
      name: "Question question-fixture",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page
      .locator(".p-message.assistant")
      .last()
      .getByText("Reasoning", { exact: true }),
  ).toHaveCount(0);
  const heading = thinking.locator("summary").first();
  const dots = await heading.locator(".p-agent-typing").boundingBox();
  const label = await heading.locator("span").last().boundingBox();
  expect(
    Math.abs(
      required(dots).y +
        required(dots).height / 2 -
        required(label).y -
        required(label).height / 2,
    ),
  ).toBeLessThan(2);
  await thinking.getByText("Thinking", { exact: true }).click();
  await expect(
    thinking.getByText("Checking public sources", { exact: true }),
  ).toBeVisible();
});

test("Pengolo selects a plugin team and explains its specialists without selecting them individually", async ({
  page,
}, info) => {
  const roles = [
    {
      pluginId: "law",
      name: "Facts and exhibits",
      skill: "law.skill.faits",
      mission: "Build a chronology from the available exhibits.",
    },
    {
      pluginId: "law",
      name: "Case law research",
      skill: "law.skill.jurisprudence",
      mission: "Find and verify relevant public decisions.",
    },
    {
      pluginId: "utils",
      name: "Email correspondence",
      skill: "utils.skill.email",
      mission: "Summarize conversations and prepare replies for review.",
    },
  ];
  await mockDashboard(page, [], {
    pengoloProjects: [
      {
        id: "legal-project",
        ownerId: "ui-user",
        revision: 1,
        data: {
          name: "Case",
          icon: "folder",
          color: "#d97706",
          shared: false,
          roles: [],
          contextMode: "project",
          executionContext: "law.administratif",
        },
      },
    ],
    pengoloAgents: roles.map((role, index) => ({
      id: String(index).repeat(32),
      ownerId: "",
      projectId: null,
      revision: 1,
      data: { ...role, skillIds: [role.skill], readOnly: true },
    })),
    scribeCapabilities: {
      capabilities: roles.map((role) => ({
        id: role.skill,
        pluginId: role.pluginId,
        kind: "SKILL",
        execution: "REGISTERED",
        name: role.name,
        description: role.mission,
        executionProfile: {
          requiresContext: role.pluginId === "law" ? "law.administratif" : null,
          isolation: "standard",
          contexts:
            role.pluginId === "law"
              ? [
                  {
                    id: "law.administratif",
                    name: "Contentieux administratif",
                    aliases: ["administratif"],
                    privacy: "pseudonymized",
                  },
                ]
              : [],
        },
        compatibility: { allowedModels: [], requires: [] },
      })),
    },
  });
  await page.goto("/pengolo");
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Specialist teams" }).click();
  const dialog = page.getByRole("dialog", {
    name: "Specialist teams",
    exact: true,
  });
  await expect(
    dialog.getByRole("button", {
      name: "Your custom specialists",
      exact: true,
    }),
  ).toHaveCount(0);
  const law = dialog.getByRole("region", {
    name: "Law — Contentieux administratif",
    exact: true,
  });
  const identityIcon = law.locator("button svg").first();
  await expect
    .poll(() => readCssColors(identityIcon, "color"))
    .toEqual([await readThemeColor(identityIcon, "--ui-success")]);
  await expect(law.getByRole("checkbox")).toHaveCount(0);
  const choose = law.getByRole("button", {
    name: "Law — Contentieux administratif",
    exact: true,
  });
  await expect(choose).toBeDisabled();
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await page.goto("/pengolo?project=legal-project");
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Specialist teams" }).click();
  await expect(choose).toBeEnabled();
  await choose.click();
  await expect(choose).toHaveAttribute("aria-pressed", "true");
  await choose.hover();
  await expect(choose).toHaveCSS(
    "background-color",
    await law.evaluate((element) => getComputedStyle(element).backgroundColor),
  );
  await choose.click();
  await expect(choose).toHaveAttribute("aria-pressed", "false");
  await choose.focus();
  await page.keyboard.press("Space");
  await expect(choose).toHaveAttribute("aria-pressed", "true");
  await expect(
    law.getByRole("button", { name: /Use this team|Remove team/ }),
  ).toHaveCount(0);
  await expect(
    law.getByText("Facts and exhibits", { exact: true }),
  ).toBeHidden();
  await law.getByText("View 2 specialists", { exact: true }).click();
  await expect(
    law.getByText("Facts and exhibits", { exact: true }),
  ).toBeVisible();
  await expect(
    dialog.getByText("Email & correspondence", { exact: true }),
  ).toHaveCount(0);
  await dialog.screenshot({
    path: info.outputPath("specialist-teams-desktop.png"),
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await dialog.screenshot({
    path: info.outputPath("specialist-teams-mobile.png"),
    animations: "disabled",
  });
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(page.locator(".p-composer")).toContainText(
    "Law — Contentieux administratif",
  );
});

test("Pengolo keeps a saved chat readable when its teams cannot be restored", async ({
  page,
}) => {
  const chat = chatFixture("fixture");
  const saved = {
    ...chat,
    data: {
      ...chat.data,
      generationContext: {
        ...chat.data.generationContext,
        agentIds: ["old-team"],
      },
    },
  };
  await mockDashboard(page, [], { activeChat: saved, pengoloChat: saved });
  await page.route("**/graphql", (route) =>
    graphQL(route.request().postDataJSON()).query.includes("query Agents")
      ? route.fulfill({ json: { errors: [{ message: "Unavailable" }] } })
      : route.fallback(),
  );
  await page.goto("/pengolo/" + chatFixtureId);
  await expect(
    page.getByRole("article", { name: "Pengolo response" }),
  ).toContainText("Choose your answer below.");
  await expect(page.getByRole("alert")).toContainText(
    "Your teams could not be restored",
  );
  await expect(
    page.getByRole("textbox", { name: "Message Pengolo", exact: true }),
  ).toBeEnabled();
});

test("Pengolo keeps the project and conversation mode visible and returns to the latest response", async ({
  page,
  context,
}, info) => {
  const chat = chatFixture("fixture");
  const projectId = "c".repeat(32);
  const projectChat = { ...chat, projectId };
  chat.data.messages.items = Array.from({ length: 10 }, (_, index) => ({
    id: `response-${index}`,
    role: "assistant",
    status: "completed",
    evidence: [],
    text: `Response ${index}\n\n${"Verified evidence. ".repeat(60)}`,
  }));
  await mockDashboard(page, [], {
    activeChat: projectChat,
    pengoloChat: projectChat,
    pengoloProjects: [
      {
        id: projectId,
        ownerId: "ui-user",
        projectId: null,
        revision: 1,
        updatedAt: 1,
        data: {
          name: "Administrative litigation",
          icon: "folder",
          color: "#92400e",
        },
      },
    ],
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const header = page.locator(".p-header");
  await expect(header).toContainText("Administrative litigation");
  await expect(header.getByRole("heading")).toHaveText("Saved conversation");
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const latest = page.getByRole("article").last();
  await latest.hover();
  await latest.getByRole("button", { name: "Copy response" }).click();
  await expect(
    latest.getByRole("button", { name: "Copied", exact: true }),
  ).toBeVisible();
  await expect(
    latest.getByRole("button", { name: "Copy response" }),
  ).toBeVisible({
    timeout: 950,
  });
  await page.locator(".p-conversation").evaluate((element) => {
    element.scrollTop = 0;
  });
  await page.getByRole("button", { name: "Back to latest message" }).click();
  await expect(latest).toBeInViewport();
  await expect(
    page.getByRole("button", { name: "Back to latest message" }),
  ).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() =>
      page
        .locator(".p-sidebar")
        .evaluate((element) => element.getBoundingClientRect().right),
    )
    .toBeLessThanOrEqual(0);
  await expect(header.getByText("Administrative litigation")).toBeVisible();
  await header.getByRole("button", { name: "Saved chat" }).click();
  await expect(page.getByRole("menu")).toBeVisible();
  await page.screenshot({ path: info.outputPath("chat-header-mobile.png") });
  await page.getByRole("menuitem", { name: /^Temporary with library/ }).click();
  await expect(
    header.getByRole("button", { name: "Temporary with library" }),
  ).toBeVisible();
  await expect(page.locator(".p-temporary-banner")).toContainText(
    "Your personal library is available",
  );
});

test("saved conversations restore their own model after navigation and reload", async ({
  page,
}) => {
  await mockDashboard(page, [], {
    activeChat: chatFixture(),
    pengoloChat: chatFixture(),
    pengoloChats: {
      items: [
        {
          ...chatFixture(),
          data: { title: "Saved conversation", pinned: false },
        },
      ],
      after: null,
    },
    pengoloModels: {
      defaultModel: "large",
      models: [
        {
          alias: "large",
          model: "Large model",
          provider: "fixture",
          reasoningEfforts: ["medium"],
        },
        {
          alias: "small",
          model: "Small model",
          provider: "fixture",
          reasoningEfforts: ["medium"],
        },
      ],
    },
  });
  await page.goto("/pengolo");
  await page
    .getByRole("button", { name: "Saved conversation", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Model", exact: true }),
  ).toContainText("Small model");
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Model", exact: true }),
  ).toContainText("Small model");
});

test("ask_user accepts typed and selected answers without losing a draft on failure", async ({
  page,
}, info) => {
  await mockDashboard(page, [], {
    activeChat: chatFixture("fixture", "run-fixture"),
    pengoloChat: chatFixture("fixture", "run-fixture"),
    pengoloStream: {
      generationId: "run-fixture",
      status: "running",
      canAnswer: true,
      message: null,
      chatRevision: null,
      chatUpdatedAt: null,
      events: [
        {
          sequence: 1,
          kind: "activity",
          content: JSON.stringify(questionFixture),
        },
      ],
    },
  });
  let answer: Record<string, unknown> | null = null;
  await page.route("**/graphql", async (route) => {
    const payload = graphQL(route.request().postDataJSON());
    if (payload.query.includes("answerPengoloQuestion")) {
      answer = record(payload.variables.input);
      return route.fulfill({ json: { errors: [{ message: "retry" }] } });
    }
    return route.fallback();
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const field = page.getByRole("textbox", {
    name: "Your answer for Sources",
    exact: true,
  });
  await page.getByText("Write my own answer", { exact: true }).click();
  await expect(field).toBeVisible();
  await field.fill("Un tableau des recours et des délais");
  await expect(field).toHaveValue("Un tableau des recours et des délais");
  const question = page.getByRole("region", {
    name: "Question question-fixture",
    exact: true,
  });
  await expect(
    page
      .getByRole("article", { name: "Pengolo response" })
      .last()
      .getByRole("region", {
        name: "Question question-fixture",
        exact: true,
      }),
  ).toBeVisible();
  const radio = question.getByRole("radio").first();
  await expect(radio).toBeEnabled();
  await page.getByRole("button", { name: "Send answer", exact: true }).click();
  await expect(question.getByRole("alert")).toBeVisible();
  await expect(field).toHaveValue("Un tableau des recours et des délais");
  expect(answer).toMatchObject({
    answers: [
      {
        header: "Sources",
        customAnswer: "Un tableau des recours et des délais",
        selected: [],
      },
    ],
  });
  await radio.check();
  await expect(field).toHaveValue("");
  await page.screenshot({
    path: info.outputPath("ask-user-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByRole("button", { name: "Send answer", exact: true })
    .scrollIntoViewIfNeeded();
  await expect(
    page.getByRole("button", { name: "Send answer", exact: true }),
  ).toBeInViewport();
  expect(
    (await new AxeBuilder({ page }).include(".p-agent-question").analyze())
      .violations,
  ).toEqual([]);
  await page.screenshot({
    path: info.outputPath("ask-user-mobile.png"),
    fullPage: true,
    animations: "disabled",
  });
});

test("completed questions remain inside the response and outside copied text", async ({
  page,
  context,
}) => {
  const runId = "run-fixture";
  const responseText = "Here is the completed legal analysis.";
  const response = {
    id: "finished-response",
    role: "assistant",
    text: responseText,
    status: "completed",
    generationId: runId,
    activityKinds: ["question"],
    evidence: [],
  };
  const events = [
    { sequence: 1, kind: "activity", content: JSON.stringify(questionFixture) },
    {
      sequence: 2,
      kind: "activity",
      content: JSON.stringify({
        type: "question_resolved",
        id: questionFixture.id,
        cancelled: false,
      }),
    },
    { sequence: 3, kind: "completed", content: "" },
  ];
  const replay: GenerationReplay = {
    generationId: runId,
    status: "completed",
    canAnswer: false,
    message: { ...response, role: "assistant" },
    chatRevision: 1,
    chatUpdatedAt: 1,
    events,
  };
  const running = chatFixture("fixture", runId);
  await mockDashboard(page, [], {
    activeChat: running,
    pengoloChat: running,
    pengoloStream: replay,
  });
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/pengolo/" + chatFixtureId);
  const article = page
    .getByRole("article", { name: "Pengolo response" })
    .filter({ hasText: responseText });
  const question = article.getByRole("region", {
    name: "Question question-fixture",
  });
  const copy = article.getByRole("button", {
    name: "Copy response",
    exact: true,
  });
  await expect(question).toContainText("Quel tableau souhaitez-vous ?");
  expect((await question.boundingBox())?.y ?? Infinity).toBeLessThan(
    (await copy.boundingBox())?.y ?? 0,
  );
  await article.hover();
  await copy.click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    responseText,
  );

  const saved = chatFixture("fixture");
  saved.data.messages.items = [response];
  await mockDashboard(page, [], {
    activeChat: saved,
    pengoloChat: saved,
    pengoloEvents: replay,
  });
  await page.reload();
  await expect(question).toContainText("Quel tableau souhaitez-vous ?");
  await expect(copy).toBeVisible();
});

test("Pengolo renders incoming draft activity without enabling mail actions", async ({
  page,
}) => {
  const id = "d".repeat(32);
  const proposal = {
    type: "email_draft",
    id,
    to: ["recipient@example.org"],
    cc: [],
    bcc: [],
    subject: "Documents for review",
    body: "Please see the attached files.",
  };
  const chat = chatFixture("fixture", "run-fixture");
  await mockDashboard(page, [], {
    activeChat: chat,
    pengoloChat: chat,
    pengoloStream: {
      generationId: "run-fixture",
      status: "running",
      canAnswer: false,
      message: null,
      chatRevision: null,
      chatUpdatedAt: null,
      events: [
        { sequence: 1, kind: "activity", content: JSON.stringify(proposal) },
      ],
    },
  });
  const operations: string[] = [];
  await page.route("**/graphql", async (route) => {
    const payload = graphQL(route.request().postDataJSON());
    if (!payload.query.includes("mutation Email")) return route.fallback();
    operations.push(text(parseObject(payload.variables.request).operation));
    return route.fulfill({
      json: { errors: [{ message: "Mail action unavailable" }] },
    });
  });
  await page.goto("/pengolo/" + chatFixtureId);
  await expect(
    page.locator(".p-thinking > summary .p-agent-typing i"),
  ).toHaveCount(3);
  await expect(page.getByText(proposal.subject, { exact: true })).toBeVisible();
  await expect(page.getByText(proposal.body, { exact: true })).toBeVisible();
  await expect(page.getByLabel("Attachments", { exact: true })).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Send email", exact: true }),
  ).toHaveCount(0);
  expect(operations).toEqual([]);
});

test("library discovery attaches only the document cited in the final response", async ({
  page,
}) => {
  const ids = ["b".repeat(32), "c".repeat(32), "d".repeat(32)];
  const names = ["chat-photo.png", "other-photo.png", "exam-charter.pdf"];
  const chat = chatFixture("fixture");
  const response = {
    id: "message-fixture",
    role: "assistant",
    text: "La photo est **chat-photo.png**.",
    status: "completed",
    evidence: ids.map((resourceId) => ({
      resourceType: "pengolo_file",
      resourceId,
    })),
  };
  await mockDashboard(page, [], {
    activeChat: {
      ...chat,
      data: { ...chat.data, messages: { items: [response], after: null } },
    },
  });
  await page.route("**/graphql", async (route) => {
    const payload = graphQL(route.request().postDataJSON());
    if (!payload.query.includes("pengoloDownload")) return route.fallback();
    const index = ids.indexOf(text(record(payload.variables.input).id));
    return route.fulfill({
      json: {
        data: {
          pengoloDownload: {
            name: names[index],
            url: "/fixture-file",
            mime: "image/png",
            size: 10,
          },
        },
      },
    });
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const evidence = page.getByLabel("Evidence references", { exact: true });
  await expect(
    evidence.getByRole("button", { name: "chat-photo.png", exact: true }),
  ).toBeVisible();
  await expect(evidence.getByRole("button")).toHaveCount(1);
});

for (const used of [true, false]) {
  test(`Pengolo remembers actual web search usage locally: ${used}`, async ({
    page,
  }) => {
    const chat = chatFixture("fixture");
    const message = {
      ...required(chat.data.messages.items[0]),
      toolCheckpoints: used ? [{ offset: 0, operation: "web" }] : [],
    };
    const record = {
      ...chat,
      data: { ...chat.data, messages: { items: [message], after: null } },
    };
    await mockDashboard(page, [], {
      activeChat: record,
      pengoloChat: record,
      pengoloChats: { items: [record], after: null },
    });
    await page.goto("/pengolo/" + chatFixtureId);
    const web = page.getByRole("button", {
      name: "Disable web search",
      exact: true,
    });
    await expect(web).toHaveCount(used ? 1 : 0);
    await expect
      .poll(() =>
        page.evaluate(() =>
          Object.keys(localStorage)
            .filter((k) => k.startsWith("pengolo:web:"))
            .some((k) => localStorage.getItem(k) === "true"),
        ),
      )
      .toBe(used);
    if (!used) {
      await page.getByRole("button", { name: "Add files and tools" }).click();
      await page.getByRole("menuitem", { name: "Web search" }).click();
      await expect(web).toHaveCount(1);
      expect(
        await page.evaluate(() =>
          Object.keys(localStorage)
            .filter((key) => key.startsWith("pengolo:web:"))
            .some((key) => localStorage.getItem(key) === "true"),
        ),
      ).toBe(false);
    }
    if (used) {
      await web.click();
      await expect(web).toHaveCount(0);
    }
    await page.reload();
    await expect(web).toHaveCount(used ? 1 : 0);
  });
}

test("message actions acknowledge copy and export and reveal copying on hover", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const chat = chatFixture("fixture");
  const user = {
    id: "user-copy",
    role: "user",
    text: "A public question.",
    status: "completed",
  };
  const answer = {
    id: "answer-copy",
    role: "assistant",
    text: "| Item | Value |\n| --- | --- |\n| Example | 42 |\n\n```text\nPublic snippet\n```",
    status: "completed",
  };
  const record = {
    ...chat,
    data: { ...chat.data, messages: { items: [user, answer], after: null } },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const response = page.getByRole("article", {
    name: "Pengolo response",
    exact: true,
  });
  const mine = page.getByRole("article", { name: "Your message", exact: true });
  await expect(response.locator(".p-message-copy")).toHaveCSS("opacity", "0");
  await expect(mine.locator(".p-message-copy")).toHaveCSS("opacity", "0");
  await mine.hover();
  const copy = mine.getByRole("button", {
    name: "Copy your message",
    exact: true,
  });
  await expect(copy).toHaveCSS("opacity", "1");
  await expect(mine.locator(".p-message-body .p-message-copy")).toHaveCount(0);
  const bubbleBounds = await mine.locator(".p-message-body").boundingBox();
  const copyBounds = await copy.boundingBox();
  expect(bubbleBounds).not.toBeNull();
  expect(copyBounds).not.toBeNull();
  expect(required(copyBounds).y).toBeGreaterThanOrEqual(
    required(bubbleBounds).y + required(bubbleBounds).height,
  );
  await copy.click();
  await expect(
    mine.getByRole("button", { name: "Copied", exact: true }),
  ).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    user.text,
  );
  await expect(copy).toHaveCSS("opacity", "1");
  await response.hover();
  for (const label of ["Copy table", "Copy code"]) {
    const button = response.getByRole("button", { name: label, exact: true });
    await button.click();
    await expect(button).toHaveClass(/p-action-confirmed/);
    await expect(button).not.toHaveClass(/p-action-confirmed/);
  }
  const download = response.getByRole("button", {
    name: "Download Excel",
    exact: true,
  });
  await Promise.all([page.waitForEvent("download"), download.click()]);
  await expect(download).toHaveClass(/p-action-confirmed/);
  await expect(download).not.toHaveClass(/p-action-confirmed/);
  const active = page.locator(".p-chat-row.active button[aria-current=page]");
  await expect(active).toBeVisible();
});

test("completed reasoning is consolidated above the answer with verified search sites", async ({
  page,
}) => {
  const directIcons: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (
      url.pathname === "/favicon.ico" &&
      !["127.0.0.1", "localhost"].includes(url.hostname)
    )
      directIcons.push(url.href);
  });
  await page.route("**/media/image?**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "image/png",
      body: Buffer.from(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j1ioAAAAASUVORK5CYII=",
        "base64",
      ),
    }),
  );
  const chat = chatFixture("fixture");
  const message = {
    ...required(chat.data.messages.items[0]),
    text: "A final public answer.",
    generationId: "run-fixture",
    activityKinds: ["plan", "web_research"],
    toolCheckpoints: [
      { offset: 0, operation: "web" },
      { offset: 10, operation: "web" },
    ],
  };
  const sites = [
    { origin: "https://example.com", result_count: 3 },
    { origin: "https://one.example.org", result_count: 2 },
    { origin: "https://two.example.org", result_count: 1 },
  ];
  const events = [
    {
      sequence: 1,
      kind: "activity",
      content: JSON.stringify({
        type: "web_research",
        id: "research-1",
        sites,
      }),
    },
    {
      sequence: 2,
      kind: "activity",
      content: JSON.stringify({
        type: "plan",
        operation: "upsert",
        agent_id: null,
        task: {
          id: "task-1",
          content: "Verify the public sources",
          active_form: "Verifying",
          status: "completed",
          parent_id: null,
        },
      }),
    },
  ];
  const record = {
    ...chat,
    data: { ...chat.data, messages: { items: [message], after: null } },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloEvents: {
      generationId: "run-fixture",
      status: "completed",
      events,
      message,
    },
    pengoloStream: {
      generationId: "run-fixture",
      status: "completed",
      events,
      message: { ...message, role: "assistant" },
      chatRevision: 1,
      chatUpdatedAt: 1,
    },
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const article = page.getByRole("article", {
    name: "Pengolo response",
    exact: true,
  });
  const reasoning = article.getByText("Reasoning", { exact: true });
  await expect(reasoning).toHaveCount(1);
  expect(required(await reasoning.boundingBox()).y).toBeLessThan(
    required(await article.locator(".p-markdown").boundingBox()).y,
  );
  await reasoning.click();
  await expect(
    article.getByText("Searched 3 websites", { exact: true }),
  ).toBeVisible();
  await expect(
    article.getByText("Verify the public sources", { exact: true }),
  ).toBeVisible();
  await expect(article.locator('img[src^="/media/image?url="]')).toHaveCount(3);
  expect(directIcons).toEqual([]);
  await expect(article).not.toContainText("↳");
  await expect(article.getByText("Thinking", { exact: true })).toHaveCount(0);
});

test("Pengolo keeps document redaction in the conversation tools", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await expect(
    page.getByRole("menuitem", { name: "Redact a document", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("dialog", { name: "Redact a document", exact: true }),
  ).toHaveCount(0);
});

test("active chats have one uniform fill", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const record = chatFixture("fixture");
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
  });
  await page.goto("/pengolo/" + chatFixtureId);
  const row = page.locator(".p-chat-row.active");
  const selected = row.locator("button[aria-current=page]");
  await expect(selected).toBeVisible();
  const selection = await readThemeColor(row, "--ui-surface-hover");
  await expect
    .poll(() => readCssColors(row, "background-color"))
    .toEqual([selection]);
  await expect
    .poll(() => readCssColors(selected, "background-color"))
    .toEqual([selection]);
  await selected.hover();
  await expect
    .poll(() => readCssColors(row, "background-color"))
    .toEqual([selection]);
  await expect
    .poll(() => readCssColors(selected, "background-color"))
    .toEqual([selection]);
});

test("prompt tools follow a single editable scroll surface", async ({
  page,
}) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  const prompt = page.getByRole("textbox", {
    name: "Message Pengolo",
    exact: true,
  });
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Web search", exact: true }).click();
  await prompt.fill("A prompt that wraps with its tool. ".repeat(200));
  const alignment = await prompt.evaluate((element) => {
    const prefix = element.previousElementSibling;
    const text = element.firstChild;
    if (!prefix || !text) throw new Error("Missing inline prompt contents");
    const range = document.createRange();
    range.setStart(text, 0);
    range.setEnd(text, 1);
    const glyph = range.getBoundingClientRect();
    const tool = prefix.getBoundingClientRect();
    return {
      difference: Math.abs(
        glyph.y + glyph.height / 2 - (tool.y + tool.height / 2),
      ),
      textX: glyph.x,
      toolX: tool.x,
    };
  });
  expect(alignment.difference).toBeLessThan(6);
  expect(alignment.textX).toBeGreaterThan(alignment.toolX);
  await prompt.press("ControlOrMeta+End");
  await expect
    .poll(() =>
      page
        .locator(".p-composer-entry")
        .evaluate((element) => element.scrollTop),
    )
    .toBeGreaterThan(0);
});

test("prompt pastes plain text, keeps newlines and copies without tool labels", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await mockDashboard(page);
  await page.goto("/pengolo");
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Web search", exact: true }).click();
  const prompt = page.getByRole("textbox", {
    name: "Message Pengolo",
    exact: true,
  });
  await prompt.fill("First line");
  await prompt.press("End");
  await prompt.press("Shift+Enter");
  await prompt.pressSequentially("Second line");
  await expect(prompt).toContainText("Second line");
  await prompt.press("ControlOrMeta+A");
  await prompt.press("ControlOrMeta+C");
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain("First line\nSecond line");
  expect(copied).not.toContain("Web search");
  await prompt.evaluate((element) => {
    const clipboard = new DataTransfer();
    clipboard.setData("text/plain", "<b>literal</b>");
    clipboard.setData(
      "text/html",
      '<img src=x onerror="window.unexpectedPaste=true">',
    );
    element.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: clipboard,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  await expect(prompt.locator("img,b")).toHaveCount(0);
});

test("prompt keeps a full-width focus target and a visible insertion line", async ({
  page,
}, testInfo) => {
  await mockDashboard(page);
  await page.goto("/pengolo");
  const prompt = page.getByRole("textbox", {
    name: "Message Pengolo",
    exact: true,
  });
  await page.getByRole("button", { name: "Add files and tools" }).click();
  await page.getByRole("menuitem", { name: "Web search", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Disable web search", exact: true }),
  ).toBeVisible();
  await page
    .locator(".p-composer-entry")
    .click({ position: { x: 350, y: 12 } });
  await expect(prompt).toBeFocused();
  await prompt.pressSequentially("bbb");
  await expect(prompt).toHaveText("bbb");
  await prompt.press("ArrowLeft");
  await prompt.pressSequentially("x");
  await expect(prompt).toHaveText("bbxb");
  await page.screenshot({
    path: testInfo.outputPath("composer-caret-short.png"),
    caret: "initial",
  });
  await prompt.fill("A longer prompt with public research. ".repeat(20));
  await prompt.press("ControlOrMeta+End");
  await page.screenshot({
    path: testInfo.outputPath("composer-caret-long.png"),
    caret: "initial",
  });
});

test("specialist report citations open an authorized panel on the right", async ({
  page,
}, info) => {
  const reportId = "a".repeat(64);
  const base = chatFixture();
  const record = {
    ...base,
    data: {
      ...base.data,
      messages: {
        ...base.data.messages,
        items: [
          {
            ...required(base.data.messages.items[0]),
            generationId: "b".repeat(32),
            text: `Voir le [rapport sur les faits](#report-${reportId}).`,
          },
        ],
      },
    },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
    pengoloEvents: {
      generationId: "b".repeat(32),
      status: "completed",
      events: [],
      message: null,
      chatRevision: 1,
      chatUpdatedAt: 1,
      specialistReport: {
        id: reportId,
        agentId: "facts",
        content:
          "Rapport vérifiable.\n\n[Source citée](https://example.test/source)\n\n![Tracking](https://example.test/tracking.png)",
      },
    },
  });
  await page.goto("/pengolo/" + record.id);
  const citation = page.getByRole("link", { name: "rapport sur les faits" });
  await citation.click();
  const panel = page.getByRole("dialog", {
    name: "Specialist report",
    exact: true,
  });
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("Rapport vérifiable.");
  const heading = panel.getByRole("heading", {
    name: "Specialist report",
    exact: true,
  });
  await expect
    .poll(() =>
      heading.evaluate((element) => {
        const box = element.getBoundingClientRect();
        return element.contains(
          document.elementFromPoint(
            box.x + box.width / 2,
            box.y + box.height / 2,
          ),
        );
      }),
    )
    .toBe(true);
  await expect(
    panel.locator("img,iframe,audio,video,object,embed"),
  ).toHaveCount(0);
  const box = await panel.boundingBox();
  const viewport = required(page.viewportSize());
  expect(required(box).x).toBeGreaterThan(viewport.width / 2);
  await panel.screenshot({
    path: info.outputPath("specialist-report-panel.png"),
  });
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(citation).toBeFocused();
  await citation.click();
  await panel
    .getByRole("button", { name: "Close report", exact: true })
    .click();
  await expect(panel).toBeHidden();
  await citation.click();
  await page.locator(".p-header h1").click();
  await expect(panel).toBeHidden();
});

test("colored task cards keep model wording and animate their checked state", async ({
  page,
}, info) => {
  const base = chatFixture();
  const message = {
    ...required(base.data.messages.items[0]),
    text: "| Point | Appréciation |\n| --- | --- |\n| Sources | ==À vérifier=={warning} |\n\n- [ ] Consulter les pièces\n- [x] Lire les références",
  };
  const record = {
    ...base,
    data: { ...base.data, messages: { items: [message], after: null } },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
    updatePengoloChat: {
      ...base,
      revision: 2,
      data: {
        ...base.data,
        messages: [{ ...message, taskChecks: [{ index: 0, checked: true }] }],
      },
    },
  });
  await page.goto("/pengolo/" + base.id);
  const article = page.getByRole("article", {
    name: "Pengolo response",
    exact: true,
  });
  await expect(article.getByRole("table")).toBeVisible();
  const warning = article.getByText("À vérifier", { exact: true });
  await expect(warning).toBeVisible();
  await expect
    .poll(() => readCssColors(warning, "color"))
    .toEqual([await readThemeColor(warning, "--ui-warning")]);
  const checkbox = article.getByRole("checkbox", {
    name: "Consulter les pièces",
    exact: true,
  });
  await expect(checkbox).not.toBeChecked();
  await checkbox.focus();
  await page.keyboard.press("Space");
  await expect(checkbox).toBeChecked();
  const card = article.locator(".p-task-card").first();
  await expect
    .poll(() => readCssColors(card, "background-color"))
    .toEqual([await readThemeColor(card, "--ui-primary-subtle")]);
  await expect
    .poll(() => readCssColors(checkbox, "background-color"))
    .toEqual([await readThemeColor(checkbox, "--ui-primary")]);
  expect(
    await checkbox.evaluate(
      (element) => getComputedStyle(element, "::after").animationName,
    ),
  ).toBe("p-check");
  await article.screenshot({
    path: info.outputPath("colored-task-cards.png"),
    animations: "disabled",
  });
});

for (const entry of ["document", "password"] as const) {
  test(`MCP callback continues through document navigation after ${entry} sign-in`, async ({
    page,
  }) => {
    await mockDashboard(page);
    let continuations = 0;
    await page.route("**/auth/mcp/continue", (route) => {
      expect(route.request().isNavigationRequest()).toBe(true);
      continuations += 1;
      return route.fulfill({
        contentType: "text/html",
        body: "<!doctype html><title>MCP callback</title><h1>MCP client callback</h1>",
      });
    });
    if (entry === "document") {
      await page.goto("/login?mcp=1");
    } else {
      await page.addInitScript(() => {
        const request = window.fetch.bind(window);
        window.fetch = async (input, options) => {
          const response = await request(input, options);
          const target = new URL(
            input instanceof Request ? input.url : String(input),
            location.origin,
          );
          if (
            target.pathname === "/identity/self-service/login" &&
            response.ok
          ) {
            if (options?.mode !== "same-origin")
              throw new Error("Credentials must stay same-origin");
            Object.defineProperty(response, "url", {
              value: `${location.origin}/login?mcp=1`,
            });
          }
          return response;
        };
      });
      await page.goto("/login");
      await page
        .getByRole("textbox", { name: "Work email", exact: true })
        .fill("ui@example.test");
      await page.getByRole("button", { name: "Continue", exact: true }).click();
      await page
        .locator('input[name="password"]')
        .fill("Fixture-only-password");
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
    }
    await expect(
      page.getByRole("heading", { name: "MCP client callback" }),
    ).toBeVisible();
    expect(continuations).toBe(1);
  });
}

test("Pengolo typography keeps user messages, responses and tables proportionate", async ({
  page,
}, info) => {
  const chat = chatFixture();
  const record = {
    ...chat,
    data: {
      ...chat.data,
      messages: {
        items: [
          {
            ...required(chat.data.messages.items[0]),
            id: "user-fixture",
            role: "user",
            text: "Pouvez-vous présenter ces résultats ?",
          },
          {
            ...required(chat.data.messages.items[0]),
            text: "Voici les résultats vérifiés.\n\n| Élément | Résultat |\n| --- | --- |\n| Exemple | Donnée fictive |",
          },
        ],
        after: null,
      },
    },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
  });
  await page.goto("/pengolo/" + chat.id);
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 });
    const mine = page.getByRole("article", { name: "Your message" });
    const paragraph = page.getByText("Voici les résultats vérifiés.", {
      exact: true,
    });
    const table = page.getByRole("table");
    const fontSize = (element: typeof table) =>
      element.evaluate((node) => parseFloat(getComputedStyle(node).fontSize));
    const bodySize = await fontSize(paragraph);
    expect(await fontSize(mine.locator(".p-user-text"))).toBe(bodySize);
    expect(await fontSize(table)).toBeLessThanOrEqual(bodySize);
    await expect(
      page.getByRole("columnheader", { name: "Résultat" }),
    ).toBeVisible();
    await expect(
      page.getByRole("cell", { name: "Donnée fictive" }),
    ).toBeVisible();
  }
  await page.screenshot({
    path: info.outputPath("pengolo-typography-mobile.png"),
    animations: "disabled",
  });
});

test("deleting a generated attachment keeps the answer and report citation visible", async ({
  page,
}) => {
  const base = chatFixture();
  const message = {
    ...required(base.data.messages.items[0]),
    fileIds: ["c".repeat(32)],
    text:
      "Document généré. [PDF de démonstration](/pengolo/files/" +
      "c".repeat(32) +
      "). Voir le [rapport](#report-" +
      "a".repeat(64) +
      ").",
  };
  const record = {
    ...base,
    data: { ...base.data, messages: { items: [message], after: null } },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
  });
  await page.goto("/pengolo/" + record.id);
  const answer = page.getByRole("article", {
    name: "Pengolo response",
    exact: true,
  });
  await expect(answer).toContainText("Document généré.");
  await expect(
    answer.getByRole("link", { name: "rapport", exact: true }),
  ).toBeVisible();
  await answer.getByRole("button", { name: "Document", exact: true }).click();
  const preview = page.getByRole("dialog", { name: "Document", exact: true });
  await expect(preview).toContainText(
    "This document is unavailable or you no longer have access.",
  );
  await expect(answer).toContainText("Document généré.");
  await preview
    .getByRole("button", { name: "Close dialog", exact: true })
    .click();
  await answer
    .getByRole("link", { name: "PDF de démonstration", exact: true })
    .click();
  await expect(
    page.getByRole("dialog", { name: "PDF de démonstration", exact: true }),
  ).toContainText("This document is unavailable or you no longer have access.");
});

test("revoked source leaves a message placeholder without report or content", async ({
  page,
}) => {
  const base = chatFixture();
  const message = {
    id: "d".repeat(32),
    role: "assistant",
    text: "",
    sourceUnavailable: true,
  };
  const record = {
    ...base,
    data: { ...base.data, messages: { items: [message], after: null } },
  };
  await mockDashboard(page, [], {
    activeChat: record,
    pengoloChat: record,
    pengoloChats: { items: [record], after: null },
  });
  await page.goto("/pengolo/" + record.id);
  const answer = page.getByRole("article", {
    name: "Pengolo response",
    exact: true,
  });
  await expect(answer).toContainText(
    "This message depends on a source that is no longer available.",
  );
  await expect(
    answer.getByRole("button", { name: "Copy response", exact: true }),
  ).toHaveCount(0);
});
