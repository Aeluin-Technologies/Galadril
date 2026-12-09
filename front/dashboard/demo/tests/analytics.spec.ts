import { expect, test } from "@playwright/test";
import { readCssColors, readThemeColor } from "../../../ui/src/testing.ts";

test("geographic and categorical selection updates linked views and can be saved as a collection", async ({
  page,
}, info) => {
  await page.goto("/analyze/analytics");
  const pivot = page.getByRole("table", { name: "Sales pivot" });
  await expect(pivot.getByRole("rowheader", { name: "Lyon" })).toBeVisible();
  await expect(pivot.getByRole("rowheader", { name: "Lille" })).toBeVisible();

  await page.getByRole("button", { name: "Select Lyon on map" }).click();
  await expect(
    page.getByRole("status", { name: "Active analytical scope" }),
  ).toContainText("Lyon");
  await expect(pivot.getByRole("rowheader", { name: "Lille" })).toHaveCount(0);
  const chart = page.getByRole("group", { name: "Sales by product" });
  await expect(chart).toBeVisible();
  const product = await pivot.getByRole("columnheader").nth(1).innerText();
  await chart.locator('[aria-roledescription="bar"]').first().click();
  await expect(
    page.getByRole("status", { name: "Active analytical scope" }),
  ).toContainText(product);
  await expect(pivot.getByRole("columnheader")).toHaveCount(3);

  // The keyboard control exposes the same selection as the chart mark.
  await page
    .getByRole("button", { name: `Filter by ${product}`, exact: true })
    .press("Enter");
  await expect(pivot.getByRole("columnheader")).toHaveCount(5);
  await page
    .getByRole("button", { name: `Filter by ${product}`, exact: true })
    .click();
  await expect(
    page.getByRole("status", { name: "Active analytical scope" }),
  ).toContainText(product);
  await expect(pivot.getByRole("columnheader")).toHaveCount(3);

  await page.getByRole("button", { name: "Save selection" }).click();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(pivot.getByRole("rowheader", { name: "Lille" })).toBeVisible();
  await page.getByRole("button", { name: "Restore saved selection" }).click();
  await expect(pivot.getByRole("rowheader", { name: "Lille" })).toHaveCount(0);
  await page.screenshot({
    path: info.outputPath("studio-demo-linked-analysis-desktop.png"),
    fullPage: true,
  });
  await pivot
    .getByRole("button", { name: "Inspect Lyon distribution centre" })
    .click();
  await expect(
    page.getByRole("link", { name: "Explore this site" }),
  ).toHaveAttribute("href", "/explore/objects?object=lyon&view=table");
  await page.screenshot({
    path: info.outputPath("studio-demo-linked-analysis-provenance.png"),
    fullPage: true,
    animations: "disabled",
  });
});

test("builder changes produce a local revision and declarative configuration", async ({
  page,
}, info) => {
  await page.goto("/analyze/dashboards");
  await page.getByRole("link", { name: "Sales overview" }).click();
  await expect(
    page.getByRole("group", { name: "Monthly revenue" }),
  ).toBeVisible();
  const view = page.getByRole("tab", { name: "View mode" });
  const build = page.getByRole("tab", { name: "Build mode" });
  await expect(view).toHaveAttribute("aria-selected", "true");
  await expect
    .poll(() => readCssColors(view, "border-bottom-color"))
    .toEqual([await readThemeColor(view, "--cds-border-interactive")]);
  await page.screenshot({
    path: info.outputPath("studio-demo-dashboard-consultation.png"),
    fullPage: true,
  });
  await view.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Enter");
  await expect(build).toHaveAttribute("aria-selected", "true");
  await page.getByRole("button", { name: "Add widget" }).click();
  await page.getByRole("button", { name: "Site map", exact: true }).click();
  await page.getByRole("button", { name: "Configure Site map" }).click();
  await page
    .getByRole("textbox", { name: "Widget title" })
    .fill("Sales hot spots");
  await page.screenshot({
    path: info.outputPath("studio-demo-dashboard-construction.png"),
    fullPage: true,
    animations: "disabled",
  });
  await page.getByRole("button", { name: "Apply configuration" }).click();
  await page.getByRole("button", { name: "Save local revision" }).click();
  await page.getByRole("button", { name: "Definition" }).click();
  await expect(
    page.getByRole("region", { name: "Dashboard definition" }),
  ).toContainText('"kind": "map"');
  await expect(
    page.getByRole("region", { name: "Dashboard definition" }),
  ).toContainText("Sales hot spots");
  await page.getByRole("button", { name: "Revision history" }).click();
  await expect(page.getByRole("button", { name: "Revision 3" })).toBeVisible();
});

test("linked analysis reflows without a page-wide horizontal scroll", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/analyze/analytics");
  await expect(
    page.getByRole("heading", { name: "Sales analysis" }),
  ).toBeVisible();
  await expect(
    page.getByRole("group", { name: "Sales by product" }),
  ).toBeVisible();
  await expect(page.getByRole("table", { name: "Sales pivot" })).toBeVisible();
  expect(
    await page
      .locator("body")
      .evaluate((body) => body.scrollWidth <= body.clientWidth),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("studio-demo-linked-analysis-mobile.png"),
    fullPage: true,
  });
});
