import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import { parseObject } from "../shared/records.ts";
import {
  configurationPath,
  expectExtensionOperation,
  extensionMarketplace,
  extensionQuery,
  extensionSession,
  installExtensionShell,
  utilsExtension,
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
  const email = await utilsExtension();
  let nextTenant = "station_a";
  let admittedTenant = nextTenant;
  let utilsActive = false;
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
    const releases = utilsActive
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
    if (!utilsActive || !canOperate) {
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
    name: "Utils",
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
  utilsActive = true;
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
  await search.fill("utils.input.email");
  await expect(shortcut).toContainText("utils.input.email");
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

  utilsActive = false;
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
