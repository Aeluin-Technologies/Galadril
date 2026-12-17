import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { cookies, record, stringList } from "./wire.ts";

test("drill into two signed discoveries and reopen the dashboard", async ({
  context,
  page,
}) => {
  const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));
  const [first, second] = stringList(fixture.keys);
  if (!first || !second) throw new Error("Missing findings");
  await context.addCookies(cookies(fixture.cookies));
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/analytics?id=discoveries");
  const pivot = page.locator('[data-analytics-widget="pivot"]');
  const visible = (text: string) =>
    pivot.getByText(text, { exact: true }).first();
  await expect(visible(first)).toBeVisible({ timeout: 30_000 });
  await expect(visible(second)).toBeVisible();
  await page.getByRole("combobox", { name: "Filter field" }).click();
  await page.getByRole("option", { name: "Region", exact: true }).click();
  await page.getByRole("combobox", { name: "Filter value" }).click();
  await page.getByRole("option", { name: first, exact: true }).click();
  await page.getByRole("button", { name: "Apply selection" }).click();
  await expect(visible(second)).toHaveCount(0);
  await expect(visible(first)).toBeVisible();
  await page.getByRole("button", { name: "Clear selections" }).click();
  await page.reload();
  await expect(visible(second)).toBeVisible({ timeout: 30_000 });
});
