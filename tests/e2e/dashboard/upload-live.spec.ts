import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { cookies, record } from "./wire.ts";

const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));

test("a mixed selection admits only verified files through the public origin", async ({
  page,
  context,
}) => {
  await context.addCookies(cookies(fixture.cookies));
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pengolo/library");
  const library = page.getByRole("region", { name: "File library" });
  const upload = library.getByRole("button", {
    name: "Upload files",
    exact: true,
  });
  await expect(upload).toBeVisible({ timeout: 30000 });
  const selections = [
    {
      name: "First note.txt",
      buffer: Buffer.from("Synthetic observation one."),
    },
    {
      name: "Second note.txt",
      buffer: Buffer.from("Synthetic observation two."),
    },
    { name: "Rejected.txt", buffer: Buffer.from("<script>blocked</script>") },
  ].map((item) => ({ ...item, mimeType: "text/plain" }));
  const pending = new Set(
    selections.map(({ buffer }) =>
      createHash("sha256").update(buffer).digest("base64"),
    ),
  );
  const observed: Promise<boolean>[] = [];
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (
      response.request().method() !== "PUT" ||
      !url.pathname.startsWith("/staging/")
    )
      return;
    observed.push(
      response
        .request()
        .allHeaders()
        .then(
          (headers) =>
            url.origin === new URL(page.url()).origin &&
            response.ok() &&
            !("cookie" in headers || "authorization" in headers) &&
            headers["content-type"] === "text/plain" &&
            headers["if-none-match"] === "*" &&
            pending.delete(headers["x-amz-checksum-sha256"] ?? ""),
        ),
    );
  });
  const start = Date.now();
  await upload.focus();
  const [dialog] = await Promise.all([
    page.waitForEvent("filechooser"),
    upload.press("Enter"),
  ]);
  await dialog.setFiles(selections);
  const transfers = page.getByRole("region", { name: "File transfers" });
  const toggle = transfers.getByRole("button", { name: /Transfers/ });
  await toggle.press("Enter");
  await expect(transfers.getByRole("alert")).toBeVisible({ timeout: 60000 });
  await expect(
    transfers
      .getByRole("listitem")
      .filter({ hasText: "Rejected.txt" })
      .getByRole("alert"),
  ).toBeVisible();
  for (const name of ["First note.txt", "Second note.txt"]) {
    await expect(library.getByText(name, { exact: true })).toBeVisible({
      timeout: 60000,
    });
  }
  expect(await Promise.all(observed)).toEqual([true, true, true]);
  expect(pending.size).toBe(0);
  console.log(`Three file decisions in ${Date.now() - start} ms`);
  const result = await new AxeBuilder({ page })
    .include('[aria-label="File transfers"]')
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(result.violations.map((item) => item.id)).toEqual([]);
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.reload();
  for (const name of ["First note.txt", "Second note.txt"]) {
    await expect(library.getByText(name, { exact: true })).toBeVisible({
      timeout: 30000,
    });
  }
  await expect(library.getByText("Rejected.txt", { exact: true })).toHaveCount(
    0,
  );
});
