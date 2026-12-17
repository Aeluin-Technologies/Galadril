import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { cookies, record, stringField } from "./wire.ts";

test("inspect signed process transitions and activities", async ({
  context,
  page,
}) => {
  const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));
  const query = new URLSearchParams({
    pipeline: stringField(fixture.pipeline),
    step: "infer",
    run: stringField(fixture.run),
  });
  await context.addCookies(cookies(fixture.cookies));
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/analytics?" + query.toString());
  const report = page.locator("[data-process-report]");
  await expect(report.locator("[data-process-flow]")).toBeVisible({
    timeout: 30000,
  });
  const rows = report.locator("[data-process-rows]");
  await expect(rows).toContainText("op0");
  await report.getByRole("combobox", { name: "Process scope" }).click();
  await page.getByRole("option", { name: /^second · 4/ }).click();
  await expect(rows).toContainText("op4");
  await expect(rows).not.toContainText("op0");
  await report
    .getByRole("button", { name: "Upload → Verify", exact: true })
    .click();
  await expect(rows).toContainText("Upload");
  await expect(rows).not.toContainText("Revoke");
  await report
    .getByRole("button", { name: "Save as linked dashboard" })
    .click();
  const link = report.getByRole("link", { name: "Open linked dashboard" });
  await expect(link).toBeVisible({ timeout: 30000 });
  const href = await link.getAttribute("href");
  if (!href || !href.startsWith("/analytics?"))
    throw new Error("Missing linked dashboard");
  const view = report.getByRole("combobox", { name: "Process view" });
  await view.click();
  await page.getByRole("option", { name: "Activities", exact: true }).click();
  for (const name of ["Upload", "Verify", "Revoke"])
    await expect(rows.getByText(name, { exact: true }).first()).toBeVisible();
  await view.click();
  await page.getByRole("option", { name: "Resources", exact: true }).click();
  for (const resource of ["Gateway", "SpiceDB"])
    await expect(
      rows.getByText(resource, { exact: true }).first(),
    ).toBeVisible();
  await view.click();
  await page.getByRole("option", { name: "Object roles", exact: true }).click();
  for (const role of ["created", "protected", "checked", "revoked"])
    await expect(rows.getByText(role, { exact: true }).first()).toBeVisible();
  await expect(rows).toContainText("grant:second");
  await expect(rows).not.toContainText("grant:first");
  await page.goto(href);
  const evidence = page.locator('[data-analytics-widget="evidence"]');
  await expect(evidence).toContainText("Upload", { timeout: 30000 });
  await expect(evidence).not.toContainText("Revoke");
  await expect(page.locator('[data-analytics-widget="flow"]')).toBeVisible();
});
