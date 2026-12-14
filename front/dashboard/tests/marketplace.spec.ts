import { createHash } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import { record } from "../shared/records.ts";
import {
  extensionSession,
  installExtensionShell,
} from "./extension-fixture.ts";
import { graphQL } from "./graphql-fixture.ts";

const capabilityId = "gallery.source.samples";
const initialVersion = "1.2.0";
const activeRevision = "8d20a162-466c-4c8f-aad9-3a5ab414abb8";
const disabledRevision = "ad148c8f-79d7-445a-8da4-44bf5ea1354e";
const initialDigest = "ab".repeat(32);
const previousDigest = "bc".repeat(32);
const editRevision = "58bcb402-8d75-4de0-bc91-54f3873e3095";
const upgradeRevision = "4ad79f6a-c28b-4926-baae-78896329287d";
const previousVersion = "1.1.0";
type ReleaseState = "available" | "active" | "disabled";

interface Resolution {
  state: ReleaseState;
  revision?: string;
  parameters?: Record<string, unknown>;
}

const installation = {
  version: 1,
  inputs: [
    {
      id: "batch",
      label: "Batch size",
      type: "integer",
      required: true,
      min: 1,
      max: 50,
    },
    {
      id: "mode",
      label: "Mode",
      type: "select",
      required: true,
      options: ["Daily", "Hourly"],
    },
    {
      id: "auditing",
      label: "Record diagnostics",
      type: "boolean",
      required: false,
    },
  ],
  dependencies: [{ capabilityId: "weather.input.station", version: "1.0.0" }],
  outputs: ["Observation report"],
};

const product = {
  name: "Gallery",
  publisher: "Sample Workshop",
  description: "Organize sample observations by collection.",
  category: "Data",
  origin: "community",
  icon: "data",
  compatibility: "Galadril 2.x",
  license: "Apache-2.0",
  features: ["Inspect observation collections"],
  requirements: ["A published collection schema"],
  permissions: ["Read authorized sample observations"],
  dataCategories: ["Collection metadata"],
  destinations: ["None"],
  changelog: ["Adds collection previews"],
  configurationRequired: true,
};

const examples = [
  [
    "weather.input.station",
    "Weather stations",
    "Field Lab",
    "Connect monitoring sites and review temperature measurements.",
    "Sensors",
    "connection",
    "active",
  ],
  [
    "field.report",
    "Field reports",
    "Field Lab",
    "Create a report from observations and their supporting documents.",
    "Documents",
    "document",
    "available",
  ],
  [
    "metrics.summary",
    "Quality indicators",
    "Data Lab",
    "Check collection completeness and compare daily quality metrics.",
    "Analytics",
    "chart",
    "available",
  ],
  [
    "archive.catalog",
    "Archive index",
    "Studio Workshop",
    "Classify documents by collection, source and retention period.",
    "Documents",
    "document",
    "disabled",
  ],
  [
    "observatory.stream",
    "Live observations",
    "Data Lab",
    "Subscribe to measurements from selected monitoring stations.",
    "Sensors",
    "connection",
    "available",
  ],
  [
    "field.calibration",
    "Sensor calibration",
    "Field Lab",
    "Manage calibration intervals and inspect the latest readings.",
    "Sensors",
    "settings",
    "available",
  ],
  [
    "dataset.revisions",
    "Dataset history",
    "Studio Workshop",
    "Compare two revisions of the same collection.",
    "Data",
    "data",
    "active",
  ],
  [
    "sampling.chart",
    "Sampling trends",
    "Sample Workshop",
    "Track changes in observation frequency by site and date.",
    "Analytics",
    "chart",
    "available",
  ],
] as const;

const catalog = (
  releases: ReadonlyMap<string, Resolution>,
  canManage: boolean,
  readme: object,
  configurable: boolean,
) => [
  ...[initialVersion, previousVersion].map((version) => {
    const current = releases.get(version);
    return {
      capabilityId,
      version,
      releaseSha256:
        version === initialVersion ? initialDigest : previousDigest,
      state: current?.state ?? "available",
      canManage,
      revision: current?.revision ?? null,
      ...(current && !configurable
        ? { installationId: activeRevision, installationVersion: version }
        : {}),
      ...(canManage && current?.parameters
        ? { parameters: current.parameters }
        : {}),
      marketplace: {
        ...product,
        ...(version === initialVersion ? readme : {}),
        ...(configurable ? { installation } : {}),
      },
    };
  }),
  ...examples.map(
    ([id, name, publisher, description, category, icon, status], index) => ({
      capabilityId: id,
      releaseSha256: index.toString(16).repeat(64),
      version: "1.0.0",
      state: status,
      canManage,
      revision:
        status === "available" ? null : activeRevision.slice(0, -1) + index,
      marketplace: {
        name,
        publisher,
        description,
        category,
        icon,
        origin: publisher === "Field Lab" ? "third_party" : "community",
        configurationRequired: false,
      },
    }),
  ),
];

interface PendingArchive {
  pluginId: string;
  version: string;
  sha256: string;
}

const enroll = async (
  page: Page,
  {
    canManage = true,
    readme = {},
    configurable = false,
    pendingArchives,
  }: {
    canManage?: boolean;
    readme?: object;
    configurable?: boolean;
    pendingArchives?: () => readonly PendingArchive[];
  } = {},
) => {
  const releases = new Map<string, Resolution>();
  const mutations: Record<string, unknown>[] = [];
  const operations: string[] = [];
  let catalogReads = 0;
  await installExtensionShell(page, /\/marketplace(?:\?.*)?$/);
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: extensionSession("observations", canManage ? "admin" : "reader"),
    }),
  );
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("pluginMarketplace")) {
      catalogReads++;
      if (pendingArchives) {
        expect(query).toContain("StudioMarketplace");
        expect(query).toContain("pendingPluginArchives");
      }
      return route.fulfill({
        json: {
          data: {
            canImportPlugin: canManage,
            pendingPluginArchives: pendingArchives?.() ?? [],
            pluginMarketplace: JSON.stringify(
              catalog(releases, canManage, readme, configurable),
            ),
          },
        },
      });
    }
    if (query.includes("setExecutableCapabilityActivation")) {
      expect(query).toMatch(
        /administration\s*\{\s*setExecutableCapabilityActivation/,
      );
      const input = record(variables.input);
      mutations.push(input);
      if (!canManage)
        return route.fulfill({
          json: { errors: [{ extensions: { code: "FORBIDDEN" } }] },
        });
      const { capabilityVersion, installationJson, replacesVersion } = input;
      expect([initialVersion, previousVersion]).toContain(capabilityVersion);
      const version =
        capabilityVersion === initialVersion ? initialVersion : previousVersion;
      expect(input.expectedReleaseSha256).toBe(
        version === initialVersion ? initialDigest : previousDigest,
      );
      const current = releases.get(version);
      expect(input.expectedActivationRevision ?? null).toBe(
        current?.revision ?? null,
      );
      const state = input.state === "ACTIVE" ? "active" : "disabled";
      const revision =
        state === "disabled"
          ? disabledRevision
          : replacesVersion
            ? upgradeRevision
            : current
              ? editRevision
              : activeRevision;
      if (typeof replacesVersion === "string") {
        expect(input.replacesRevision).toBe(
          releases.get(replacesVersion)?.revision,
        );
        releases.set(replacesVersion, {
          ...releases.get(replacesVersion),
          state: "disabled",
          revision: disabledRevision,
        });
      }
      const parameters =
        typeof installationJson === "string"
          ? record(JSON.parse(installationJson))
          : current?.parameters;
      releases.set(version, { state, revision, parameters });
      return route.fulfill({
        json: {
          data: {
            administration: {
              setExecutableCapabilityActivation: {
                state: state === "active" ? "ACTIVE" : "REVOKED",
                activationRevision: revision,
              },
            },
          },
        },
      });
    }
    if (query.includes("extensionOperation")) operations.push(query);
    return route.fulfill({ json: { data: {} } });
  });
  return { mutations, operations, catalogReads: () => catalogReads };
};

/** Verify the contrast of the Carbon mask against the active rail tile. */
const checkCatalogIcon = async (page: Page) => {
  const icon = page.locator('.ui-studio-icon[data-workspace="marketplace"]');
  await expect(icon).toBeVisible();
  const contrast = await icon.evaluate((element) => {
    const tile = element.closest("a[aria-current]");
    if (!tile || getComputedStyle(element).maskImage === "none") return 0;
    const rail = tile.closest("nav");
    const context = document.createElement("canvas").getContext("2d");
    if (!rail || !context) return 0;
    // Carbon applies a translucent hover layer over the opaque shell.
    const luminance = (node: Element) => {
      context.fillStyle = getComputedStyle(node).backgroundColor;
      context.fillRect(0, 0, 1, 1);
      const channels = Array.from(context.getImageData(0, 0, 1, 1).data);
      const [red = 0, green = 0, blue = 0] = channels.map((channel) => {
        const value = channel / 255;
        return value <= 0.04045
          ? value / 12.92
          : ((value + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
    };
    luminance(rail);
    const background = luminance(tile);
    return (luminance(element) + 0.05) / (background + 0.05);
  });
  expect(contrast).toBeGreaterThanOrEqual(3);
};

const openGallery = async (page: Page) => {
  await page.goto("/marketplace");
  await expect(
    page.getByRole("heading", { name: "Plugin catalog", exact: true }),
  ).toBeVisible();
  const gallery = page.getByRole("link", { name: "Gallery", exact: true });
  await expect(gallery).toBeVisible();
  await gallery.click();
  await expect(
    page.getByRole("heading", { name: "Gallery", exact: true, level: 1 }),
  ).toBeVisible();
};

test("a tenant administrator reviews a plugin and explicitly activates and revokes its exact release", async ({
  page,
}, info) => {
  const { mutations, operations, catalogReads } = await enroll(page);
  await page.goto("/marketplace");
  await expect(
    page.getByRole("heading", { name: "Plugin catalog", exact: true }),
  ).toBeVisible();
  const search = page.getByRole("searchbox", { name: "Search plugins" });
  const gallery = page.getByRole("link", { name: "Gallery", exact: true });
  await expect(gallery).toBeVisible();
  const stations = page.getByRole("link", {
    name: "Weather stations",
    exact: true,
  });
  await expect(stations).toHaveCount(0);
  await checkCatalogIcon(page);
  await page.screenshot({
    path: info.outputPath("studio-catalog.png"),
    animations: "disabled",
  });
  const sort = page.getByRole("combobox", { name: "Sort by" });
  const firstProduct = page.getByRole("article").first().getByRole("link");
  await expect(firstProduct).toHaveText("Field reports");
  await sort.click();
  await page.getByRole("option", { name: "Name (Z–A)" }).click();
  await expect(firstProduct).toHaveText("Sensor calibration");
  await page.getByText("Installed plugins", { exact: true }).click();
  await expect(stations).toBeVisible();
  await expect(gallery).toHaveCount(0);
  await page.getByRole("button", { name: "List view" }).click();
  await expect(stations).toBeVisible();
  const firstRow = page.getByRole("row").nth(1).getByRole("link");
  await expect(firstRow).toHaveText("Weather stations");
  await sort.click();
  await page.getByRole("option", { name: "Name (A–Z)" }).click();
  await expect(firstRow).toHaveText("Archive index");
  await page.emulateMedia({ colorScheme: "dark" });
  await checkCatalogIcon(page);
  await page.screenshot({
    path: info.outputPath("studio-list-dark.png"),
    animations: "disabled",
  });
  await page.emulateMedia({ colorScheme: "light" });
  await page.getByRole("button", { name: "Grid view" }).click();
  await page.getByText("Available plugins", { exact: true }).click();
  await expect(gallery).toBeVisible();
  await search.fill("missing-release");
  await expect(stations).toHaveCount(0);
  await expect(gallery).toHaveCount(0);
  await search.fill("Gallery");
  await expect(gallery).toBeVisible();
  await page.screenshot({
    path: info.outputPath("marketplace-catalog-desktop.png"),
    animations: "disabled",
  });
  await gallery.click();
  await expect(
    page.getByRole("heading", { name: "Gallery", exact: true, level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByText("Sample Workshop", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("tab", { name: "Permissions", exact: true }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Permissions", exact: true }).click();
  await expect(
    page.getByText("Read authorized sample observations", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Collection metadata", { exact: true }),
  ).toBeVisible();
  expect(catalogReads()).toBeGreaterThan(0);
  expect(mutations).toEqual([]);
  expect(operations).toEqual([]);

  const install = page.getByRole("button", {
    name: "Install and activate",
    exact: true,
  });
  await page.screenshot({
    path: info.outputPath("studio-details.png"),
    animations: "disabled",
  });
  await install.focus();
  await page.keyboard.press("Enter");
  const consent = page.getByRole("dialog", { name: "Review installation" });
  await expect(consent).toBeVisible();
  const approve = consent.getByRole("checkbox", {
    name: "I approve the listed access for this release",
  });
  const activate = consent.getByRole("button", {
    name: "Activate plugin",
    exact: true,
  });
  await expect(activate).toBeDisabled();
  await expect(
    consent.getByRole("button", { name: "Cancel", exact: true }),
  ).toBeVisible();
  await expect(approve).not.toBeChecked();
  expect(mutations).toEqual([]);
  await approve.focus();
  await page.screenshot({
    path: info.outputPath("studio-consent.png"),
    animations: "disabled",
  });
  await page.keyboard.press("Escape");
  await expect(consent).toBeHidden();
  await expect(install).toBeFocused();
  expect(mutations).toEqual([]);

  await page.keyboard.press("Enter");
  await approve.focus();
  await page.keyboard.press("Space");
  await expect(approve).toBeChecked();
  await expect(activate).toBeEnabled();
  await activate.click();
  await expect(consent).toBeHidden();
  const deactivate = page.getByRole("button", {
    name: "Deactivate",
    exact: true,
  });
  await expect(deactivate).toBeVisible();
  await expect(
    page.getByText("Configuration required", { exact: true }),
  ).toBeVisible();
  expect(mutations).toHaveLength(1);
  expect(mutations[0]).toMatchObject({
    capabilityId,
    capabilityVersion: initialVersion,
    state: "ACTIVE",
  });
  expect(record(mutations[0]).expectedActivationRevision ?? null).toBeNull();

  await deactivate.click();
  const revocation = page.getByRole("dialog", { name: "Deactivate plugin" });
  await expect(revocation).toBeVisible();
  await revocation
    .getByRole("button", { name: "Cancel", exact: true })
    .press("Enter");
  await expect(revocation).toBeHidden();
  await expect(deactivate).toBeFocused();
  expect(mutations).toHaveLength(1);
  await deactivate.press("Enter");
  await revocation.getByRole("button", { name: "Deactivate plugin" }).click();
  await expect(revocation).toBeHidden();
  await expect(
    page.getByRole("button", { name: "Reactivate", exact: true }),
  ).toBeVisible();
  expect(mutations).toHaveLength(2);
  expect(mutations[1]).toEqual({
    capabilityId,
    expectedReleaseSha256: initialDigest,
    capabilityVersion: initialVersion,
    state: "REVOKED",
    expectedActivationRevision: activeRevision,
  });
  await page.getByRole("button", { name: "Reactivate", exact: true }).click();
  await approve.check();
  await expect(activate).toBeDisabled();
  await consent
    .getByRole("radio", { name: "Resume the previous installation" })
    .check();
  await activate.click();
  await expect(consent).toBeHidden();
  expect(mutations[2]).toMatchObject({
    resumeInstallation: true,
    expectedActivationRevision: disabledRevision,
  });
  expect(operations).toEqual([]);
});

test("a member may inspect documentation without gaining installation controls or executing content", async ({
  page,
}, info) => {
  const png =
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAMCAIAAAD3UuoiAAAAF0lEQVR4nGNQDVpIFcQwatCoQaMG4UMAiXI7EKxPJiUAAAAASUVORK5CYII=";
  const sha256 = createHash("sha256")
    .update(Buffer.from(png, "base64"))
    .digest("hex");
  const mismatch = "0".repeat(64);
  const externalRequests: string[] = [];
  await page.route("https://media.example.test/**", (route) => {
    externalRequests.push(route.request().url());
    return route.abort();
  });
  const { mutations, operations } = await enroll(page, {
    canManage: false,
    readme: {
      readme: [
        "## Guide",
        "",
        "Inspect your authorized resources.",
        "",
        '<img src="https://media.example.test/raw.png" onerror="document.body.dataset.marketplaceExecuted=1">',
        "",
        '<form action="/auth/logout"><button>Confirm system sign-out</button></form>',
        "",
        '<iframe src="https://media.example.test/frame"></iframe>',
        "",
        "[Unsafe inline link](javascript:document.body.dataset.marketplaceExecuted=1)",
        "",
        "[Unsafe application link](/auth/logout)",
        "",
        "[Usage guide](https://media.example.test/guide)",
        "",
        "![External screenshot marker](https://media.example.test/pixel.png)",
        "",
        "![Verified illustration](sha256:" + sha256 + ")",
        "",
        "![Unverified illustration](sha256:" + mismatch + ")",
      ].join("\n"),
      illustrations: [
        { alt: "Verified illustration", sha256, png },
        { alt: "Unverified illustration", sha256: mismatch, png },
      ],
    },
  });
  await openGallery(page);
  await expect(
    page.getByRole("heading", { name: "Guide", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Install and activate", exact: true }),
  ).toBeHidden();
  await expect(
    page.getByRole("button", { name: "Confirm system sign-out" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("link", {
      name: /Unsafe inline link|Unsafe application link/,
    }),
  ).toHaveCount(0);
  await expect(page.locator("iframe[src*='media.example.test']")).toHaveCount(
    0,
  );
  await expect(page.locator("img[src*='media.example.test']")).toHaveCount(0);
  await expect(
    page.getByRole("img", { name: "Unverified illustration" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("img", { name: "Verified illustration" }).first(),
  ).toBeVisible();
  const guide = page.getByRole("link", { name: /Usage guide/ });
  await expect(guide).toHaveAttribute(
    "href",
    "https://media.example.test/guide",
  );
  await expect(guide).toHaveAttribute("target", "_blank");
  await expect(guide).toHaveAttribute("rel", /noopener/);
  await expect(guide).toHaveAttribute("rel", /noreferrer/);
  await expect(page.locator("body")).not.toHaveAttribute(
    "data-marketplace-executed",
    /.+/,
  );

  expect(
    (
      await new AxeBuilder({ page })
        .include("main")
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.screenshot({
    path: info.outputPath("marketplace-detail-desktop.png"),
    animations: "disabled",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(guide).toBeVisible();
  expect(
    await page
      .getByRole("main")
      .evaluate((element) => element.scrollWidth <= element.clientWidth),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("marketplace-detail-mobile.png"),
    animations: "disabled",
  });
  expect(mutations).toEqual([]);
  expect(operations).toEqual([]);
  expect(externalRequests).toEqual([]);
});

test("upload requires an explicit submission and a matching Registry receipt", async ({
  page,
}, info) => {
  const bytes = Buffer.from([80, 75, 3, 4, 0, 9]);
  const digest = createHash("sha256").update(bytes).digest("hex");
  const archive = {
    pluginId: "archive-fixture",
    version: "2.4.0",
    sha256: digest,
  };
  const pending: PendingArchive[] = [];
  const { mutations, operations, catalogReads } = await enroll(page, {
    pendingArchives: () => pending,
  });
  let submissions = 0;
  await page.route("**/graphql", async (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (!query.includes("importPluginArchive")) return route.fallback();
    expect(variables.archive).toBe(bytes.toString("base64"));
    submissions++;
    if (submissions === 2) pending.push(archive);
    return route.fulfill({
      json: {
        data: {
          importPluginArchive: JSON.stringify({
            ...archive,
            sha256: submissions === 1 ? "0".repeat(64) : digest,
          }),
        },
      },
    });
  });
  await page.goto("/marketplace");
  await expect(
    page.getByRole("link", { name: "Gallery", exact: true }),
  ).toBeVisible();
  const pendingTable = page.getByRole("table", {
    name: "Submissions awaiting approval",
  });
  await expect(pendingTable).toHaveCount(0);
  await page.getByRole("button", { name: "Import a plugin" }).click();
  const dialog = page.getByRole("dialog", { name: "Import a plugin" });
  await expect(dialog.getByText(/only in your organization/)).toBeVisible();
  const input = dialog.locator('input[type="file"]');
  const submit = dialog.getByRole("button", { name: "Submit for review" });
  await expect(submit).toBeDisabled();
  await input.setInputFiles({
    name: "oversized.zip",
    mimeType: "application/zip",
    buffer: Buffer.alloc(524289),
  });
  await expect(submit).toBeDisabled();
  const select = () =>
    input.setInputFiles({
      name: "gallery.zip",
      mimeType: "application/zip",
      buffer: bytes,
    });
  await select();
  await expect(submit).toBeEnabled();
  await submit.focus();
  await page.screenshot({
    path: info.outputPath("studio-import.png"),
    animations: "disabled",
  });
  expect(submissions).toBe(0);
  await dialog
    .getByRole("button", { name: "Cancel", exact: true })
    .press("Space");
  await expect(dialog).toBeHidden();
  expect(submissions).toBe(0);
  await page.getByRole("button", { name: "Import a plugin" }).click();
  await expect(submit).toBeDisabled();
  await select();
  await submit.click();
  await expect(dialog.getByText(/could not accept/)).toBeVisible();
  const beforeSubmission = catalogReads();
  await select();
  await submit.click();
  await expect(dialog.getByText(digest)).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect.poll(catalogReads).toBeGreaterThan(beforeSubmission);

  const assertPendingArchive = async () => {
    await expect(pendingTable).toBeVisible();
    const row = pendingTable.getByRole("row").filter({
      hasText: archive.pluginId,
    });
    await expect(
      row.getByRole("cell", { name: archive.version, exact: true }),
    ).toBeVisible();
    await expect(
      row.getByRole("cell", { name: digest, exact: true }),
    ).toBeVisible();
    await expect(pendingTable.getByRole("link")).toHaveCount(0);
    await expect(pendingTable.getByRole("button")).toHaveCount(0);
    await expect(
      pendingTable.locator("input, select, [role='button']"),
    ).toHaveCount(0);
    await expect(
      page.getByRole("link", { name: archive.pluginId, exact: true }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", {
        name: /Install and activate|Activate plugin|Reactivate/,
      }),
    ).toHaveCount(0);
  };
  await assertPendingArchive();
  await pendingTable.scrollIntoViewIfNeeded();
  await page.screenshot({
    path: info.outputPath("studio-pending.png"),
    animations: "disabled",
  });
  const beforeReload = catalogReads();
  await page.reload();
  await assertPendingArchive();
  await expect.poll(catalogReads).toBeGreaterThan(beforeReload);
  expect(submissions).toBe(2);
  expect(mutations).toEqual([]);
  expect(operations).toEqual([]);
});

test("an installation draft can be resumed, reviewed, edited and upgraded with exact release pins", async ({
  page,
}, info) => {
  const { mutations, operations } = await enroll(page, { configurable: true });
  await openGallery(page);
  await page.screenshot({
    path: info.outputPath("studio-overview.png"),
    animations: "disabled",
  });
  await page.getByRole("tab", { name: "Dependencies", exact: true }).click();
  await page.screenshot({
    path: info.outputPath("studio-dependencies.png"),
    animations: "disabled",
  });
  const versions = page.getByRole("combobox", { name: "Versions" });
  await versions.click();
  await page
    .getByRole("option", { name: previousVersion, exact: true })
    .click();

  await page
    .getByRole("button", { name: "Install and activate", exact: true })
    .click();
  const configuration = page.getByRole("dialog", {
    name: "Configure installation",
  });
  const review = page.getByRole("dialog", { name: "Review installation" });
  const batch = configuration.getByRole("spinbutton", { name: "Batch size" });
  const mode = configuration.getByRole("combobox", { name: "Mode" });
  await expect(configuration).toBeVisible();
  await expect(
    configuration.getByRole("button", { name: "Cancel" }),
  ).toHaveCount(0);
  await configuration
    .getByRole("button", { name: "Close", exact: true })
    .click();
  await expect(configuration).toBeHidden();
  const opener = page.getByRole("button", {
    name: "Install and activate",
    exact: true,
  });
  await expect(opener).toBeFocused();
  await opener.click();
  await batch.fill("12");
  await page.screenshot({
    path: info.outputPath("studio-draft.png"),
    animations: "disabled",
  });
  await configuration
    .getByRole("button", { name: "Save draft", exact: true })
    .click();
  await expect(configuration).toBeHidden();
  expect(mutations).toEqual([]);
  await page.getByRole("button", { name: "Resume draft", exact: true }).click();
  await expect(batch).toHaveValue("12");
  await mode.click();
  await page.getByRole("option", { name: "Hourly", exact: true }).click();
  await batch.fill("51");
  await configuration
    .getByRole("button", { name: "Review installation", exact: true })
    .click();
  await expect(configuration).toBeVisible();
  await expect(review).toBeHidden();
  expect(mutations).toEqual([]);

  await batch.fill("12");
  await configuration
    .getByRole("button", { name: "Review installation", exact: true })
    .click();

  const consent = review.getByRole("checkbox", {
    name: "I approve these installation settings and permissions.",
  });
  const activate = review.getByRole("button", {
    name: "Activate",
    exact: true,
  });
  await expect(review).toBeVisible();
  await expect(
    review.getByRole("button", { name: "Cancel", exact: true }),
  ).toHaveCount(0);
  await expect(
    review.getByText("Observation report", { exact: true }),
  ).toBeVisible();
  await expect(
    review.getByText("Read authorized sample observations", { exact: true }),
  ).toBeVisible();
  await expect(activate).toBeDisabled();
  await expect(consent).not.toBeChecked();
  await page.screenshot({
    path: info.outputPath("studio-review.png"),
    animations: "disabled",
  });
  expect(mutations).toEqual([]);
  await consent.click();
  await activate.click();
  await expect(review).toBeHidden();
  const edit = page.getByRole("button", {
    name: "Edit installation",
    exact: true,
  });
  await expect(edit).toBeVisible();
  expect(mutations).toHaveLength(1);
  expect(mutations[0]).toMatchObject({
    capabilityId,
    capabilityVersion: previousVersion,
    expectedReleaseSha256: previousDigest,
    state: "ACTIVE",
  });
  expect(record(JSON.parse(String(mutations[0]?.installationJson)))).toEqual({
    batch: 12,
    mode: "Hourly",
  });

  await edit.click();
  const editing = page.getByRole("dialog", { name: "Edit installation" });
  const installedBatch = editing.getByRole("spinbutton", {
    name: "Batch size",
  });
  await expect(installedBatch).toHaveValue("12");
  await installedBatch.fill("14");
  await editing
    .getByRole("button", { name: "Review installation", exact: true })
    .click();
  await expect(review).toBeVisible();
  await expect(consent).not.toBeChecked();
  await consent.click();
  await review
    .getByRole("button", { name: "Save configuration", exact: true })
    .click();
  await expect(review).toBeHidden();
  expect(mutations[1]).toMatchObject({
    capabilityId,
    capabilityVersion: previousVersion,
    expectedReleaseSha256: previousDigest,
    expectedActivationRevision: activeRevision,
    state: "ACTIVE",
  });
  expect(record(JSON.parse(String(mutations[1]?.installationJson)))).toEqual({
    batch: 14,
    mode: "Hourly",
  });

  await versions.click();
  await page.getByRole("option", { name: initialVersion, exact: true }).click();
  await page.getByRole("button", { name: "Update", exact: true }).click();
  await expect(configuration).toBeVisible();
  await batch.fill("20");
  await mode.click();
  await page.getByRole("option", { name: "Daily", exact: true }).click();
  await configuration
    .getByRole("button", { name: "Review installation", exact: true })
    .click();
  await expect(review).toBeVisible();
  await expect(consent).not.toBeChecked();
  await consent.click();
  await review.getByRole("button", { name: "Update", exact: true }).click();
  await expect(review).toBeHidden();

  expect(mutations).toHaveLength(3);
  expect(mutations[2]).toMatchObject({
    capabilityId,
    capabilityVersion: initialVersion,
    expectedReleaseSha256: initialDigest,
    replacesVersion: previousVersion,
    replacesRevision: editRevision,
    state: "ACTIVE",
  });
  expect(record(JSON.parse(String(mutations[2]?.installationJson)))).toEqual({
    batch: 20,
    mode: "Daily",
  });
  expect(operations).toEqual([]);
});
