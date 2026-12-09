import { expect, test } from "@playwright/test";

test("the catalog searches metadata and opens a capability without invoking it", async ({
  page,
}, info) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/build/plugins");
  const search = page.getByRole("searchbox", {
    name: "Search plugins and capabilities",
  });
  await expect(
    page.getByRole("link", { name: "Law", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("plugins-catalog-desktop.png"),
    fullPage: true,
  });
  await search.fill("unknown plugin");
  await expect(
    page.getByRole("heading", { name: "No plugins match" }),
  ).toBeVisible();
  await search.fill("mail");
  await expect(
    page.getByRole("link", { name: "Law", exact: true }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: "Utils", exact: true }).click();
  await page.getByRole("button", { name: "Mail intake" }).click();
  const inspector = page.locator('[data-ui="inspector"]');
  await expect(
    inspector.getByRole("heading", { name: "Mail intake" }),
  ).toBeVisible();
  await expect(inspector.getByText("utils.input.email")).toBeVisible();
  await expect(
    inspector.getByRole("link", { name: "Open in Studio" }),
  ).toHaveAttribute("href", "/explore/sources");
  await page.screenshot({
    path: info.outputPath("plugins-capability-desktop.png"),
    animations: "disabled",
    fullPage: true,
  });
  await inspector.getByRole("button", { name: "Close inspector" }).click();
  await expect(page.getByRole("button", { name: "Mail intake" })).toBeFocused();
});

test("permissions gate edits and saving changes the session catalog", async ({
  page,
}) => {
  await page.goto("/build/plugins/signal-analytics");
  await expect(
    page.getByRole("link", { name: "Utils", exact: true }),
  ).toHaveAttribute("href", "/build/plugins/utils");
  const save = page.getByRole("button", { name: "Save local configuration" });
  const suggest = page.getByRole("checkbox", {
    name: /Include Signal Analytics/,
  });
  await expect(suggest).toBeDisabled();
  await page.getByRole("combobox", { name: "Demo review profile" }).click();
  await page.getByRole("option", { name: "Workspace maintainer" }).click();
  await expect(suggest).toBeEnabled();
  await suggest.check();
  await save.click();
  await expect(
    page.getByText("Configuration saved for this demo session."),
  ).toBeVisible();
  await page.getByRole("link", { name: "All plugins" }).click();
  const tile = page.getByRole("link", {
    name: "Signal Analytics",
    exact: true,
  });
  await expect(page.getByRole("listitem").filter({ has: tile })).toContainText(
    "Suggested",
  );
});

test("the filter rail and tiles reflow on mobile", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/build/plugins");
  await expect(
    page.getByRole("link", { name: "Law", exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: info.outputPath("plugins-catalog-mobile.png"),
    fullPage: true,
  });
  await page.getByRole("link", { name: "Utils", exact: true }).click();
  await page.getByRole("button", { name: "Mail intake" }).focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Mail intake" }),
  ).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: info.outputPath("plugins-capability-mobile.png"),
    animations: "disabled",
    fullPage: true,
  });
});

test("the legal contribution links to the restricted evidence in Object Explorer", async ({
  page,
}) => {
  await page.goto("/build/plugins/law");
  await page.getByRole("button", { name: "Supplier contract review" }).click();
  const link = page.getByRole("link", { name: "Open in Studio" });
  await expect(link).toHaveAttribute(
    "href",
    "/explore/objects?object=atlas-supply&view=evidence&document=supplier-addendum",
  );
  await link.click();
  await expect(
    page.getByRole("heading", { name: "Object & Knowledge Explorer" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", {
      name: "Supplier contract addendum",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByText("Restricted evidence", { exact: true }),
  ).toBeVisible();
});
