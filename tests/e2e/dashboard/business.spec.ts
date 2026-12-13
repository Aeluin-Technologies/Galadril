import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { cookies, record as object, stringField } from "./wire.ts";

test.use({ actionTimeout: 15_000, navigationTimeout: 30_000 });

const fixture = object(JSON.parse(readFileSync("live-fixture.json", "utf8")));

test("capture the installed ontology and authenticated trial", async ({
  context,
  page,
}) => {
  const trial = stringField(fixture.trial);
  const chat = stringField(fixture.chat);
  if (!/^trial-[123]$/.test(trial) || !/^[a-f0-9]{32}$/.test(chat))
    throw new Error("Invalid trial coordinates");
  await context.addCookies(cookies(fixture.cookies));
  await page.goto(`/pengolo/${chat}`);
  await expect(page.locator(".p-composer")).toBeVisible();
  await expect(page.locator(".p-message.assistant").last()).toContainText(/\S/);
  await page.screenshot({ path: `/tmp/results/${trial}-pengolo.png` });
  await page.goto("/ontology");
  await expect(
    page.getByText(/Legal case foundations|law\.socle/).first(),
  ).toBeVisible();
  await page.screenshot({ path: `/tmp/results/${trial}-studio.png` });
});
