import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { cookies, record, stringField } from "./wire.ts";

test("inspect estimates and abstention for one immutable study", async ({
  context,
  page,
}) => {
  const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));
  const run = stringField(fixture.run);
  await context.addCookies(cookies(fixture.cookies));
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/analytics");
  await page.getByText("Explore causal studies", { exact: true }).click();
  await page
    .getByRole("textbox", { name: "Study entity", exact: true })
    .fill(stringField(fixture.entity));
  await page.getByLabel("Study run", { exact: true }).fill(run);
  await page.getByRole("button", { name: "Open study" }).click();
  const study = page.locator("[data-study]");
  await expect(study).toContainText(run, { timeout: 30000 });
  const model = study.getByRole("combobox", { name: "Model", exact: true });
  await model.click();
  await page.getByRole("option", { name: "hidden", exact: true }).click();
  await expect(
    study.getByRole("cell", { name: "abstained" }).first(),
  ).toBeVisible();
  await model.click();
  await page.getByRole("option", { name: "adjusted", exact: true }).click();
  await expect(study.getByRole("button", { name: "x → y" })).toBeVisible();
  await study.getByRole("combobox", { name: "Evidence type" }).click();
  await page.getByRole("option", { name: "total", exact: true }).click();
  const row = study.locator("tbody tr");
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("estimated");
  await expect(
    row.getByRole("cell", { name: "30", exact: true }),
  ).toBeVisible();
});
