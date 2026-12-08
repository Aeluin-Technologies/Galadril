import { expect, test } from "@playwright/test";

const pages = [
  ["home", "/"],
  ["registry", "/build/registry"],
  ["plugins", "/build/plugins"],
  ["plugin-law", "/build/plugins/law"],
  ["plugin-utils", "/build/plugins/utils"],
  ["plugin-analytics", "/build/plugins/signal-analytics"],
  ["objects", "/explore/objects"],
  ["sources", "/explore/sources"],
  ["source-sales", "/explore/sources/sales-ledger"],
  ["source-inventory", "/explore/sources/inventory-feed"],
  ["source-contracts", "/explore/sources/supplier-contracts"],
  ["source-returns", "/explore/sources/returns-import"],
  ["dashboards", "/analyze/dashboards"],
  ["dashboard-sales", "/analyze/dashboards/sales-overview"],
  ["dashboard-fulfillment", "/analyze/dashboards/fulfillment-overview"],
  ["dashboard-sites", "/analyze/dashboards/site-performance"],
  ["analytics", "/analyze/analytics"],
  ["inference", "/analyze/inference"],
  ["labs", "/analyze/labs"],
  ["lab-causal", "/analyze/labs/causal"],
  ["lab-scenarios", "/analyze/labs/scenarios"],
  ["lab-optimization", "/analyze/labs/optimization"],
  ["runs", "/operate/runs"],
  ["run-1049", "/operate/runs/run-1049"],
  ["run-1048", "/operate/runs/run-1048"],
  ["run-1047", "/operate/runs/run-1047"],
  ["run-1046", "/operate/runs/run-1046"],
] as const;

for (const [name, path] of pages) {
  test(`Studio page audit: ${name}`, async ({ page }, info) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(path);
    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(main.getByRole("heading", { level: 1 })).toBeVisible();
    await expect
      .poll(() =>
        main
          .locator(
            "cds-tile:defined, cds-clickable-tile:defined, cds-tabs:defined, cds-search:defined, cds-inline-notification:defined, cds-tag:defined",
          )
          .count(),
      )
      .toBeGreaterThan(0);
    if (path.startsWith("/analyze/dashboards/"))
      await expect(
        main.getByRole("tab", { name: "View mode", selected: true }),
      ).toBeVisible();
    await page.screenshot({
      path: info.outputPath(`page-${name}-desktop.png`),
      animations: "disabled",
    });

    await page.setViewportSize({ width: 390, height: 844 });
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(391);
    await page.screenshot({
      path: info.outputPath(`page-${name}-mobile.png`),
      animations: "disabled",
    });
    expect(errors).toEqual([]);
  });
}
