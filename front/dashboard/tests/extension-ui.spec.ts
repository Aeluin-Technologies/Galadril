import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import { parseObject, record } from "../shared/records.ts";
import {
  configurationPath,
  expectExtensionOperation,
  extensionMarketplace,
  extensionQuery,
  extensionSession,
  installExtensionShell,
  mailboxExtension,
  type FixtureRelease,
} from "./extension-fixture.ts";
import { graphQL } from "./graphql-fixture.ts";

const weatherExtension: FixtureRelease = {
  capabilityId: "weather.input.station",
  version: "2.0.0",
  revision: "94f015a5-be5f-44a7-a8c7-8ae38da011df",
  frontend: {
    version: 1,
    permission: "view",
    actions: ["find_stations", "check_site", "register_station"],
    entries: [
      {
        id: "fixture",
        kind: "settings",
        title: "Weather station",
        route: "/settings/fixture",
        fields: [{ id: "sample", label: "Sample", type: "text" }],
      },
      {
        id: "measurements",
        kind: "page",
        title: "Measurements",
        route: "/extensions/weather/measurements",
        layout: "cards",
        loadAction: "find_stations",
        results: [
          { id: "name", label: "Station" },
          { id: "temperature", label: "Temperature" },
        ],
        target: "observation",
      },
      {
        id: "observation",
        kind: "modal",
        title: "Observation details",
        fields: [{ id: "name", label: "Station name", type: "text" }],
      },
      {
        id: "install",
        kind: "page",
        title: "Install weather station",
        route: "/extensions/weather/install",
        layout: "wizard",
        steps: [
          { id: "location", title: "Location", action: "check_site" },
          { id: "options", title: "Station options" },
        ],
        fields: [
          {
            id: "site",
            label: "Site code",
            type: "text",
            required: true,
            step: "location",
          },
          {
            id: "mode",
            label: "Station kind",
            type: "select",
            step: "options",
            options: [
              { value: "mobile", label: "Mobile" },
              { value: "fixed", label: "Fixed" },
            ],
          },
          {
            id: "mount",
            label: "Mount label",
            type: "text",
            step: "options",
            when: { field: "mode", equals: "fixed" },
          },
        ],
        action: "register_station",
        actionLabel: "Register station",
      },
    ],
  },
};

const marketplaceRoutes = /\/marketplace(?:\?.*)?$/;
const weatherRoutes =
  /\/(?:marketplace|settings\/user|extensions\/weather\/(?:install|measurements))(?:\?.*)?$/;

const privateAccount = (tenant: string) => {
  const id = tenant === "station_a" ? "a".repeat(32) : "b".repeat(32);
  return {
    id,
    account: id,
    account_revision: 1,
    name: tenant,
    address: `${tenant}@example.test`,
    imap_host: "imap.example.test",
    can_edit: false,
    can_reveal: false,
  };
};

test("the running Studio discovers activated extensions and discards tenant data on a session change", async ({
  page,
}, info) => {
  await installExtensionShell(page, marketplaceRoutes);
  const email = mailboxExtension();
  let nextTenant = "station_a";
  let admittedTenant = nextTenant;
  let mailboxActive = false;
  let canOperate = true;
  let discoveryCount = 0;
  let deniedOperations = 0;
  const documentRequests: string[] = [];

  await page.route("**/auth/session", (route) => {
    admittedTenant = nextTenant;
    return route.fulfill({ json: extensionSession(admittedTenant, "reader") });
  });
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    if (input.query.includes("extensionUi")) discoveryCount++;
    const releases = mailboxActive
      ? [email, weatherExtension]
      : [weatherExtension];
    const discovery =
      extensionQuery(route, input, releases) ??
      extensionMarketplace(route, input, releases);
    if (discovery) return discovery;
    if (!input.query.includes("extensionOperation"))
      return route.fulfill({ json: { data: {} } });

    expectExtensionOperation(input, email);
    const request = parseObject(input.variables.request);
    expect(["settings_accounts", "consent_providers"]).toContain(
      request.operation,
    );
    if (!mailboxActive || !canOperate) {
      deniedOperations++;
      return route.fulfill({
        json: { errors: [{ extensions: { code: "FORBIDDEN" } }] },
      });
    }
    return route.fulfill({
      json: {
        data: {
          extensionOperation: JSON.stringify(
            request.operation === "settings_accounts"
              ? [privateAccount(admittedTenant)]
              : [],
          ),
        },
      },
    });
  });

  await page.goto("/marketplace?view=installations");
  await expect(
    page.getByRole("link", { name: "Weather station plugin", exact: true }),
  ).toBeVisible();
  const emailLink = page.getByRole("link", {
    name: "Email accounts plugin",
    exact: true,
  });
  const configure = page.getByRole("link", {
    name: "Configuration",
    exact: true,
  });
  const visitEmailConfiguration = async () => {
    await emailLink.click();
    await configure.click();
    await expect(page).toHaveURL(
      new URL(configurationPath(email, "email"), page.url()).href,
    );
  };
  const returnToInstallations = async () => {
    await page
      .getByRole("link", { name: "Installed plugins", exact: true })
      .click();
    const installations = page.getByRole("tab", {
      name: "Installed plugins",
      exact: true,
    });
    await expect(installations).toBeVisible();
    if ((await installations.getAttribute("aria-selected")) === "false")
      await installations.click();
  };
  await expect(emailLink).toHaveCount(0);

  page.on("request", (request) => {
    if (request.isNavigationRequest()) documentRequests.push(request.url());
  });
  mailboxActive = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await visitEmailConfiguration();

  const previousAccount = page.getByText("station_a@example.test", {
    exact: true,
  });
  const currentAccount = page.getByText("station_b@example.test", {
    exact: true,
  });
  await expect(previousAccount.first()).toBeVisible();
  await page
    .getByRole("row", { name: /station_a/ })
    .getByRole("button", { name: /Open station_a/ })
    .click();
  await expect(
    page.getByRole("heading", { name: "Email account", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: /Change password|Edit collection|Show login/,
    }),
  ).toHaveCount(0);

  nextTenant = "station_b";
  await returnToInstallations();
  await expect(previousAccount).toHaveCount(0);
  await expect(emailLink).toBeVisible();
  const search = page.getByRole("combobox", { name: "Search Galadril" });
  const shortcut = page.getByRole("option", {
    name: /Configuration · Email accounts/,
  });
  await page.keyboard.press("Control+k");
  await expect(search).toBeVisible();
  await expect(shortcut).toHaveCount(0);
  await search.fill("survey.input.mailbox");
  await expect(shortcut).toContainText("survey.input.mailbox");
  await page.screenshot({
    path: info.outputPath("studio-search.png"),
    animations: "disabled",
  });
  await shortcut.click();
  await expect(page).toHaveURL(
    new URL(configurationPath(email, "email"), page.url()).href,
  );
  await expect(currentAccount.first()).toBeVisible();
  await expect(previousAccount).toHaveCount(0);

  canOperate = false;
  await returnToInstallations();
  await visitEmailConfiguration();
  await expect.poll(() => deniedOperations).toBeGreaterThan(0);
  await expect(currentAccount).toHaveCount(0);

  mailboxActive = false;
  const discoveriesBeforeRevocation = discoveryCount;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect
    .poll(() => discoveryCount)
    .toBeGreaterThan(discoveriesBeforeRevocation);
  await expect(emailLink).toHaveCount(0);
  await expect(configure).toHaveCount(0);
  await expect(currentAccount).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Email accounts", exact: true }),
  ).toHaveCount(0);
  await page.keyboard.press("Control+k");
  await search.fill("Configuration");
  await expect(
    page.getByRole("option", { name: /Configuration · Weather station/ }),
  ).toBeVisible();
  await expect(shortcut).toHaveCount(0);
  await page.keyboard.press("Escape");
  expect(documentRequests).toEqual([]);
});

test("an unknown plugin contributes cards, a detail dialog, and a conditional wizard", async ({
  page,
}, info) => {
  await installExtensionShell(page, weatherRoutes);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("station_a", "reader") }),
  );
  const requests: Record<string, unknown>[] = [];
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const discovery = extensionQuery(route, input, [weatherExtension]);
    if (discovery) return discovery;
    if (!input.query.includes("extensionOperation"))
      return route.fulfill({ json: { data: {} } });
    expectExtensionOperation(input, weatherExtension);
    const request = parseObject(input.variables.request);
    requests.push(request);
    let response: unknown;
    switch (request.operation) {
      case "find_stations":
        response = [
          {
            id: "north",
            name: "North station",
            temperature: 18,
            private_note: "do not render",
          },
        ];
        break;
      case "check_site":
      case "register_station":
        response = { ok: true };
        break;
      default:
        throw new Error("Unexpected operation in the weather fixture");
    }
    return route.fulfill({
      json: { data: { extensionOperation: JSON.stringify(response) } },
    });
  });

  await page.goto("/extensions/weather/measurements");
  await expect(
    page.getByRole("heading", { name: "Measurements", exact: true }),
  ).toBeVisible();
  await expect(
    page
      .getByRole("main")
      .getByText("weather.input.station", { exact: true })
      .first(),
  ).toBeVisible();
  await expect(page.getByText("North station", { exact: true })).toBeVisible();
  await expect(page.getByText("do not render", { exact: true })).toHaveCount(0);
  await page.screenshot({
    path: info.outputPath("studio-cards.png"),
    animations: "disabled",
  });
  await page
    .getByRole("listitem")
    .filter({ hasText: "North station" })
    .getByRole("button", { name: /Open North station/ })
    .click();
  const dialog = page.getByRole("dialog").filter({
    has: page.getByRole("heading", {
      name: "Observation details",
      exact: true,
    }),
  });
  await expect(
    dialog.getByText("weather.input.station", { exact: true }).first(),
  ).toBeVisible();
  const stationName = dialog.getByRole("textbox", { name: "Station name" });
  await expect(stationName).toHaveValue("North station");
  await page.screenshot({
    path: info.outputPath("studio-dialog.png"),
    animations: "disabled",
  });
  await stationName.press("Escape");
  await expect(dialog).toBeHidden();

  await page.goto("/extensions/weather/install");
  await expect(
    page.getByRole("heading", { name: "Install weather station", exact: true }),
  ).toBeVisible();
  await page.getByRole("textbox", { name: "Site code" }).fill("ridge-east");
  await expect(page.getByRole("textbox", { name: "Mount label" })).toHaveCount(
    0,
  );
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  const kind = page.getByRole("combobox", { name: "Station kind" });
  await kind.click();
  await page.getByRole("option", { name: "Fixed", exact: true }).click();
  await page.getByRole("textbox", { name: "Mount label" }).fill("Roof station");
  await page.screenshot({
    path: info.outputPath("studio-wizard.png"),
    animations: "disabled",
  });
  await page
    .getByRole("button", { name: "Register station", exact: true })
    .click();
  await expect
    .poll(() => requests)
    .toEqual([
      { operation: "find_stations" },
      { operation: "check_site", site: "ridge-east" },
      {
        operation: "register_station",
        site: "ridge-east",
        mode: "fixed",
        mount: "Roof station",
      },
    ]);
});

test("Studio hides descriptors with active content, undeclared actions, or protected routes", async ({
  page,
}) => {
  await installExtensionShell(page, weatherRoutes);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("station_a", "reader") }),
  );
  const invalidCases = [
    {
      id: "script",
      title: "Executable panel",
      script: "/fixture-active-content.js",
    },
    { id: "html", title: "Markup panel", html: "<b>active markup</b>" },
    { id: "handler", title: "Handler panel", eventHandler: "onSubmit" },
    {
      id: "style",
      title: "Style panel",
      stylesheet: "/fixture-active-content.css",
    },
    {
      id: "network",
      title: "Network panel",
      url: "https://extension.invalid/egress",
    },
    { id: "protected", title: "Protected panel", route: "/settings/user" },
    {
      id: "operation",
      title: "Operation panel",
      loadAction: "undeclared_operation",
    },
  ];
  const releases = invalidCases.map((entry) => ({
    capabilityId: `invalid.ui.${entry.id}`,
    version: "1.0.0",
    revision: "3ff07a7e-1626-41cd-a932-99e428702c60",
    frontend: {
      version: 1,
      permission: "view",
      actions: [],
      entries: [{ kind: "settings", ...entry }],
    },
  }));
  const externalRequests: string[] = [];
  page.on("request", (request) => {
    if (/extension\.invalid|fixture-active-content/.test(request.url()))
      externalRequests.push(request.url());
  });
  const operations: Record<string, unknown>[] = [];
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    if (input.query.includes("extensionOperation"))
      operations.push(input.variables);
    return (
      extensionQuery(route, input, [weatherExtension, ...releases]) ??
      extensionMarketplace(route, input, [weatherExtension, ...releases]) ??
      route.fulfill({ json: { data: {} } })
    );
  });

  await page.goto("/settings/user#fixture");
  await expect(
    page.getByRole("heading", { name: "General", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Sample", exact: true }),
  ).toHaveCount(0);
  await expect(page.getByRole("link", { name: /Weather station/ })).toHaveCount(
    0,
  );
  await page.goto(configurationPath(weatherExtension, "fixture"));
  await expect(
    page.getByRole("heading", { name: "Weather station", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Sample", exact: true }),
  ).toBeVisible();
  for (const { title } of invalidCases) {
    await expect(
      page.getByRole("link", { name: title, exact: true }),
    ).toHaveCount(0);
  }
  for (const release of releases) {
    const entry = release.frontend.entries[0];
    if (!entry) throw new Error("Missing unsafe fixture entry");
    await page.goto(configurationPath(release, entry.id));
    await expect(
      page.getByText("This release is unavailable for your organization."),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: entry.title, exact: true }),
    ).toHaveCount(0);
  }
  expect(operations).toEqual([]);
  expect(externalRequests).toEqual([]);
});

test("approved instance page edits a pinned record and discards links after revocation", async ({
  page,
}) => {
  const path = "/extensions/weather/measurements";
  await installExtensionShell(page, weatherRoutes);
  const workspaceId = "bb0be128-ff11-40ad-9936-bfa370dcecec";
  const provisioned = "be3272bf-c9c3-462b-a2f4-893c89b800a2";
  const documentId = "e".repeat(32);
  const release = {
    ...weatherExtension,
    installationId: "66e1fe70-cdef-4574-98de-99fadd46641d",
    installationVersion: "0.1",
    frontend: {
      version: 1,
      permission: "ingest",
      actions: [],
      entries: [
        {
          id: "measurements",
          kind: "page",
          title: "Measurements",
          route: path,
        },
      ],
      business_context: {
        version: 1,
        ontology_id: "fixture.weather",
        model_fields: { Station: ["serial"] },
        roots: ["Station"],
        relations: [],
        documents: true,
        max_nodes: 12,
        vault: [
          {
            slot: "station_key",
            kind: "credential",
            purposes: ["create", "update", "rotate"],
            retention_days: 7,
          },
        ],
      },
    },
  };
  const definition = {
    ontology_id: "fixture.weather",
    module_version: "1.0.0",
    generation: "a".repeat(32),
    sha256: "f".repeat(64),
    source_revision: "r1",
    symbol: "Station",
    kind: "entity",
  };
  const schema = {
    name: "Station",
    kind: "entity",
    properties: [
      { name: "serial", type_name: "U128" },
      { name: "notes", type_name: "Option<String>" },
    ],
    roles: [],
  };
  const instance = {
    tenant_id: "lab",
    actor_id: "reader",
    installation_id: release.installationId,
    workspace_id: workspaceId,
    definition,
    instance_id: "f7522106-eb73-4e16-bd50-9812ff071cce",
    revision: 7,
    state: "active",
    body: {
      fields: { serial: "9007199254740993" },
      roles: {},
      documents: [documentId],
      assertions: [],
    },
  };
  let approved = true;
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("lab", "reader") }),
  );
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    expect(JSON.stringify(input)).not.toContain("synthetic-value");
    const discovery = extensionQuery(route, input, approved ? [release] : []);
    if (discovery) return discovery;
    if (input.query.includes("uploadDestinations")) {
      const active = {
        scope: "pipeline",
        destination: "Reports",
        groupId: "inbox",
        pipelineId: "weather",
        revisionId: "published",
        sourceId: "input",
        capabilityId: release.capabilityId,
        capabilityVersion: release.version,
        formats: [{ mediaType: "text/plain", extensions: ["txt"] }],
        maxBytes: 65536,
        metadata: [],
        effects: ["store"],
      };
      return route.fulfill({
        json: {
          data: {
            uploadDestinations: [
              active,
              {
                ...active,
                destination: "Old version",
                capabilityVersion: "stale",
              },
              {
                ...active,
                destination: "Other plugin",
                capabilityId: "another",
              },
            ],
          },
        },
      });
    }
    if (input.query.includes("reservePluginInstance")) {
      expectExtensionOperation(input, release);
      expect(input.variables).toMatchObject({ workspaceId, symbol: "Station" });
      return route.fulfill({
        json: { data: { reservePluginInstance: provisioned } },
      });
    }
    if (
      input.query.includes("pengoloModels") &&
      !input.query.includes("pengoloIdentity")
    ) {
      return route.fulfill({
        json: {
          data: {
            pengoloModels: {
              defaultModel: "fixture",
              models: [
                {
                  alias: "fixture",
                  model: "fixture",
                  provider: "fixture",
                  reasoningEfforts: ["medium"],
                },
              ],
            },
          },
        },
      });
    }
    if (input.query.includes("sendPengolo(")) {
      expect(input.variables.input).toMatchObject({
        temporary: true,
        pluginContext: {
          capabilityId: release.capabilityId,
          version: release.version,
          revision: release.revision,
          workspaceId,
          instanceId: instance.instance_id,
          facts: {
            selectedFields: ["serial"],
            consent: true,
            expectedRevision: 7,
            expectedDigest: definition.sha256,
          },
        },
      });
      expect(JSON.stringify(input.variables)).not.toContain(
        instance.body.fields.serial,
      );
      return route.fulfill({
        json: {
          data: {
            sendPengolo: {
              chat: { id: "a".repeat(32) },
              generation: {
                id: "b".repeat(32),
                data: { chatId: "a".repeat(32) },
              },
            },
          },
        },
      });
    }
    if (input.query.includes("pengoloEvents(")) {
      return route.fulfill({
        json: {
          data: {
            pengoloEvents: {
              generationId: "b".repeat(32),
              events: [],
              status: "completed",
              message: {
                id: "response",
                role: "assistant",
                generationId: "b".repeat(32),
                text: "Temporary answer",
              },
              chatUpdatedAt: 1,
              chatRevision: 1,
            },
          },
        },
      });
    }
    if (input.query.includes("pengoloLibrary(")) {
      return route.fulfill({
        json: {
          data: {
            pengoloLibrary: {
              items: [
                {
                  id: documentId,
                  ownerId: "reader",
                  projectId: null,
                  data: {
                    name: "Field notes",
                    status: "ready",
                    temporarySession: null,
                  },
                },
              ],
              after: null,
            },
          },
        },
      });
    }
    if (input.query.includes("documentSearch(")) {
      expect(input.variables.input).toEqual({
        query: "weather",
        mode: "hipporag2",
        includeEskg: true,
        limit: 8,
        pluginContext: {
          capabilityId: release.capabilityId,
          version: release.version,
          revision: release.revision,
          workspaceId,
          instanceId: instance.instance_id,
        },
      });
      return route.fulfill({
        json: {
          data: {
            documentSearch: {
              engine: "hipporag2",
              warnings: [],
              embeddingProfile: "approved",
              hits: [
                {
                  file: { id: documentId },
                  sourceId: documentId,
                  sourceChecksum: "sha",
                  unitId: "unit",
                  text: "Weather observations",
                  page: 1,
                  start: 1,
                  end: 21,
                  eskgRefs: [],
                },
              ],
            },
          },
        },
      });
    }
    const commit = input.query.includes("commitPluginInstance");
    if (!commit && !input.query.includes("pluginContext"))
      return route.fulfill({ json: { data: {} } });
    expectExtensionOperation(input, release);
    expect(input.variables.workspaceId).toBe(workspaceId);
    const request = parseObject(input.variables.request);
    if (commit && request.expected_revision === 0) {
      expect(request.instance_id).toBe(provisioned);
      expect(request.body).toMatchObject({ documents: [documentId] });
      return route.fulfill({
        json: { errors: [{ extensions: { code: "INSTANCE_INVALID" } }] },
      });
    }
    if (commit) {
      expect(request).toMatchObject({
        definition,
        instance_id: instance.instance_id,
        expected_revision: 7,
        body: {
          fields: { serial: "9007199254740994", notes: "Rain\nWind" },
          documents: [documentId],
        },
      });
      instance.body.fields.serial = "9007199254740994";
      instance.revision++;
      return route.fulfill({
        json: { data: { commitPluginInstance: JSON.stringify(instance) } },
      });
    }
    const response =
      request.operation === "describe"
        ? { definition, schema }
        : request.operation === "context"
          ? { version: 1, instances: [instance] }
          : [instance];
    return route.fulfill({
      json: { data: { pluginContext: JSON.stringify(response) } },
    });
  });
  let creating = false;
  await page.route("**/plugin-vault/v1", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      capability_id: release.capabilityId,
      version: release.version,
      installation_id: release.revision,
      workspace_id: workspaceId,
      resource_id: creating ? provisioned : instance.instance_id,
      slot: "station_key",
      command: {
        operation: "create",
        value: creating
          ? JSON.stringify({ username: "reader", password: "synthetic-value" })
          : "synthetic-value",
      },
    });
    return route.fulfill({ json: { reference: provisioned, revision: 1 } });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Upload to pipeline" }).click();
  const staging = page.getByRole("dialog", { name: "Upload a resource" });
  await staging.getByRole("combobox", { name: "Destination" }).click();
  await expect(page.getByRole("option", { name: /Reports/ })).toBeVisible();
  await expect(
    page.getByRole("option", { name: /Old version|Other plugin/ }),
  ).toHaveCount(0);
  await page.getByRole("option", { name: /Reports/ }).click();
  await staging.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("textbox", { name: "Workspace ID" }).fill(workspaceId);
  await page.getByRole("button", { name: "Load records" }).click();
  const table = page.getByRole("table", { name: "Station" });
  await expect(table).toContainText("9007199254740993");
  await expect(table.getByRole("link")).toHaveAttribute(
    "href",
    "/pengolo/files/" + documentId,
  );
  await page.setViewportSize({ width: 390, height: 820 });
  await table.getByRole("button", { name: "Related records" }).click();
  await expect(
    page.getByRole("heading", { name: "Related records" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Ask Pengolo" }).click();
  await page
    .getByRole("textbox", { name: "Question for Pengolo" })
    .fill("Compare records");
  const share = page.getByRole("checkbox", {
    name: /serial.*9007199254740993/,
  });
  await expect(share).not.toBeChecked();
  await share.check();
  const send = page.getByRole("button", { name: "Send question" });
  await expect(send).toBeDisabled();
  await page.getByRole("checkbox", { name: /I agree to share/ }).check();
  await send.click();
  await expect(page.getByText("Temporary answer")).toBeVisible();
  await expect(share).not.toBeChecked();
  await page.getByRole("button", { name: "Search linked documents" }).click();
  await page.getByRole("textbox", { name: "Document query" }).fill("weather");
  await page.getByRole("button", { name: "Search with HippoRAG" }).click();
  await expect(page.getByText("Weather observations")).toBeVisible();
  await page.getByRole("button", { name: "Manage vault" }).click();
  const secret = page.getByLabel("Private value");
  await secret.fill("synthetic-value");
  await page.getByRole("button", { name: "Store in vault" }).click();
  await expect(page.getByText(provisioned)).toBeVisible();
  await expect(secret).toHaveValue("");
  await page.getByRole("button", { name: "New record" }).click();
  const id = page.getByRole("textbox", { name: "Record ID" });
  await page.getByRole("button", { name: "Reserve record ID" }).click();
  await expect(id).toHaveValue(provisioned);
  creating = true;
  await page.getByRole("button", { name: "Manage vault" }).click();
  await page
    .getByRole("checkbox", { name: "Store a username and password" })
    .check();
  await page
    .getByRole("textbox", { name: "Connector username" })
    .fill("reader");
  await secret.fill("synthetic-value");
  await page.getByRole("button", { name: "Store in vault" }).click();
  await expect(page.getByText(provisioned, { exact: true })).toBeVisible();
  await expect(secret).toHaveValue("");
  await page.getByRole("button", { name: "Choose from Library" }).click();
  await page.getByRole("button", { name: /Field notes/ }).click();
  await expect(
    page.getByRole("textbox", { name: "Linked documents" }),
  ).toHaveValue(documentId);
  await page.getByLabel("serial", { exact: true }).fill("45");
  await page.getByRole("button", { name: "Save record" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(id).toHaveValue(provisioned);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await table.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("serial", { exact: true }).fill("9007199254740994");
  await page.getByLabel("notes", { exact: true }).fill("Rain\nWind");
  await page.getByRole("button", { name: "Save record" }).click();
  await expect(table).toContainText("9007199254740994");
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  approved = false;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(table).toHaveCount(0);
  await expect(page.getByText("9007199254740994")).toHaveCount(0);
});

test("certified knowledge rechecks a saved proof and clears it on denial", async ({
  page,
}) => {
  const path = "/extensions/weather/measurements";
  await installExtensionShell(page, weatherRoutes);
  const release = {
    ...weatherExtension,
    installationId: "66e1fe70-cdef-4574-98de-99fadd46641d",
    installationVersion: "0.1",
    frontend: {
      version: 1,
      permission: "ingest",
      actions: [],
      entries: [
        {
          id: "measurements",
          kind: "page",
          title: "Measurements",
          route: path,
        },
      ],
      business_context: {
        version: 1,
        ontology_id: "fixture.network",
        roots: ["Graph"],
        relations: [],
        documents: false,
        max_nodes: 8,
      },
    },
  };
  const definition = {
    ontology_id: "fixture.network",
    module_version: "1.0.0",
    generation: "a".repeat(32),
    sha256: "f".repeat(64),
    source_revision: "r1",
    symbol: "Graph",
    kind: "entity",
  };
  const schema = {
    name: definition.symbol,
    kind: definition.kind,
    properties: [{ name: "observations", type_name: "String" }],
    roles: [],
  };
  const instance = {
    tenant_id: "lab",
    actor_id: "reader",
    installation_id: release.installationId,
    workspace_id: release.installationId,
    instance_id: "f7522106-eb73-4e16-bd50-9812ff071cce",
    state: "active",
    revision: 7,
    definition,
    body: {
      fields: {
        observations: JSON.stringify([
          { predicate: "Edge", arguments: ["A", "B"], refuted: false },
        ]),
      },
      roles: {},
      documents: [],
      assertions: [],
    },
  };
  const result = {
    status: "supported",
    revision: "7",
    proof: "cHJvb2Y",
    certificate: "Y2VydA",
  };
  const updated = {
    status: "unknown",
    revision: "8",
    proof: "dHdv",
    certificate: "bmV3",
  };
  let attempts = 0;
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("lab", "reader") }),
  );
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const discovery = extensionQuery(route, input, [release]);
    if (discovery) return discovery;
    if (input.query.includes("commitPluginInstance")) {
      expectExtensionOperation(input, release);
      expect(parseObject(input.variables.request)).toMatchObject({
        instance_id: instance.instance_id,
        expected_revision: 7,
        body: { fields: { observations: "[]" } },
      });
      instance.revision = 8;
      instance.body.fields.observations = "[]";
      return route.fulfill({
        json: { data: { commitPluginInstance: JSON.stringify(instance) } },
      });
    }
    if (!input.query.includes("pluginContext"))
      return route.fulfill({ json: { data: {} } });
    expectExtensionOperation(input, release);
    expect(input.variables.workspaceId).toBe(release.installationId);
    const request = parseObject(input.variables.request);
    if (request.operation === "knowledge") {
      expect(request).toEqual({
        operation: "knowledge",
        expected_revision: String(instance.revision),
        instance_id: instance.instance_id,
        program: "Paths",
        predicate: "Reach",
        arguments: ["A", "B"],
        ...(attempts === 1
          ? { proof: result.proof }
          : attempts === 2
            ? { previous_proof: result.proof }
            : attempts === 3
              ? { proof: updated.proof }
              : {}),
      });
      attempts++;
      if (attempts === 4)
        return route.fulfill({
          json: {
            errors: [
              {
                message: "hidden diagnosis",
                extensions: { code: "FORBIDDEN" },
              },
            ],
          },
        });
      return route.fulfill({
        json: {
          data: {
            pluginContext: JSON.stringify(attempts === 3 ? updated : result),
          },
        },
      });
    }
    const response =
      request.operation === "describe"
        ? { definition, schema }
        : request.operation === "context"
          ? { version: 1, instances: [instance] }
          : [instance];
    return route.fulfill({
      json: { data: { pluginContext: JSON.stringify(response) } },
    });
  });
  await page.goto(path);
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await button("Load records").click();
  await button("Related records").click();
  await button("Check a conclusion").click();
  await page.getByRole("textbox", { name: "Rule program" }).fill("Paths");
  await page.getByRole("textbox", { name: "Predicate" }).fill("Reach");
  const values = page.getByRole("textbox", { name: "Arguments" });
  await values.fill("A,,B");
  await expect(button("Evaluate")).toBeDisabled();
  await values.fill("A, B");
  await button("Evaluate").click();
  const outcome = page.getByText("Supported by the evidence.", { exact: true });
  await expect(outcome).toBeVisible();
  await page.setViewportSize({ width: 390, height: 820 });
  await button("Recheck saved proof").click();
  await expect(
    page.getByText("Saved proof verified for revision 7."),
  ).toBeVisible();
  await expect(outcome).toBeVisible();
  await button("Edit").click();
  await page.getByLabel("observations", { exact: true }).fill("[]");
  await button("Save record").click();
  await button("Related records").click();
  await button("Check a conclusion").click();
  await expect(outcome).toHaveCount(0);
  await button("Update from revision 7").click();
  const unknown = page.getByText(
    "Neither support nor refutation was derived for this revision.",
    { exact: true },
  );
  await expect(unknown).toBeVisible();
  await button("Recheck saved proof").click();
  await expect(unknown).toHaveCount(0);
  await expect(button("Related records")).toHaveCount(0);
  await expect(outcome).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(
    /hidden diagnosis|cHJvb2Y|Y2VydA|Neither support/,
  );
  expect(attempts).toBe(4);
});

test("a study compares approved runs locally and shows scientific changes", async ({
  page,
}) => {
  await installExtensionShell(page, weatherRoutes);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("station_a", "reader") }),
  );
  const name = { en: "Rain", fr: "Pluie" };
  const first = { id: "a", name, note: name, values: [0, 1] };
  const second = {
    ...first,
    id: "b",
    name: { en: "Storm", fr: "Orage" },
    values: [4, 3],
  };
  const study = {
    id: "weather",
    title: name,
    context: name,
    assumptions: name,
    unit: name,
    source: name,
    uncertainty: name,
    linear: true,
    periods: ["Q1", "Q2"],
    runs: [first, second],
    details: [{ name, values: [name, second.name] }],
  };
  const path = "/extensions/weather/measurements";
  const release = {
    ...weatherExtension,
    frontend: {
      version: 1,
      permission: "view",
      actions: [],
      entries: [
        {
          id: "lab",
          kind: "page",
          title: "Laboratory",
          route: path,
          studies: [
            study,
            {
              ...study,
              id: "clouds",
              title: { en: "Cloud cover", fr: "Nébulosité" },
            },
          ],
        },
      ],
    },
  };
  let calls = 0;
  let approved = true;
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    if (input.query.includes("extensionOperation")) calls++;
    return (
      extensionQuery(route, input, approved ? [release] : []) ??
      route.fulfill({ json: { data: {} } })
    );
  });
  await page.goto(path);
  const scale = page.getByRole("spinbutton", { name: /Impulse multiplier/ });
  await expect(scale).toBeVisible();
  await page
    .getByRole("button", { name: "Quick search or actions..." })
    .click();
  const palette = page.getByRole("dialog", { name: "Search Galadril" });
  await palette
    .getByRole("combobox", { name: "Search Galadril" })
    .fill("cloud cover");
  await palette.getByRole("option", { name: /Cloud cover/ }).click();
  await expect(
    page.getByRole("heading", { name: "Cloud cover" }),
  ).toBeVisible();
  await scale.fill("-2");
  await expect(
    page.getByRole("cell", { name: "-7", exact: true }),
  ).toBeVisible();
  await scale.fill("3");
  await expect(page.getByRole("table")).toHaveCount(0);
  await page.getByRole("button", { name: "Reset comparison" }).click();
  const expert = page.getByRole("checkbox", { name: "Scientific mode" });
  await expert.focus();
  await page.keyboard.press("Space");
  await expect(
    page.getByText("Changed", { exact: false }).first(),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 820 });
  await expect(page.getByRole("table")).toHaveCount(2);
  expect(
    await page
      .locator(".studio-extension-page")
      .evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  ).toBe(true);
  const specifications = page.getByRole("region", {
    name: "Specification and evidence",
  });
  await expect(specifications).toBeVisible();
  expect(
    await specifications.evaluate(
      (node) => node.scrollWidth > node.clientWidth,
    ),
  ).toBe(true);
  await specifications.focus();
  await page.keyboard.press("ArrowRight");
  await expect
    .poll(() => specifications.evaluate((node) => node.scrollLeft))
    .toBeGreaterThan(0);
  approved = false;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(page.getByRole("table")).toHaveCount(0);
  await expect(scale).toHaveCount(0);
  await expect(page.getByText("Cloud cover", { exact: true })).toHaveCount(0);
  expect(calls).toBe(0);
});

test("document profile keeps identity and layout in the selected record vault", async ({
  page,
}) => {
  await installExtensionShell(page, weatherRoutes);
  const fields = [
    { id: "display_name", label: "Owner name", type: "text", required: true },
    { id: "office", label: "Registered office", type: "text", required: true },
    {
      id: "show_ids",
      label: "Print identifiers",
      type: "boolean",
      default: false,
    },
  ];
  const release = {
    ...weatherExtension,
    installationId: "66e1fe70-cdef-4574-98de-99fadd46641d",
    installationVersion: "0.1",
    frontend: {
      version: 1,
      permission: "view",
      actions: [],
      entries: [
        {
          id: "station",
          kind: "page",
          title: "Stations",
          route: "/extensions/weather/measurements",
        },
        {
          id: "document_profile",
          kind: "settings",
          title: "Printed reports",
          route: "/settings/document_profile",
          target: "station",
          fields,
        },
      ],
      business_context: {
        version: 1,
        ontology_id: "fixture.weather",
        roots: ["Station"],
        relations: [],
        documents: true,
        max_nodes: 12,
        vault: fields.map(({ id }) => ({
          slot: id,
          kind: "private",
          purposes: ["create", "update", "document_inject"],
          retention_days: 7,
        })),
      },
    },
  };
  const definition = {
    ontology_id: "fixture.weather",
    module_version: "1.0.0",
    generation: "a".repeat(32),
    sha256: "f".repeat(64),
    source_revision: "r1",
    symbol: "Station",
    kind: "entity",
  };
  const schema = {
    name: "Station",
    kind: "entity",
    properties: [{ name: "serial", type_name: "String" }],
    roles: [],
  };
  const rows = [
    "be3272bf-c9c3-462b-a2f4-893c89b800a2",
    "f7522106-eb73-4e16-bd50-9812ff071cce",
  ].map((id, i) => ({
    tenant_id: "lab",
    actor_id: "reader",
    installation_id: release.installationId,
    workspace_id: release.installationId,
    definition,
    instance_id: id,
    revision: 7,
    state: "active",
    body: {
      fields: { serial: i ? "South" : "North" },
      roles: {},
      documents: [],
      assertions: [],
    },
  }));
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("lab", "reader") }),
  );
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    expect(JSON.stringify(input)).not.toMatch(/private-owner|private-office/);
    expect(input.query).not.toContain("extensionOperation");
    const catalog =
      extensionQuery(route, input, [release]) ??
      extensionMarketplace(route, input, [release]);
    if (catalog) return catalog;
    if (!input.query.includes("pluginContext"))
      return route.fulfill({ json: { data: {} } });
    const request = parseObject(input.variables.request);
    return route.fulfill({
      json: {
        data: {
          pluginContext: JSON.stringify(
            request.operation === "describe" ? { definition, schema } : rows,
          ),
        },
      },
    });
  });
  const commands: unknown[] = [];
  await page.route("**/plugin-vault/v1", (route) => {
    expect(route.request().method()).toBe("POST");
    commands.push(route.request().postDataJSON());
    return route.fulfill({
      json: {
        reference: "5ad7a4da-c1db-4c64-976b-abfa52409fc0",
        revision: commands.length === 4 ? 2 : 1,
      },
    });
  });
  await page.goto(configurationPath(release, "document_profile"));
  const owner = page.getByLabel("Owner name");
  await page.getByRole("button", { name: "Load records" }).click();
  await expect(owner).toHaveCount(0);
  await page.getByRole("button", { name: /South/ }).click();
  await owner.fill("private-owner");
  await page.getByRole("button", { name: "Store in vault" }).first().click();
  await expect(owner).toHaveValue("");
  const office = page.getByLabel("Registered office");
  await office.fill("private-office");
  const save = page.getByRole("button", { name: "Store in vault" });
  await expect(save).toHaveCount(2);
  await save.first().click();
  await expect(office).toHaveValue("");
  await expect(save).toHaveCount(1);
  const toggle = page.getByRole("checkbox", { name: "Print identifiers" });
  await expect(toggle).not.toBeChecked();
  await toggle.check();
  await page.getByRole("button", { name: "Store in vault" }).last().click();
  await expect(page.getByRole("button", { name: "Replace value" })).toHaveCount(
    3,
  );
  await toggle.uncheck();
  await page.getByRole("button", { name: "Replace value" }).last().click();
  await expect.poll(() => commands.length).toBe(4);
  const scope = {
    resource_id: rows[1]?.instance_id,
    workspace_id: release.installationId,
  };
  expect(commands).toMatchObject([
    {
      ...scope,
      slot: "display_name",
      command: { operation: "create", value: "private-owner" },
    },
    {
      ...scope,
      slot: "office",
      command: { operation: "create", value: "private-office" },
    },
    {
      ...scope,
      slot: "show_ids",
      command: { operation: "create", value: "true" },
    },
    {
      ...scope,
      slot: "show_ids",
      command: { operation: "update", revision: 1, value: "false" },
    },
  ]);
  await owner.fill("unsaved");
  await page.getByRole("button", { name: /North/ }).click();
  await expect(owner).toHaveValue("");
  await expect(page.getByRole("button", { name: "Replace value" })).toHaveCount(
    0,
  );
  await page.getByLabel("Workspace ID").fill("");
  await expect(owner).toHaveCount(0);
});

test("linked proceedings require separate review and erase revoked results", async ({
  page,
}) => {
  await installExtensionShell(page, weatherRoutes);
  const path = "/extensions/weather/measurements";
  const installation = "66e1fe70-cdef-4574-98de-99fadd46641d";
  const a = "be3272bf-c9c3-462b-a2f4-893c89b800a2";
  const b = "f7522106-eb73-4e16-bd50-9812ff071cce";
  const link = "ca3272bf-c9c3-462b-a2f4-893c89b800a2";
  const release = {
    ...weatherExtension,
    installationId: installation,
    installationVersion: "0.1",
    frontend: {
      version: 1,
      permission: "view",
      actions: [],
      entries: [
        { id: "proceeding", kind: "page", title: "Proceedings", route: path },
      ],
      business_context: {
        version: 1,
        ontology_id: "law.core",
        roots: [
          "Proceeding",
          "ProceedingLink",
          "ExhibitReference",
          "WorkDocument",
          "JoinderReview",
          "Court",
          "Party",
          "Position",
          "Exhibit",
        ],
        relations: ["ProceedingCourt", "CaseExhibits", "CasePositions"],
        documents: true,
        max_nodes: 12,
      },
    },
  };
  const definition = (symbol: string) => ({
    ontology_id: "law.core",
    module_version: "0.10.0",
    generation: "a".repeat(32),
    sha256: "f".repeat(64),
    source_revision: "r1",
    symbol,
    kind: release.frontend.business_context.relations.includes(symbol)
      ? "relation"
      : "entity",
  });
  const row = (
    id: string,
    symbol: string,
    fields: Record<string, unknown>,
    revision = 1,
  ) => ({
    tenant_id: "lab",
    actor_id: "reader",
    installation_id: installation,
    workspace_id: installation,
    definition: definition(symbol),
    instance_id: id,
    revision,
    state: "active",
    body: { fields, roles: {}, documents: [], assertions: [] },
  });
  const first = row(a, "Proceeding", { number: "260001" });
  const second = row(b, "Proceeding", { number: "260002", status: "pending" });
  let saved = row(link, "ProceedingLink", {
    source: a,
    target: b,
    kind: "connected_to",
    reason: "shared_document",
    origin: "automatic",
    author: "reader",
    status: "proposed",
    certainty: "medium",
    recorded_at: "2026-01-01T00:00:00.000000000Z",
  });
  const work = row("d13272bf-c9c3-462b-a2f4-893c89b800a2", "WorkDocument", {
    proceeding: a,
    title: "Private chronology",
    stage: "excluded",
    purpose: "chronology",
  });
  const review = row("a13272bf-c9c3-462b-a2f4-893c89b800a2", "JoinderReview", {
    source: a,
    target: b,
    link,
    status: "requested",
  });
  let allowed = true;
  const writes: unknown[] = [];
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("lab", "reader") }),
  );
  await page.route("**/graphql", (route) => {
    const input = graphQL(route.request().postDataJSON());
    const catalog =
      extensionQuery(route, input, [release]) ??
      extensionMarketplace(route, input, [release]);
    if (catalog) return catalog;
    const write = input.query.includes("commitPluginInstance");
    if (!write && !input.query.includes("pluginContext"))
      return route.fulfill({ json: { data: {} } });
    const request = parseObject(input.variables.request);
    const symbol = String(request.symbol);
    const names =
      symbol === "Proceeding"
        ? ["number", "status"]
        : symbol === "WorkDocument"
          ? Object.keys(work.body.fields)
          : symbol === "JoinderReview"
            ? Object.keys(review.body.fields)
            : [...Object.keys(saved.body.fields), "reviewed_by", "reviewed_at"];
    const result =
      request.operation === "describe"
        ? {
            definition: definition(symbol),
            schema: {
              name: symbol,
              kind: definition(symbol).kind,
              properties: [...new Set(names)].map((name) => ({
                name,
                type_name: "String",
              })),
              roles: [],
            },
          }
        : request.operation === "get"
          ? [first, second, saved].find(
              (x) => x.instance_id === request.instance_id,
            )
          : allowed && symbol === "WorkDocument"
            ? [work]
            : allowed && symbol === "JoinderReview" && saved.revision === 2
              ? [review]
              : symbol === "ProceedingLink"
                ? allowed
                  ? [saved]
                  : []
                : symbol === "Proceeding"
                  ? [first]
                  : [];
    if (write) {
      writes.push(request);
      saved = row(
        link,
        "ProceedingLink",
        {
          ...saved.body.fields,
          status: "confirmed",
          reviewed_by: "reader",
          reviewed_at: record(record(request.body).fields).reviewed_at,
        },
        2,
      );
    }
    return route.fulfill({
      json: {
        data: {
          [write ? "commitPluginInstance" : "pluginContext"]: JSON.stringify(
            write ? saved : result,
          ),
        },
      },
    });
  });
  await page.goto(path);
  const click = async (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await click("Load records");
  await click("Edit");
  const area = page.getByRole("region", { name: "Linked proceedings" });
  await expect(area).toContainText("260002");
  await expect(area).toContainText("Private chronology");
  await expect(area).toContainText("Excluded from filing");
  expect(writes).toHaveLength(0);
  await click("Confirm link");
  await expect(area).toContainText("Confirmed");
  await expect(area).toContainText("Requested");
  await expect(area).not.toContainText("Ordered");
  expect(writes).toMatchObject([
    {
      expected_revision: 1,
      instance_id: link,
      body: {
        fields: {
          source: a,
          target: b,
          status: "confirmed",
          reviewed_by: "reader",
        },
        documents: [],
      },
    },
  ]);
  allowed = false;
  await click("Refresh links");
  await expect(area).not.toContainText("260002");
  await expect(area).not.toContainText("Private chronology");
  expect(writes).toHaveLength(1);
});
