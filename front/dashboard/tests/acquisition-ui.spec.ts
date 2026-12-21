import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import {
  extensionSession,
  installExtensionShell,
} from "./extension-fixture.ts";
import { graphQL } from "./graphql-fixture.ts";
import { connector, destination, spec } from "./acquisition-fixture.ts";

for (const width of [1440, 390]) {
  test(`Manage approved data sources at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await installExtensionShell(page, /\/settings\/sources$/);
    await page.route("**/auth/session", (route) =>
      route.fulfill({ json: extensionSession("studio", "owner") }),
    );
    let revision = 0;
    let step = 0;
    const denials = ["SOURCE_QUOTA", "SOURCE_TRANSITION", "SOURCE_UNAVAILABLE"];
    let conflict = true;
    const steps = [
      ["create", "draft", "idle"],
      ["update", "draft", "idle"],
      ["validate", "validated", "idle"],
      ["test", "validated", "testing"],
      ["activate", "active", "running"],
      ["suspend", "suspended", "idle"],
      ["revoke", "revoked", "idle"],
      ["delete", "deleted", "idle"],
    ];
    await page.route("**/graphql", (route) => {
      const { query, variables } = graphQL(route.request().postDataJSON());
      const change = query.includes("changeAcquisitionSource");
      if (change) {
        expect(variables).toEqual({
          id: "weather",
          expectedRevision: String(revision),
          action: steps[step]?.[0],
          ...(revision < 2 ? { spec } : {}),
        });
        const code = denials.shift();
        if (code) {
          const error = {
            message: "private diagnostics",
            extensions: { code },
          };
          return route.fulfill({ json: { errors: [error] } });
        }
        if (conflict && variables.action === "activate") {
          conflict = false;
          const error = {
            message: "private diagnostics",
            extensions: { code: "CONFLICT" },
          };
          return route.fulfill({ json: { errors: [error] } });
        }
        step++;
        if (variables.action !== "test") revision++;
      }
      const current = steps[step - 1];
      const view = {
        revision: String(revision),
        catalog: [
          connector,
          {
            ...connector,
            id: "other",
            title: "Other",
            installed: false,
            authorized: false,
            connections: [],
          },
        ],
        destinations: [{ ...destination, mediaTypes: ["text/csv"] }],
        items:
          current && current[1] !== "deleted"
            ? [
                {
                  id: "weather",
                  state: current[1],
                  status:
                    !change && current[2] === "testing" ? "ready" : current[2],
                  version: String(revision),
                  spec,
                },
              ]
            : [],
      };
      return route.fulfill({
        json: {
          data: {
            administration: { ssoSettings: { organizationName: "Studio" } },
            [change ? "changeAcquisitionSource" : "acquisitionSources"]: view,
          },
        },
      });
    });
    await page.goto("/settings/sources");
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });
    await button("New source").click();
    const choose = async (label: string, value: string) => {
      await page.getByRole("combobox", { name: label, exact: true }).click();
      if (label === "Connector")
        await page
          .getByRole("combobox", { name: "Find a connector" })
          .fill(value);
      await page.getByRole("option", { name: value }).click();
    };
    await choose("Connector", "Other");
    await expect(button("Save draft")).toHaveCount(0);
    await choose("Connector", "Archive");
    await choose("Connection", "lab-files");
    await choose("Data selection", "daily");
    await choose("Pipeline and ontology", "samples");
    await choose("Media type", "text/csv");
    await page.getByLabel("Source ID").fill("weather");
    await page.getByLabel("File name").fill("results.csv");
    await expect(page.getByLabel("Purpose")).toBeDisabled();
    const interval = page.getByLabel(/Interval in seconds/);
    await interval.fill("119");
    await expect(button("Save draft")).toBeDisabled();
    await interval.fill("300");
    await expect(page.getByText(/Storage does not yet enforce/)).toBeVisible();
    await button("Save draft").click();
    await expect(page.getByText(/Source quota reached/)).toBeVisible();
    await button("Save draft").click();
    await expect(page.getByText(/Deleted IDs remain reserved/)).toBeVisible();
    await button("Save draft").click();
    await expect(page.getByText(/Could not save/)).toBeVisible();
    await expect(page.getByText(/private diagnostics/)).toHaveCount(0);
    await expect(page.getByLabel("Purpose")).toHaveValue("science");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    await button("Save draft").click();
    await button("Edit source").click();
    await expect(page.getByLabel("Source ID")).toBeDisabled();
    await expect(page.getByLabel("Purpose")).toHaveValue("science");
    await button("Save draft").click();
    await button("Validate").click();
    await button("Test connection").click();
    await expect(page.getByText("Testing", { exact: true })).toBeVisible();
    await button("Refresh").click();
    await expect(page.getByText("Ready", { exact: true })).toBeVisible();
    await button("Activate").click();
    await expect(page.getByText(/Source settings changed/)).toBeVisible();
    await expect(page.getByText(/private diagnostics/)).toHaveCount(0);
    await button("Refresh").click();
    await button("Activate").click();
    await button("Suspend").click();
    await button("Revoke").click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await button("Cancel").press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(button("Revoke")).toBeFocused();
    for (const action of ["Revoke", "Delete"]) {
      await button(action).click();
      await page
        .getByRole("dialog")
        .getByRole("button", { name: action, exact: true })
        .click();
    }
    await expect(page.getByText("No data sources yet.")).toBeVisible();
    expect(step).toBe(steps.length);
    expect(revision).toBe(steps.length - 1);
  });
}

test("denied acquisition access never renders partial data", async ({
  page,
}) => {
  await installExtensionShell(page, /\/settings\/sources$/);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("studio", "manager") }),
  );
  await page.route("**/graphql", (route) => {
    const { query } = graphQL(route.request().postDataJSON());
    const administration = { ssoSettings: { organizationName: "Studio" } };
    if (!query.includes("acquisitionSources"))
      return route.fulfill({ json: { data: { administration } } });
    return route.fulfill({
      json: {
        errors: [{ message: "private diagnostics" }],
        data: {
          acquisitionSources: {
            revision: "head",
            items: [],
            destinations: [],
            catalog: [connector],
          },
        },
      },
    });
  });
  await page.goto("/settings/sources");
  await expect(page.getByText(/Could not load data sources/)).toBeVisible();
  await expect(page.getByText(/private diagnostics/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "New source" })).toHaveCount(0);
});

test("an inaccessible destination still allows emergency revocation", async ({
  page,
}) => {
  await installExtensionShell(page, /\/settings\/sources$/);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("studio", "manager") }),
  );
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    const change = query.includes("changeAcquisitionSource");
    if (change)
      expect(variables).toEqual({
        id: "weather",
        expectedRevision: "head",
        action: "revoke",
      });
    const item = {
      id: "weather",
      version: change ? "2" : "1",
      state: change ? "revoked" : "validated",
      status: "idle",
      spec: null,
    };
    const view = {
      revision: change ? "next" : "head",
      items: [item],
      catalog: [],
      destinations: [],
    };
    return route.fulfill({
      json: {
        data: {
          administration: { ssoSettings: { organizationName: "Studio" } },
          [change ? "changeAcquisitionSource" : "acquisitionSources"]: view,
        },
      },
    });
  });
  await page.goto("/settings/sources");
  await expect(
    page.getByText(/Destination details are unavailable/),
  ).toBeVisible();
  for (const name of [
    "Edit source",
    "Test connection",
    "Activate",
    "Validate",
  ]) {
    await expect(page.getByRole("button", { name, exact: true })).toHaveCount(
      0,
    );
  }
  await page.getByRole("button", { name: "Revoke", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Revoke", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Delete", exact: true }),
  ).toBeVisible();
});
