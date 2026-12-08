import { expect, test } from "@playwright/test";

test("the inference configuration uses the Carbon form modal on desktop and mobile", async ({
  page,
}, info) => {
  await page.goto("/analyze/inference");
  const trigger = page.getByRole("button", { name: "Configure sample" });
  await trigger.click();
  const modal = page.getByRole("dialog", {
    name: "Configure sample inference",
  });
  await expect(modal).toHaveAttribute("aria-modal", "true");
  const host = page.locator("cds-modal[open]");
  const cancel = host.getByRole("button", { name: "Cancel" });
  await expect(
    host.getByRole("combobox", { name: "Site collection" }),
  ).toBeFocused();
  const save = host.getByRole("button", { name: "Save local configuration" });
  await expect(page.locator("cds-modal[open]")).toHaveCount(1);
  await expect(
    page.locator('cds-modal[open] cds-modal-footer-button[kind="secondary"]'),
  ).toHaveCount(1);
  await expect(
    page.locator('cds-modal[open] cds-modal-footer-button[kind="primary"]'),
  ).toHaveCount(1);
  await host.getByRole("combobox", { name: "Site collection" }).click();
  await expect(host.getByRole("listbox")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(host.getByRole("listbox")).toBeHidden();
  await expect(modal).toBeVisible();
  await host.getByRole("combobox", { name: "Site collection" }).click();
  await host.getByRole("option", { name: /Lyon/ }).click();
  await expect(
    host.getByRole("combobox", { name: "Site collection" }),
  ).toContainText("Lyon");
  await page.screenshot({
    path: info.outputPath("carbon-inference-modal-desktop.png"),
    animations: "disabled",
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(save).toBeInViewport({ ratio: 1 });
  await expect(cancel).toBeInViewport({ ratio: 1 });
  await page.screenshot({
    path: info.outputPath("carbon-inference-modal-mobile.png"),
    animations: "disabled",
  });
  await cancel.click();
  await expect(modal).toBeHidden();
  await expect(trigger).toBeFocused();
});

test("loads a saved sales forecast and compares its backtest", async ({
  page,
}, info) => {
  await page.goto("/analyze/inference");
  await expect(
    page.getByRole("heading", { name: "Inference Studio" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Sales forecast", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "Sales forecast values" }),
  ).toContainText("P90");
  await expect(
    page
      .getByRole("group", { name: "Sales forecast chart" })
      .locator("path.area"),
  ).toHaveAttribute("d", /L.*Z/u);
  await page.screenshot({
    path: info.outputPath("studio-demo-inference-forecast-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("tab", { name: "Compare backtests" }).click();
  await expect(
    page.getByRole("table", { name: "Model backtests" }),
  ).toContainText("Seasonal baseline");
  const catalog = page.getByRole("radiogroup", { name: "Model catalog" });
  const forecast = catalog.getByRole("radio", { name: /Sales forecast/ });
  await expect(forecast).toBeChecked();
  await forecast.focus();
  await page.keyboard.press("ArrowRight");
  await expect(
    catalog.getByRole("radio", { name: /Order classification/ }),
  ).toBeChecked();
  await expect(
    page.getByRole("tab", { name: "Latest result" }),
  ).toHaveAttribute("aria-selected", "true");
  await catalog.locator("cds-radio-tile[value='document-extraction']").click();
  await expect(
    catalog.getByRole("radio", { name: /Document extraction/ }),
  ).toBeChecked();
  await expect(
    page.getByRole("heading", { name: "Document extraction", exact: true }),
  ).toBeVisible();
});

test("loads synthetic alternatives without running a simulation", async ({
  page,
}, info) => {
  await page.goto("/analyze/labs/scenarios");
  await expect(
    page.getByRole("heading", { name: "Scenario Lab" }),
  ).toBeVisible();
  const level = page.getByRole("combobox", { name: "Demand increase" });
  await level.focus();
  await page.keyboard.press("Enter");
  await page.getByRole("option", { name: "+15%" }).click();
  await expect(
    page.getByRole("button", { name: "Load sample results" }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "Load sample results" }).click();
  await expect(
    page.getByRole("table", { name: "Scenario comparison" }),
  ).toContainText("Surge with evening shift");
  await expect(
    page.getByRole("status").filter({ hasText: "Precomputed" }),
  ).toContainText("Surge with evening shift");
  await page.getByRole("combobox", { name: "Reference sample" }).click();
  await page.getByRole("option", { name: "Demand surge", exact: true }).click();
  await expect(
    page.getByRole("columnheader", { name: "Demand surge", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("studio-demo-labs-scenario-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("region", { name: "Scenario inspector" }),
  ).toBeVisible();
  await expect
    .poll(() =>
      page
        .locator("body")
        .evaluate((body) => body.scrollWidth <= body.clientWidth),
    )
    .toBe(true);
  await page.screenshot({
    path: info.outputPath("studio-demo-labs-scenario-mobile.png"),
    fullPage: true,
  });
});

test("distinguishes causal assumptions and ranks seeded optimization alternatives", async ({
  page,
}, info) => {
  await page.goto("/analyze/labs/causal");
  await page.getByRole("button", { name: /Weekly demand/ }).click();
  await expect(
    page.getByRole("region", { name: "Relationship inspector" }),
  ).toContainText("Observed association");
  await page.screenshot({
    path: info.outputPath("studio-demo-labs-causal-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("link", { name: "Optimization Studio" }).click();
  await expect(
    page.getByRole("heading", { name: "Optimization Studio" }),
  ).toBeVisible();
  await page.getByRole("combobox", { name: "Rank by" }).click();
  await page.getByRole("option", { name: "Lowest cost" }).click();
  await expect(
    page
      .getByRole("table", {
        name: "Ranked synthetic optimization recommendations",
      })
      .locator("tbody tr")
      .first(),
  ).toContainText("Stagger inbound appointments");
  await page.screenshot({
    path: info.outputPath("studio-demo-labs-optimization-desktop.png"),
    fullPage: true,
  });
});
