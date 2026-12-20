import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import {
  extensionSession,
  installExtensionShell,
} from "./extension-fixture.ts";
import { graphQL } from "./graphql-fixture.ts";

test("provider discovery and credentials stay within the selected scope", async ({
  page,
}) => {
  await installExtensionShell(page, /\/settings\/models(?:\?.*)?$/);
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: extensionSession("studio", "owner") }),
  );
  const reference = "00acf340-92e3-48ca-8494-27f632eb0205";
  const connection = {
    id: "private",
    provider: "tenant-provider",
    credential: reference,
    protocol: "openai_chat",
    endpoint: "https://models.example.org/v1",
    auth: "bearer",
  };
  const profile = {
    version: 1,
    connections: [connection],
    definitions: [],
    deployments: [],
    bindings: [],
  };
  const marker = "synthetic-ui-example";
  await page.route("**/graphql", (route) => {
    expect(route.request().postData()).not.toContain(marker);
    const input = graphQL(route.request().postDataJSON());
    const data = {
      administration: { ssoSettings: { organizationName: "Studio" } },
      modelProfile: JSON.stringify(
        input.variables.platform
          ? { revision: null, profile: null }
          : { revision: "a".repeat(64), profile },
      ),
      discoverProviderModels: JSON.stringify([
        { id: "custom-v2", context: 1024, capabilities: ["generation"] },
      ]),
    };
    return route.fulfill({ json: { data } });
  });
  await page.route("**/model-credentials/v1", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      platform: false,
      connection,
      secret: marker,
    });
    return route.fulfill({ json: { reference, revision: 1 } });
  });
  await page.goto("/settings/models#connections");
  await page.getByRole("button", { name: "Discover models" }).click();
  await expect(page.getByText("custom-v2")).toBeVisible();
  await page.getByRole("button", { name: "Credentials", exact: true }).click();
  const field = page.getByLabel("New credential");
  await field.fill(marker);
  await page.getByRole("button", { name: "Register credential" }).click();
  await expect(page.getByText("Credential reference confirmed.")).toBeVisible();
  await expect(field).toHaveValue("");
  await page.getByRole("link", { name: "Platform settings" }).click();
  await expect(page.getByText("No models configured.")).toBeVisible();
  await expect(page.getByText(/tenant-provider|custom-v2/)).toHaveCount(0);
  await page.getByRole("link", { name: /Models and deployments/ }).click();
  await page.getByLabel("Run locally on Ray").check();
  const runtime = page.getByRole("combobox", { name: /Approved runtime/ });
  await expect(runtime).toHaveText("llama-gguf");
  const capability = page.getByRole("combobox", { name: /Capability/ });
  await capability.click();
  await page.getByRole("option", { name: "embedding" }).click();
  await expect(runtime).toHaveText("qwen3");
  await runtime.click();
  await expect(page.getByRole("option", { name: "qwen3-vl" })).toBeVisible();
  await page.keyboard.press("Escape");
  await capability.click();
  await page.getByRole("option", { name: "ocr" }).click();
  await expect(page.getByLabel("Run locally on Ray")).toBeDisabled();
  await expect(runtime).toHaveCount(0);
});
