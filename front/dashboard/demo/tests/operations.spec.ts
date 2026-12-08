import { expect, test } from "@playwright/test";

test("source lineage connects fixture rows to the same execution", async ({
  page,
}, testInfo) => {
  await page.goto("/explore/sources");
  await page.getByRole("button", { name: "Preview Sales ledger" }).click();
  await expect(
    page.getByRole("heading", { name: "Sales ledger" }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("sources-inspector-desktop.png"),
    animations: "disabled",
  });
  await page.getByRole("link", { name: "Open source details" }).click();
  await page.getByRole("tab", { name: "Data sample" }).click();
  await expect(
    page.getByRole("table", { name: "Sales ledger sample" }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Ingestion history" }).click();
  await page.getByRole("link", { name: "run-1048" }).click();
  await expect(page.getByRole("heading", { name: "run-1048" })).toBeVisible();
  await page.getByRole("button", { name: "Validate records" }).click();
  await expect(
    page.getByRole("heading", { name: "Validate records" }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("operations-gantt-desktop.png"),
  });
  await page.getByRole("tab", { name: "Logs" }).click();
  await expect(
    page.getByRole("table", { name: "Synthetic logs" }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Traces" }).click();
  const trace = page.getByRole("table", {
    name: "Synthetic spans in the sales ingestion trace",
  });
  const rootSpan = trace.getByRole("button", { name: /Sales ingestion/ });
  await expect(
    trace.getByRole("rowheader", { name: "Validate records" }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("operations-trace-desktop.png"),
  });
  await rootSpan.press("Enter");
  await expect(
    trace.getByRole("rowheader", { name: "Validate records" }),
  ).toBeHidden();
});

test("restricted documents never display a sample", async ({ page }) => {
  await page.goto(
    "/explore/sources/supplier-contracts?view=data&document=supplier-addendum",
  );
  await expect(page.getByRole("alert")).toContainText("Restricted source");
  await expect(page.getByRole("heading", { name: "Data sample" })).toHaveCount(
    0,
  );
  await expect(page.getByRole("table")).toHaveCount(0);
  await page.getByRole("tab", { name: "Configuration" }).click();
  await expect(
    page.getByRole("button", { name: "Save local configuration" }),
  ).toHaveCount(0);
});

test("filter runs by outcome and inspect a failed step on mobile", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/operate/runs");
  await page.getByRole("combobox", { name: "Outcome" }).click();
  await page.getByRole("option", { name: "Failed" }).click();
  await expect(page.getByRole("link", { name: "run-1048" })).toHaveCount(0);
  await page.getByRole("link", { name: "run-1047" }).click();
  await page.getByRole("button", { name: "Validate records" }).click();
  await expect(
    page.getByText("Missing order currency in 14 rows."),
  ).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  await page.screenshot({
    path: testInfo.outputPath("operations-gantt-mobile.png"),
    fullPage: true,
  });
});

test("source cadence changes stay in the local demonstration session", async ({
  page,
}) => {
  await page.goto("/explore/sources/sales-ledger?view=configuration");
  await page.getByRole("combobox", { name: "Ingestion cadence" }).click();
  await page.getByRole("option", { name: "Daily" }).click();
  await page.getByRole("button", { name: "Save local configuration" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Configuration saved locally" }),
  ).toContainText("Configuration saved locally");
  await page.getByRole("tab", { name: "Overview" }).click();
  await expect(page.getByText("Daily", { exact: true })).toBeVisible();
});
