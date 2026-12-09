import { expect, test } from "@playwright/test";

test("the demonstration has four workspaces and keyboard search", async ({
  page,
}) => {
  const productRequests: string[] = [];
  page.on("request", (request) => {
    const { pathname } = new URL(request.url());
    if (/^\/(api|graphql|grpc)(\/|$)/u.test(pathname))
      productRequests.push(pathname);
  });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Meridian Supply" }),
  ).toBeVisible();
  await expect(
    page.getByText("Demonstration workspace", { exact: true }),
  ).toBeVisible();
  await expect(
    page
      .getByRole("navigation", { name: "Studio workspaces" })
      .getByRole("link"),
  ).toHaveCount(4);
  await page.keyboard.press("Control+k");
  const search = page.getByRole("dialog", { name: "Search the demo" });
  const input = search.getByRole("textbox", { name: "Search destinations" });
  await expect(input).toBeFocused();
  await input.fill("plugins");
  await input.press("Enter");
  await expect(page).toHaveURL(/\/build\/plugins$/);
  await expect(search).toBeHidden();
  expect(productRequests).toEqual([]);
});

test("Pengolo opens contextual evidence without leaving the current workspace", async ({
  page,
}) => {
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "Pengolo", exact: true });
  await trigger.click();
  const panel = page.locator("#demo-pengolo-panel");
  const close = panel.getByRole("button", { name: "Close Pengolo" });
  await expect(close).toBeVisible();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(page).toHaveURL(/\/$/);
  await panel.getByRole("link", { name: "Sales ledger" }).click();
  await expect(page).toHaveURL(/\/explore\/sources\/sales-ledger$/);
  await expect(close).toBeHidden();
});

test("mobile navigation keeps the current workspace and main content visible", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(
    page.getByRole("main").getByRole("link", { name: /^Registry/ }),
  ).toBeVisible();
  expect(
    await page
      .locator("body")
      .evaluate((body) => body.scrollWidth <= body.clientWidth),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("studio-demo-home-mobile.png"),
    fullPage: true,
  });
});

test("capture the demonstration landing page", async ({ page }, info) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Meridian Supply" }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("studio-demo-home-desktop.png"),
    fullPage: true,
  });
});
