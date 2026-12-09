import { expect, test } from "@playwright/test";

test("review related resources, resolve the conflict and deploy in the demo", async ({
  page,
}, info) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/build/registry");
  await page.getByRole("tab", { name: "Changes", exact: true }).click();
  await page
    .getByRole("button", { name: "Track order provenance across sales" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Resolve conflict" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Validate demo revision" }),
  ).toHaveCount(0);
  await expect(page.locator('[data-change="removed"]')).toContainText(
    "legacySource",
  );
  await expect(page.locator('[data-change="added"]')).toContainText(
    "sourceReference",
  );
  await page.screenshot({
    path: info.outputPath("studio-demo-registry-review-desktop.png"),
    fullPage: true,
  });

  await page.getByRole("button", { name: "Edit draft", exact: true }).click();
  const gol = page.getByRole("textbox", { name: "GOL source" });
  const prepared = await gol.inputValue();
  await gol.fill(prepared.replace("sourceReference", "alternateSource"));
  await expect(
    page.getByText(/Validation is available for prepared demo revisions/),
  ).toBeVisible();
  await gol.fill(prepared);

  await page
    .getByRole("button", { name: "Sales ingestion", exact: true })
    .click();
  await page.getByRole("button", { name: "Structure", exact: true }).click();
  await expect(
    page.getByRole("row", { name: "Legacy review Removed" }),
  ).toBeVisible();
  await expect(
    page.getByRole("row", { name: "Order inspection Added" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Edit draft", exact: true }).click();
  const canvas = page.locator('[data-pipeline-node="normalize"]');
  await expect(canvas).toBeVisible();
  const blockIcon = canvas.locator("svg").first();
  // External editor components must keep their authored icon sizing in the demo.
  await expect
    .poll(() =>
      blockIcon.evaluate((icon) =>
        Number.parseFloat(getComputedStyle(icon).width),
      ),
    )
    .toBeLessThanOrEqual(24);
  await canvas.getByRole("button", { name: /configur/i }).click();
  await expect(
    page.getByRole("heading", { name: "Validate orders" }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("studio-demo-registry-pipeline-desktop.png"),
    fullPage: true,
  });

  await page.getByRole("button", { name: "Record resolution" }).click();
  await page.getByRole("button", { name: "Validate demo revision" }).click();
  await page.getByRole("button", { name: "Publish demo revision" }).click();
  await page.getByRole("button", { name: "Deploy demo revision" }).click();
  await page.getByRole("tab", { name: "Releases", exact: true }).click();
  await expect(page.getByRole("row", { name: /r027.*Deployed/ })).toBeVisible();
});

test("mobile Registry keeps resource search, dependencies and the inspector available", async ({
  page,
}, info) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/build/registry");
  await page
    .getByRole("searchbox", { name: "Find resources" })
    .fill("ingestion");
  await expect(
    page.getByRole("row", { name: /Sales ingestion.*Pipeline/ }),
  ).toBeVisible();
  await expect(page.getByRole("row", { name: /Sales ontology/ })).toHaveCount(
    0,
  );
  await page
    .getByRole("button", { name: "Sales ingestion", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Affected resources" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Sales overview", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Close inspector" }),
  ).toBeInViewport({ ratio: 1 });
  await page.screenshot({
    path: info.outputPath("studio-demo-registry-inspector-mobile.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Close inspector" }).click();
  await page.getByRole("tab", { name: "Dependencies", exact: true }).click();
  await expect(
    page.getByRole("row", {
      name: /Sales ontology.*Sales ingestion.*Sales overview/,
    }),
  ).toBeVisible();
  expect(
    await page
      .locator("body")
      .evaluate((body) => body.scrollWidth <= body.clientWidth),
  ).toBe(true);
});
