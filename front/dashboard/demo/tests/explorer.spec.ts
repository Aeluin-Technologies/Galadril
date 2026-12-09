import { expect, test } from "@playwright/test";

test("the object catalog preserves filter context across graph and evidence views", async ({
  page,
}, info) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/explore/objects?q=Lyon");
  const table = page.getByRole("table", {
    name: "Objects in the current selection",
  });
  await expect(table.getByRole("row")).toHaveCount(2);
  await table
    .getByRole("link", { name: "Open graph for Lyon distribution centre" })
    .click();

  const graph = page.getByRole("region", {
    name: "Scrollable relationship graph",
  });
  await expect(
    graph.getByRole("button", { name: "Industrial relay (Product)" }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Industrial relay", exact: true })
    .click();
  await expect(
    graph.getByRole("button", { name: "Atlas Supply (Supplier)" }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("studio-demo-explorer-graph-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Inspect object" }).click();
  await expect(
    page.getByText("Object identifier", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "View site sales dashboard" }),
  ).toHaveAttribute("href", /\/analyze\/dashboards\/sales-overview\?site=lyon/);
  await page.screenshot({
    path: info.outputPath("studio-demo-explorer-inspector-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Close object inspector" }).click();

  const tabs = page.locator('cds-tabs[aria-label="Explorer views"]');
  await tabs.getByRole("tab", { name: "Timeline" }).click();
  await expect(
    page.getByText("Latent identity", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("listitem")
    .filter({ hasText: "Possible supplier account match" })
    .getByRole("button", { name: "View supporting document" })
    .click();
  await expect(
    page.getByText("Restricted evidence", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Inspect source" }),
  ).toHaveAttribute("href", /\/explore\/sources\/supplier-contracts/);
  await page.screenshot({
    path: info.outputPath("studio-demo-explorer-evidence-desktop.png"),
    fullPage: true,
  });

  await tabs.getByRole("tab", { name: "Objects" }).click();
  await expect(
    page.getByRole("searchbox", { name: "Search objects" }),
  ).toHaveValue("Lyon");
  await expect(table.getByRole("row")).toHaveCount(2);
});

test("saved collections constrain the catalog and render on a narrow viewport", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/explore/objects?q=Lyon");
  await page.getByRole("button", { name: "Save result set" }).click();
  const dialog = page.getByRole("dialog", { name: "Save object collection" });
  await expect(dialog).toHaveAttribute("aria-modal", "true");
  const host = page.locator("cds-modal[open]");
  await host
    .getByRole("textbox", { name: "Collection name" })
    .fill("Lyon review");
  await host.getByRole("button", { name: "Save collection" }).click();
  await page.getByRole("button", { name: "Open Lyon review" }).click();
  await expect(
    page.getByRole("heading", { name: "Lyon review" }),
  ).toBeVisible();
  await expect(page.getByRole("table").getByRole("row")).toHaveCount(2);
  expect(
    await page
      .locator("body")
      .evaluate((body) => body.scrollWidth <= body.clientWidth),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("studio-demo-explorer-catalog-mobile.png"),
    fullPage: true,
  });
});

test("capture the object timeline and its evidence entry point", async ({
  page,
}, info) => {
  await page.goto("/explore/objects?object=lyon&view=timeline");
  await expect(
    page.getByRole("heading", { name: "Relay shipment arrived two days late" }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("studio-demo-explorer-timeline-desktop.png"),
    fullPage: true,
  });
});
