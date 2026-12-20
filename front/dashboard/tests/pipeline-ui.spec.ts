import { readFile } from "node:fs/promises";
import { graphQL, stagingHeaders } from "./graphql-fixture.ts";
import { text, parseObject, record } from "../shared/records.ts";
import { expect } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import AxeBuilder from "@axe-core/playwright";
import {
  parseDefinition,
  type AuthoringState,
  type Definition,
} from "../app/utils/pipeline.ts";

test("block diagnostics stay local while review, publication and deployment remain separate", async ({
  page,
}) => {
  let revision = "a".repeat(32),
    sequence = 1;
  let lifecycle = "draft",
    published: string | null = null;
  let deleted = false,
    conflict = false;
  let definition: Definition = {
    name: "Correspondence",
    sources: [
      {
        id: "mail",
        topic: "raw",
        match_pattern: ".*",
        schema_path: "schemas/avro/email.avsc",
        source_kind: "email",
      },
    ],
    pipeline: [
      { step: "graph", type: "sink", input_from: ["mail"], params: {} },
    ],
  };
  const authoring: AuthoringState = {
    branches: {},
    proposals: {},
    approval: null,
    release: null,
  };
  const artifact = () => ({
    pipeline_id: "mail",
    name: definition.name,
    head_revision_id: revision,
    published_revision_id: published,
    lifecycle,
    branch_names: ["main"],
    definition: JSON.stringify(definition),
    authoring: JSON.stringify(authoring),
  });
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("pipelineDiagnostics"))
      return route.fulfill({ json: { data: { pipelineDiagnostics: "[]" } } });
    if (query.includes("authorPipeline")) {
      expect(variables.expected).toBe(revision);
      const command = parseObject(variables.command);
      if (conflict)
        return route.fulfill({
          json: { data: null, errors: [{ extensions: { code: "CONFLICT" } }] },
        });
      if (command.operation === "save_draft") {
        definition = parseDefinition(variables.definition);
        lifecycle = "draft";
        authoring.approval = null;
      }
      if (command.operation === "create_branch")
        authoring.branches[text(command.branch)] = {
          definition,
          base_definition: definition,
          base_revision_id: revision,
          parent_branch: text(command.from_branch),
          author_id: "author",
          updated_at_ms: 1,
        };
      if (command.operation === "propose_merge")
        authoring.proposals[text(command.source_branch)] = {
          source_branch: text(command.source_branch),
          source_hash: "reviewed",
          target_hash: "reviewed",
          author_id: "author",
          created_at_ms: 1,
        };
      if (command.operation === "merge")
        authoring.proposals = Object.fromEntries(
          Object.entries(authoring.proposals).filter(
            ([id]) => id !== command.proposal_id,
          ),
        );
      if (command.operation === "approve") {
        lifecycle = "approved";
        authoring.approval = {
          definition_hash: "reviewed",
          author_id: "author",
          reviewed_at_ms: 1,
        };
      }
      if (command.operation === "publish") {
        lifecycle = "published";
        authoring.release = {
          revision_id: revision,
          definition_hash: "reviewed",
          author_id: "author",
          published_at_ms: 1,
        };
      }
      if (command.operation === "deploy") {
        lifecycle = "deployed";
        const release = authoring.release;
        if (
          release &&
          typeof release === "object" &&
          "revision_id" in release &&
          typeof release.revision_id === "string"
        )
          published = release.revision_id;
      }
      revision = (++sequence).toString(16).padStart(32, "0");
      return route.fulfill({ json: { data: { authorPipeline: artifact() } } });
    }
    if (query.includes("pipelineDiagnostics"))
      return route.fulfill({
        json: {
          data: {
            pipelineDiagnostics: JSON.stringify(
              definition.pipeline.some((step) => !step.input_from.length)
                ? [{ code: "input", node_id: "filter" }]
                : [],
            ),
          },
        },
      });
    if (query.includes("pipelineComposition"))
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: JSON.stringify(definition),
              blocks: definition.sources.length + definition.pipeline.length,
              transfers: 0,
            },
          },
        },
      });
    if (query.includes("deletePipeline")) {
      expect(variables.expected).toBe(revision);
      deleted = true;
      return route.fulfill({ json: { data: { deletePipeline: true } } });
    }
    if (query.includes("pipelineDefinitions"))
      return route.fulfill({
        json: { data: { pipelineDefinitions: deleted ? [] : [artifact()] } },
      });
    if (query.includes("rebasePreview")) {
      conflict = false;
      return route.fulfill({
        json: {
          data: {
            pipelineDefinition: {
              ...artifact(),
              rebasePreview: JSON.stringify({
                definition: parseDefinition(variables.definition),
                conflicts: [],
              }),
            },
          },
        },
      });
    }
    if (query.includes("mergePreview"))
      return route.fulfill({
        json: {
          data: {
            pipelineDefinition: {
              ...artifact(),
              mergePreview: JSON.stringify({ definition, conflicts: [] }),
            },
          },
        },
      });
    if (query.includes("history(after:"))
      return route.fulfill({
        json: {
          data: {
            pipelineDefinition: {
              history: {
                items: [
                  {
                    revision_id: revision,
                    name: definition.name,
                    message: "Saved revision",
                    author_id: "author",
                    updated_at_ms: 1,
                  },
                ],
                after: null,
              },
            },
          },
        },
      });
    if (query.includes("comparison(revisionId:"))
      return route.fulfill({
        json: { data: { pipelineDefinition: { comparison: "[]" } } },
      });
    if (query.includes("pipelineDefinition("))
      return route.fulfill({
        json: { data: { pipelineDefinition: artifact() } },
      });
    return route.fulfill({ json: { data: {} } });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/pipeline(?:\/[^?]*)?(?:\?.*)?$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pipeline");
  await page.getByRole("link", { name: "Correspondence", exact: true }).click();
  await page
    .getByRole("button", { name: "Rename pipeline", exact: true })
    .click();
  const field = page.getByRole("textbox", {
    name: "Pipeline Name",
    exact: true,
  });
  await expect(field).toHaveValue("Correspondence");
  await expect(
    page.getByRole("link", { name: "All pipelines", exact: true }),
  ).toHaveCount(0);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollHeight <= innerHeight,
    ),
  ).toBe(true);
  await field.fill("Mail analysis");
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /Filter records/ }).click();
  await expect(
    page.getByRole("button", { name: "Save draft", exact: true }),
  ).toBeDisabled();
  await expect(page.getByRole("alert")).toHaveCount(0);
  const incomplete = page.locator('[data-step-kind="filter"]');
  await incomplete.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await page
    .getByRole("button", { name: "Publish pipeline", exact: true })
    .click();
  expect(published).toBeNull();
  await page
    .getByRole("button", { name: "Deploy published revision", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Deployed", exact: true }),
  ).toBeDisabled();
  expect(published).not.toBeNull();
  await page
    .getByRole("tab", { name: "Proposals & branches", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Create branch", exact: true })
    .click();
  const branchDialog = page.getByRole("dialog", {
    name: "Create branch",
    exact: true,
  });
  await branchDialog
    .getByRole("textbox", { name: "New branch name", exact: true })
    .fill("review");
  await branchDialog
    .getByRole("button", { name: "Create and edit branch", exact: true })
    .click();
  await expect(
    page.getByRole("tab", { name: "Editor", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/branch=review/);
  await page
    .getByRole("tab", { name: "Proposals & branches", exact: true })
    .click();
  await expect(
    page
      .getByRole("navigation", { name: "Pipeline branches", exact: true })
      .getByRole("button", { name: "review", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Expand or collapse main", exact: true })
    .click();
  await expect(
    page
      .getByRole("navigation", { name: "Pipeline branches", exact: true })
      .getByRole("button", { name: "review", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "Expand or collapse main", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Propose merge into main", exact: true })
    .click();
  await page.getByRole("link", { name: "Review merge", exact: true }).click();
  await expect(page).toHaveURL(/\/proposals\/review$/);
  await page.getByRole("button", { name: "Code", exact: true }).click();
  await expect(
    page.getByRole("region", { name: "Pipeline YAML comparison" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Graph", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Review merge", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Approve and merge into main", exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Merge reviewed changes", exact: true })
    .click();
  await expect(page).toHaveURL(/\/pipeline\/mail$/);
  await page.getByRole("tab", { name: "History", exact: true }).click();
  await expect(page.getByText("Saved revision", { exact: true })).toBeVisible();
  await page
    .getByRole("button", { name: "Compare revision", exact: true })
    .click();
  await expect(
    page.getByText("These definitions are identical.", { exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/revisions\//);
  await page.getByRole("link", { name: "Back to editor", exact: true }).click();
  conflict = true;
  await page
    .getByRole("button", { name: "Rename pipeline", exact: true })
    .click();
  await field.fill("Keep this draft");
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Another author");
  await expect(
    page.getByRole("heading", { name: "Keep this draft", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Compare with latest revision", exact: true })
    .click();
  await page
    .getByRole("button", {
      name: "Apply reviewed result to editor",
      exact: true,
    })
    .click();
  await expect(
    page.getByRole("heading", { name: "Keep this draft", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Publish pipeline", exact: true }),
  ).toBeEnabled();
  await page
    .getByRole("button", { name: "Revision actions", exact: true })
    .click();
  await page
    .getByRole("menuitem", { name: "Delete pipeline", exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete pipeline", exact: true })
    .click();
  await expect(page).toHaveURL(/\/pipeline$/);
  await expect(
    page.getByText("No pipelines yet", { exact: true }),
  ).toBeVisible();
});

test("authors can link, connect, inspect, and validate a pinned pipeline", async ({
  page,
}, testInfo) => {
  page.on("pageerror", (error) => console.error("Browser error:", error.stack));
  let denied = false;
  let composedRevision: string | undefined;
  const revision = "a".repeat(32);
  const definition = {
    name: "Legal",
    sources: [
      {
        id: "mail",
        topic: "raw",
        match_pattern: ".*",
        schema_path: "text.avsc",
      },
    ],
    pipeline: [
      { step: "legal_report", type: "sink", input_from: ["mail"], params: {} },
    ],
  };
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "ui-user",
        tenant: "ui-tenant",
        displayName: "Alex Morgan",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) => {
    const body = graphQL(route.request().postDataJSON());
    if (body.query.includes("pipelineDiagnostics"))
      return route.fulfill({ json: { data: { pipelineDiagnostics: "[]" } } });
    if (body.query.includes("scribeModels"))
      return route.fulfill({
        json: {
          data: {
            scribeModels: {
              models: [
                { alias: "local-legal", model: "local/legal" },
                { alias: "api-legal", model: "api/legal" },
              ],
            },
          },
        },
      });
    if (body.query.includes("pipelineLinkTargets"))
      return route.fulfill({
        json: {
          data: {
            pipelineLinkTargets: [
              {
                pipeline_id: "law",
                name: "Legal",
                head_revision_id: revision,
                published_revision_id: revision,
              },
            ],
          },
        },
      });
    if (body.query.includes("pipelineDefinition"))
      return route.fulfill({
        json: denied
          ? {
              data: { pipelineDefinition: null },
              errors: [
                {
                  extensions: { code: "FORBIDDEN" },
                  path: ["pipelineDefinition"],
                },
              ],
            }
          : {
              data: {
                pipelineDefinition: {
                  pipeline_id: "law",
                  name: "Legal",
                  head_revision_id: revision,
                  published_revision_id: revision,
                  definition: JSON.stringify(definition),
                },
              },
            },
      });
    if (body.query.includes("pipelineComposition")) {
      const authored = parseDefinition(body.variables.definition);
      composedRevision = authored.pipeline.find(
        (step: { type: string }) => step.type === "pipeline",
      )?.pipeline_ref?.revision_id;
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: JSON.stringify(definition),
              blocks: 4,
              transfers: 1,
            },
          },
        },
      });
    }
    return route.fulfill({ json: { data: {} } });
  });
  const shell = await page.request.get("/login");
  await page.route("**/pipeline/new", (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pipeline/new");
  const initialInput = page.locator('[data-step-kind="source"]');
  await expect(initialInput).toBeVisible({ timeout: 60000 });
  const inputWidth = async () => (await initialInput.boundingBox())?.width ?? 0;
  await expect.poll(inputWidth).toBeLessThanOrEqual(270);

  const canvas = page.getByRole("region", {
    name: "Pipeline canvas",
    exact: true,
  });
  const fittedWidth = await inputWidth();
  const zoomIn = canvas.getByRole("button", { name: "Zoom in", exact: true });
  await zoomIn.press("Enter");
  await expect.poll(inputWidth).toBeGreaterThan(fittedWidth + 5);
  await canvas
    .getByRole("button", { name: "Zoom out", exact: true })
    .press("Space");
  await expect.poll(inputWidth).toBeLessThanOrEqual(fittedWidth + 2);

  await zoomIn.press("Enter");
  await expect.poll(inputWidth).toBeGreaterThan(fittedWidth + 5);
  await canvas
    .getByRole("button", { name: "Fit pipeline to view", exact: true })
    .press("Enter");
  await expect.poll(inputWidth).toBeLessThanOrEqual(fittedWidth + 2);

  const legend = canvas.getByText("Block types", { exact: true });
  const legendPanel = canvas.locator("details", { hasText: "Block types" });
  await legend.press("Enter");
  await expect(legendPanel.getByText("Sources", { exact: true })).toBeVisible();
  await legend.press("Enter");
  await expect(legendPanel).toHaveJSProperty("open", false);

  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /Use another pipeline/ }).click();
  const picker = page.getByRole("dialog", { name: "Choose a pipeline" });
  await picker.getByRole("combobox", { name: "Pipeline", exact: true }).click();
  await page.getByRole("option", { name: "Legal", exact: true }).click();
  await picker
    .getByRole("button", { name: "Add pipeline", exact: true })
    .click();
  await expect(picker).not.toBeVisible();
  await expect(page.locator('[data-step-kind="pipeline"]')).toBeVisible();
  await page.getByRole("button", { name: "Add a block", exact: true }).focus();
  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.locator('[data-step-kind="pipeline"]')).toHaveCount(0);
  await page.keyboard.press("ControlOrMeta+Shift+z");
  await expect(page.locator('[data-step-kind="pipeline"]')).toHaveCount(1);
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.press("Delete");
  await expect(canvas.locator("[data-pipeline-node]")).toHaveCount(0);
  await page.keyboard.press("ControlOrMeta+z");
  await expect(canvas.locator("[data-pipeline-node]")).toHaveCount(2);

  const node = page.locator('[data-step-kind="pipeline"]');
  await node.getByRole("button", { name: "Configure block" }).click();
  const settings = page.getByRole("region", { name: "Configure block" });
  await expect(settings.getByRole("heading", { level: 2 })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(settings).toBeHidden();
  await expect(
    node.getByRole("button", { name: "Configure block" }),
  ).toBeFocused();
  await node.getByRole("button", { name: "Configure block" }).press("Enter");
  await settings.getByRole("combobox", { name: "Incoming block" }).click();
  await page.getByRole("option", { name: "input", exact: true }).click();
  await settings.getByRole("button", { name: "Apply changes" }).click();
  await node.getByRole("button", { name: "Inspect linked pipeline" }).click();
  await expect(
    page.getByRole("dialog").getByText("legal_report", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Close dialog", exact: true })
    .click();
  denied = true;
  await node.getByRole("button", { name: "Inspect linked pipeline" }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await expect(
    page.getByRole("dialog").getByText("legal_report", { exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Close dialog", exact: true })
    .click();
  denied = false;
  await expect(
    page.getByRole("button", { name: "Check pipeline", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("status").filter({ hasText: "Pipeline checked" }),
  ).toBeVisible();
  await expect.poll(() => composedRevision).toBe(revision);
  const violations = (
    await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  ).violations;
  expect(violations).toEqual([]);
  await page.screenshot({
    path: testInfo.outputPath("pipeline-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("button", { name: "Add a block", exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await canvas.scrollIntoViewIfNeeded();
  await expect(node).toBeInViewport({ ratio: 0.5 });
  await page.screenshot({
    path: testInfo.outputPath("pipeline-mobile.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /Route content/ }).click();
  const router = page.locator('[data-step-kind="route"]');
  await router.getByRole("button", { name: "Configure block" }).click();
  await settings
    .getByRole("combobox", { name: "Rule configuration", exact: true })
    .click();
  await page
    .getByRole("option", { name: "Advanced routing", exact: true })
    .click();
  await settings
    .getByRole("combobox", { name: "Routing method", exact: true })
    .last()
    .click();
  await page.getByRole("option", { name: "Expected metadata values" }).click();
  await settings
    .getByRole("textbox", { name: "Metadata key", exact: true })
    .fill("record.metadata.date");
  await settings
    .getByRole("textbox", { name: "Expected value", exact: true })
    .fill("2026-10-23");
  const metadataKeys = settings.getByRole("textbox", {
    name: "Metadata key",
    exact: true,
  });
  const metadataValues = settings.getByRole("textbox", {
    name: "Expected value",
    exact: true,
  });
  await settings
    .getByRole("button", { name: "Add condition", exact: true })
    .click();
  await metadataKeys.nth(1).fill("record.metadata.title");
  await metadataValues.nth(1).fill("Filing receipt");
  await settings.getByRole("button", { name: "Apply changes" }).click();
  await router.getByRole("button", { name: "Configure block" }).click();
  await expect(metadataKeys.nth(0)).toHaveValue("record.metadata.date");
  await expect(metadataValues.nth(0)).toHaveValue("2026-10-23");
  await expect(metadataKeys.nth(1)).toHaveValue("record.metadata.title");
  await expect(metadataValues.nth(1)).toHaveValue("Filing receipt");

  await settings
    .getByRole("button", { name: "Delete", exact: true })
    .nth(1)
    .click();
  await settings.getByRole("button", { name: "Apply changes" }).click();
  await router.getByRole("button", { name: "Configure block" }).click();
  await expect(metadataKeys).toHaveCount(1);
  await expect(metadataValues).toHaveValue("2026-10-23");

  await settings
    .getByRole("combobox", { name: "Routing method", exact: true })
    .last()
    .click();
  await page.getByRole("option", { name: "Scribe model", exact: true }).click();
  const model = settings.getByRole("combobox", {
    name: "Scribe model",
    exact: true,
  });
  await expect(model).toBeEnabled();
  await model.click();
  await expect(
    page.getByRole("option", { name: "local-legal · local/legal" }),
  ).toBeVisible();
  await page.getByRole("option", { name: "api-legal · api/legal" }).click();
  await settings
    .getByRole("textbox", {
      name: "Additional metadata fields, separated by commas",
    })
    .fill("record.metadata.title");
  await settings.getByRole("button", { name: "Apply changes" }).click();
  await expect(router.getByText("api-legal", { exact: true })).toBeVisible();
});

test("the model picker finds installed algorithms by purpose and refuses stale versions", async ({
  page,
}, testInfo) => {
  let stale = false;
  let publishedSource: Definition["sources"][number] | undefined;
  let composedStep: Definition["pipeline"][number] | undefined;
  const firstSchema = "schemas/avro/signalprobe/v1.avsc";
  const secondSchema = "schemas/avro/signalprobe/v2.avsc";
  const capability = {
    id: "signalprobe.algorithm.count",
    pluginId: "signalprobe",
    pluginVersion: "7.2.1",
    origin: "PLUGIN",
    execution: "REGISTERED",
    kind: "ALGORITHM",
    targets: ["PIPELINE"],
    name: "Count records",
    description: "Count records in the incoming document.",
    stepType: "algorithm",
    parametersSchemaJson: JSON.stringify({
      type: "object",
      properties: {
        limit: { type: "integer", title: "Record limit", default: 2 },
      },
      required: ["limit"],
      additionalProperties: false,
    }),
    compatibility: { allowedModels: [], requires: [] },
  };
  const source = {
    ...capability,
    id: "signalprobe.input.events",
    kind: "INPUT",
    name: "Read telemetry events",
    description: "Read events from the registered telemetry source.",
    stepType: "source",
    parametersSchemaJson: JSON.stringify({
      type: "object",
      properties: {
        schema_path: {
          type: "string",
          title: "Event schema",
          enum: [firstSchema, secondSchema],
          default: firstSchema,
        },
      },
      required: ["schema_path"],
      additionalProperties: false,
    }),
  };
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "ui-user",
        tenant: "ui-tenant",
        displayName: "Alex",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) => {
    const body = graphQL(route.request().postDataJSON());
    if (body.query.includes("pipelineDiagnostics"))
      return route.fulfill({ json: { data: { pipelineDiagnostics: "[]" } } });
    if (body.query.includes("pipelineCapabilities"))
      return route.fulfill({
        json: {
          data: {
            pipelineCapabilities: {
              capabilities: [
                ...(stale ? [] : [source]),
                { ...capability, pluginVersion: stale ? "7.3.0" : "7.2.1" },
              ],
            },
          },
        },
      });
    if (body.query.includes("pipelineComposition")) {
      const definition = parseDefinition(body.variables.definition);
      composedStep = definition.pipeline[0];
      publishedSource = definition.sources.find(
        (entry) => entry.capability_id === source.id,
      );
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: JSON.stringify(definition),
              blocks: 2,
              transfers: 0,
            },
          },
        },
      });
    }
    return route.fulfill({ json: { data: {} } });
  });
  const shell = await page.request.get("/login");
  await page.route("**/pipeline/new", (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pipeline/new");
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /Installed plugins/ }).click();
  const pluginPicker = page.getByRole("dialog", {
    name: "Installed plugin blocks",
  });
  await pluginPicker
    .getByRole("combobox", { name: "Plugin", exact: true })
    .click();
  await page.getByRole("option", { name: "signalprobe", exact: true }).click();
  await pluginPicker
    .getByRole("combobox", { name: "Plugin block", exact: true })
    .click();
  await page
    .getByRole("option", { name: "Read telemetry events · signalprobe 7.2.1" })
    .click();
  await pluginPicker
    .getByRole("button", { name: "Add block", exact: true })
    .click();
  await page
    .locator('[data-step-kind="source"]')
    .filter({ hasText: "Read telemetry events" })
    .getByRole("button", { name: "Configure block" })
    .click();
  const settings = page.getByRole("region", { name: "Configure block" });
  await settings
    .getByRole("combobox", { name: "Input format", exact: true })
    .click();
  await expect(
    page.getByRole("option", { name: "Plain text", exact: true }),
  ).toHaveCount(0);
  await page.getByRole("option", { name: secondSchema, exact: true }).click();
  await settings.getByRole("button", { name: "Apply changes" }).click();
  await expect
    .poll(() => publishedSource)
    .toMatchObject({
      capability_id: source.id,
      capability_version: "7.2.1",
      schema_path: secondSchema,
    });
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /^Model/ }).click();
  const picker = page.getByRole("dialog", {
    name: "Choose a model or algorithm",
  });
  await picker.getByRole("combobox", { name: "Model", exact: true }).click();
  await picker
    .getByRole("combobox", { name: "Search models and algorithms" })
    .fill("incoming document");
  await expect(picker.getByText("Algorithms", { exact: true })).toBeVisible();
  await picker.getByRole("option", { name: /Count records/ }).click();
  await picker.getByRole("button", { name: "Add block", exact: true }).click();
  const node = page.locator('[data-step-kind="algorithm"]');
  await node.getByRole("button", { name: "Configure block" }).click();
  await settings.getByRole("combobox", { name: "Incoming block" }).click();
  await page.getByRole("option", { name: "input", exact: true }).click();
  await settings.getByRole("spinbutton", { name: "Record limit" }).fill("7");
  await expect(
    settings.getByRole("button", { name: "Apply changes" }),
  ).toBeEnabled();
  await page.screenshot({
    path: testInfo.outputPath("plugin-desktop.png"),
    animations: "disabled",
    fullPage: true,
  });
  expect(
    (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze())
      .violations,
  ).toEqual([]);
  await settings.getByRole("button", { name: "Apply changes" }).click();
  await expect(
    page.getByRole("button", { name: "Check pipeline", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("status").filter({ hasText: "Pipeline checked" }),
  ).toBeVisible();
  await expect
    .poll(() => composedStep)
    .toMatchObject({
      capability_id: capability.id,
      capability_version: "7.2.1",
      params: { limit: 7 },
    });
  stale = true;
  const pinnedLookup = page.waitForRequest((request) => {
    if (!request.url().endsWith("/graphql") || request.method() !== "POST")
      return false;
    const body = graphQL(request.postDataJSON());
    return (
      body.query.includes("pipelineCapabilities") &&
      body.variables.capabilityId === capability.id &&
      body.variables.capabilityVersion === "7.2.1"
    );
  });
  await node.getByRole("button", { name: "Configure block" }).click();
  await pinnedLookup;
  await expect(settings.getByRole("alert")).toContainText("unavailable");
  await expect(
    settings.getByRole("button", { name: "Apply changes" }),
  ).toBeDisabled();
  await expect
    .poll(() => publishedSource)
    .toMatchObject({ capability_version: "7.2.1", schema_path: secondSchema });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: testInfo.outputPath("plugin-narrow.png"),
    animations: "disabled",
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("email sources, business filters and template replies use readable plugin operations", async ({
  page,
}, testInfo) => {
  const common = {
    pluginId: "utils",
    pluginVersion: "1.0.0",
    origin: "PLUGIN",
    execution: "REGISTERED",
    targets: ["PIPELINE"],
    description:
      "Use authorized mailbox messages. Credentials stay in email settings.",
    compatibility: { allowedModels: [], requires: [] },
  };
  const capabilities = [
    {
      ...common,
      id: "utils.input.email",
      name: "Read incoming emails",
      kind: "INPUT",
      stepType: "source",
      parametersSchemaJson: JSON.stringify({
        type: "object",
        "x-galadril-condition-fields": {
          version: 1,
          fields: { recipient: "Recipient", subject: "Subject" },
        },
        properties: {
          topic: { type: "string", default: "raw", "x-advanced": true },
          parser: { type: "string", default: "json", const: "json" },
          source_kind: { type: "string", default: "email", const: "email" },
          schema_path: {
            type: "string",
            default: "schemas/avro/email.avsc",
            const: "schemas/avro/email.avsc",
          },
          match_pattern: { type: "string", default: ".*", "x-advanced": true },
        },
      }),
    },
    {
      ...common,
      id: "utils.algorithm.compose_reply",
      name: "Compose email reply",
      kind: "ALGORITHM",
      stepType: "algorithm",
      parametersSchemaJson: JSON.stringify({
        type: "object",
        properties: {
          generation: {
            type: "string",
            title: "Generation method",
            enum: ["template", "scribe"],
            default: "template",
          },
          template: {
            type: "string",
            title: "Reply template",
            format: "multiline",
            default: "Hello {{ sender }}",
          },
          model_alias: {
            type: "string",
            title: "Scribe model",
            format: "model-alias",
          },
        },
      }),
    },
    {
      ...common,
      id: "utils.output.reply",
      name: "Send email reply",
      kind: "OUTPUT",
      stepType: "sink",
      parametersSchemaJson: JSON.stringify({ type: "object", properties: {} }),
    },
  ];
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  let saved:
    | {
        pipeline_id: string;
        name: string;
        head_revision_id: string;
        published_revision_id: null;
        definition: string;
        authoring: string;
        lifecycle: string;
      }
    | undefined;
  await page.route("**/graphql", (route) => {
    const body = graphQL(route.request().postDataJSON());
    if (body.query.includes("pipelineDiagnostics"))
      return route.fulfill({ json: { data: { pipelineDiagnostics: "[]" } } });
    if (body.query.includes("pipelineComposition")) {
      const definition = parseDefinition(body.variables.definition);
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: text(body.variables.definition),
              blocks: definition.sources.length + definition.pipeline.length,
              transfers: 0,
            },
          },
        },
      });
    }
    if (body.query.includes("pipelineCapabilities"))
      return route.fulfill({
        json: { data: { pipelineCapabilities: { capabilities } } },
      });
    if (body.query.includes("scribeModels"))
      return route.fulfill({
        json: {
          data: {
            scribeModels: {
              models: [{ alias: "local", model: "local/model" }],
            },
          },
        },
      });
    if (body.query.includes("authorPipeline")) {
      saved = {
        pipeline_id: text(body.variables.id),
        name: text(body.variables.name),
        head_revision_id: "a".repeat(32),
        published_revision_id: null,
        definition: text(body.variables.definition),
        authoring: JSON.stringify({
          branches: {},
          proposals: {},
          approval: null,
          release: null,
        }),
        lifecycle: "draft",
      };
      return route.fulfill({ json: { data: { authorPipeline: saved } } });
    }
    if (body.query.includes("pipelineDefinition("))
      return route.fulfill({ json: { data: { pipelineDefinition: saved } } });
    return route.fulfill({ json: { data: {} } });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/pipeline\/[^/?]+$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pipeline/new");
  async function add(operation: string) {
    await page
      .getByRole("button", { name: "Add a block", exact: true })
      .click();
    await page.getByRole("menuitem", { name: /Installed plugins/ }).click();
    const picker = page.getByRole("dialog", {
      name: "Installed plugin blocks",
    });
    await picker.getByRole("combobox", { name: "Plugin", exact: true }).click();
    await page.getByRole("option", { name: "utils", exact: true }).click();
    await picker
      .getByRole("combobox", { name: "Plugin block", exact: true })
      .click();
    await page
      .getByRole("option", { name: `${operation} · utils 1.0.0`, exact: true })
      .click();
    await picker
      .getByRole("button", { name: "Add block", exact: true })
      .click();
  }
  await add("Read incoming emails");
  await page
    .locator('[data-pipeline-node="input"]')
    .getByRole("button", { name: "Delete", exact: true })
    .click();
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /Filter records/ }).click();
  const filter = page.locator('[data-step-kind="filter"]');
  await filter
    .getByRole("button", { name: "Configure block", exact: true })
    .click();
  const inspector = page.getByRole("region", {
    name: "Configure block",
    exact: true,
  });
  await inspector
    .getByRole("combobox", { name: "Incoming block", exact: true })
    .click();
  await page
    .getByRole("option", { name: "Read incoming emails", exact: true })
    .click();
  await inspector.getByRole("combobox", { name: "Field", exact: true }).click();
  await page.getByRole("option", { name: "Recipient", exact: true }).click();
  await inspector
    .getByRole("combobox", { name: "Operator", exact: true })
    .click();
  await page.getByRole("option", { name: "is equal to", exact: true }).click();
  await inspector
    .getByRole("textbox", { name: "Value", exact: true })
    .fill("help@example.org");
  await inspector
    .getByRole("button", { name: "Add condition", exact: true })
    .click();
  await inspector
    .getByRole("combobox", { name: "Field", exact: true })
    .last()
    .click();
  await page.getByRole("option", { name: "Subject", exact: true }).click();
  await inspector
    .getByRole("textbox", { name: "Value", exact: true })
    .last()
    .fill("Invoice");
  await inspector
    .getByRole("button", { name: "Apply changes", exact: true })
    .click();
  await add("Compose email reply");
  const compose = page.locator('[data-step-kind="algorithm"]');
  await compose
    .getByRole("button", { name: "Configure block", exact: true })
    .click();
  await inspector
    .getByRole("combobox", { name: "Incoming block", exact: true })
    .click();
  await page
    .getByRole("option", { name: "Filter records", exact: true })
    .click();
  await inspector
    .getByRole("textbox", { name: "Reply template", exact: true })
    .fill("Hello {{ sender }}, about {{ subject }}.");
  await inspector
    .getByRole("button", { name: "Apply changes", exact: true })
    .click();
  await add("Send email reply");
  const output = page.locator('[data-step-kind="sink"]');
  await output
    .getByRole("button", { name: "Configure block", exact: true })
    .click();
  await inspector
    .getByRole("combobox", { name: "Incoming block", exact: true })
    .click();
  await page
    .getByRole("option", { name: "Compose email reply", exact: true })
    .click();
  await inspector
    .getByRole("button", { name: "Apply changes", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Arrange graph", exact: true })
    .click();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect(page).toHaveURL(/\/pipeline\/pipeline-/);
  await expect(page.locator('[data-step-kind="filter"]')).toBeVisible();
  expect(saved).toBeDefined();
  const definition = parseDefinition(saved?.definition);
  expect(
    definition.pipeline.find((step: { type: string }) => step.type === "filter")
      ?.params?.conditions,
  ).toEqual([
    { field: "recipient", operator: "equals", value: "help@example.org" },
    { field: "subject", operator: "contains", value: "Invoice" },
  ]);
  expect(
    definition.pipeline.find(
      (step: { capability_id?: string }) =>
        step.capability_id === "utils.algorithm.compose_reply",
    )?.params?.template,
  ).toBe("Hello {{ sender }}, about {{ subject }}.");
  expect(Object.keys(definition.editor?.positions ?? {})).toHaveLength(4);
  await page.screenshot({
    path: testInfo.outputPath("email-pipeline-desktop.png"),
    fullPage: true,
  });
  expect(
    (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze())
      .violations,
  ).toEqual([]);
});

test("Studio switches from guided setup to its authorized workspace after export", async ({
  page,
}, testInfo) => {
  let hasPipeline = false;
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) =>
    route.fulfill({
      json: {
        data: {
          pipelineDefinitions: hasPipeline
            ? [
                {
                  pipeline_id: "existing",
                  name: "Mail",
                  head_revision_id: "a".repeat(32),
                  published_revision_id: null,
                  lifecycle: "draft",
                  branch_names: ["main"],
                },
              ]
            : [],
        },
      },
    }),
  );
  await page.addInitScript(() => {
    const key = "galadril_onboarding_state";
    if (!localStorage.getItem(key))
      localStorage.setItem(key, JSON.stringify({ isTutorialCompleted: true }));
  });
  const shell = await page.request.get("/login");
  await page.route(/\/$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Set up your workspace" }),
  ).toBeVisible();
  const create = page.getByRole("link", { name: "Create a flow" });
  await expect(create).toBeVisible();
  const pipelines = page.getByRole("region", {
    name: "Pipelines",
    exact: true,
  });
  await expect(pipelines).toBeVisible();
  await expect(pipelines.getByText("No pipelines yet")).toBeVisible();
  const guides = page.getByRole("region", { name: "Documentation" });
  await expect(
    guides.getByRole("link", { name: "Configure a pipeline" }),
  ).toHaveAttribute("href", /\/configuration\/overview\.md$/);
  await expect(guides.getByRole("link")).toHaveCount(3);
  expect(
    await create.evaluate((element) => element.clientHeight),
  ).toBeGreaterThanOrEqual(44);
  await expect(
    page.getByRole("link", { name: "Build a dashboard" }),
  ).toHaveCount(0);
  await page.screenshot({
    path: testInfo.outputPath("studio-first-visit.png"),
  });
  hasPipeline = true;
  await page.reload();

  const navigation = page.getByRole("navigation", {
    name: "Studio navigation",
  });
  await expect(
    navigation.getByRole("link", { name: "Registry" }),
  ).toHaveAttribute("href", "/ontology");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await skip.focus();
  await skip.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  const first = page.getByRole("listitem").filter({
    has: page.getByRole("heading", {
      name: "Processing Pipelines",
      exact: true,
    }),
  });
  await expect(
    page.getByRole("heading", { name: "Processing Pipelines", exact: true }),
  ).toBeVisible({ timeout: 60000 });
  await expect(page.locator('a[href="/pipeline/new"]')).toHaveCount(0);
  await expect(first.getByText("Validated", { exact: true })).toBeVisible();
  await expect(
    pipelines.getByRole("link", { name: "Mail", exact: true }),
  ).toBeVisible();
  const table = pipelines.getByRole("table");
  expect(
    await table.evaluate((element) => {
      const workspace = element.closest("main");
      return workspace && element.clientWidth / workspace.clientWidth;
    }),
  ).toBeGreaterThan(0.85);
  await page.screenshot({
    path: testInfo.outputPath("studio-first-visit-pipelines.png"),
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page
      .getByRole("main")
      .evaluate((element) => element.scrollWidth <= element.clientWidth),
  ).toBe(true);
  const pipelineLink = pipelines.getByRole("link", {
    name: "Mail",
    exact: true,
  });
  await pipelineLink.scrollIntoViewIfNeeded();
  await expect(pipelineLink).toBeInViewport();
  await page.screenshot({
    path: testInfo.outputPath("studio-first-visit-mobile.png"),
  });
  await page.setViewportSize({ width: 1440, height: 1000 });

  await page.evaluate(() => {
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({
        hasCreatedPipeline: true,
        hasIngestedData: true,
        isTutorialCompleted: true,
      }),
    );
  });
  await page.reload();
  await page
    .getByRole("link", { name: "Build a dashboard", exact: true })
    .click();
  await page.getByRole("button", { name: "Add a widget" }).click();
  await page.getByRole("menuitem", { name: "Line Chart", exact: true }).click();
  const chart = page.getByRole("region", { name: "New Chart", exact: true });
  await expect(
    chart.getByText("No data to display.", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("group", { name: "New Chart", exact: true })
    .getByRole("button", { name: "Edit", exact: true })
    .click();
  const config = page.getByRole("dialog", { name: "Configure: LineChart" });
  await expect(config).toBeVisible();
  await expect(config).toHaveAttribute("aria-modal", "true");
  const modal = page.locator("cds-modal[open]");
  await expect(modal).toHaveCount(1);
  const title = modal.getByRole("textbox", {
    name: "Component Title",
    exact: true,
  });
  await expect(title).toBeFocused();
  await title.fill("Message volume");
  await modal.getByRole("button", { name: "Save", exact: true }).click();
  await expect(config).toBeHidden();
  await expect(
    page.getByRole("region", { name: "Message volume", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("studio-builder-chart-desktop.png"),
  });
  const download = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "Save Dashboard", exact: true })
    .click();
  const exported = parseObject(
    await readFile(await (await download).path(), "utf8"),
  );
  expect(exported).toMatchObject({
    layout: expect.arrayContaining([
      expect.objectContaining({
        type: "LineChart",
        config: {
          title: "Message volume",
          data: [],
          categories: [],
          iconRef: "ChartBarIcon",
        },
      }),
    ]),
  });
  await page
    .getByRole("link", { name: "Galadril Studio", exact: true })
    .click();

  await expect(
    page.getByRole("heading", { name: "Workspace overview" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Set up your workspace" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("link", { name: "Mail", exact: true }),
  ).toHaveAttribute("href", "/pipeline/existing");
  await page.screenshot({
    path: testInfo.outputPath("studio-overview-desktop.png"),
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("link", { name: "Mail", exact: true }),
  ).toBeVisible();
  expect(
    await page
      .getByRole("main")
      .evaluate((element) => element.scrollWidth <= element.clientWidth),
  ).toBe(true);
  await page.screenshot({
    path: testInfo.outputPath("studio-overview-mobile.png"),
    fullPage: true,
  });
});

test("partitioned inference authors a GOL plan and refines a signed result", async ({
  page,
}) => {
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  let composed: Definition | undefined;
  let revision: string | null = null;
  let saved: Definition | undefined;
  let lifecycle = "draft";
  let id = "";
  const operations: string[] = [];
  const artifact = () => ({
    pipeline_id: id,
    name: saved?.name,
    head_revision_id: revision,
    published_revision_id: lifecycle === "deployed" ? "abc" : null,
    definition: JSON.stringify(saved),
    authoring: "{}",
    lifecycle,
  });
  const targets = {
    gol_event_symbol_key: "test::Output",
    gol_symbol_key: "test::Entity",
    gol_transfer_symbol_key: "test::Output",
  };
  let declarationId = "";
  let requestId = "";
  await page.route("**/staging/control-upload", (route) => {
    expect(route.request().method()).toBe("PUT");
    const file = parseObject(route.request().postData());
    const body = record(file.galadril_partition);
    requestId = text(body.request_id);
    expect(body).toEqual({
      pipeline: id,
      step: saved?.pipeline[0]?.step,
      revision: "abc",
      request_id: requestId,
      inputs: [
        { kind: "replay", run_id: "d".repeat(64), data_digest: "e".repeat(64) },
      ],
      overrides: { ["a".repeat(32)]: "split" },
    });
    expect(requestId).toHaveLength(36);
    expect(requestId).toBe(declarationId);
    return route.fulfill({ status: 200, body: "" });
  });
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("uploadDestinations"))
      return route.fulfill({
        json: {
          data: {
            uploadDestinations: [
              {
                destination: "Evidence",
                scope: "pipeline",
                groupId: "default",
                pipelineId: id,
                revisionId: "abc",
                sourceId: saved?.sources[0]?.id,
                formats: [{ mediaType: "text/plain", extensions: ["txt"] }],
                maxBytes: 65536,
                metadata: [],
                effects: ["admission"],
              },
            ],
          },
        },
      });
    if (query.includes("requestStagingUpload")) {
      declarationId = text(record(variables.declaration).idempotencyKey);
      expect(variables.declaration).toMatchObject({
        name: "partition.txt",
        mime: "text/plain",
        pipelineId: id,
        revisionId: "abc",
        sourceId: saved?.sources[0]?.id,
      });
      expect(variables.group).toBe("default");
      return route.fulfill({
        json: {
          data: {
            requestStagingUpload: {
              stageStatus: "reserved",
              uploadUrl: "/staging/control-upload",
              headers: stagingHeaders(variables.declaration),
              stagingKey: "control-upload",
            },
          },
        },
      });
    }
    if (query.includes("completeUpload")) {
      expect(variables).toEqual({
        group: "default",
        key: "control-upload",
        name: "partition.txt",
      });
      return route.fulfill({
        json: { data: { completeUpload: "tenant/raw/default/partition.txt" } },
      });
    }
    if (query.includes("authorPipeline")) {
      expect(variables.expected).toBe(revision);
      const operation = text(parseObject(variables.command).operation);
      operations.push(operation);
      id = text(variables.id);
      saved = parseDefinition(variables.definition);
      lifecycle =
        operation === "publish"
          ? "published"
          : operation === "deploy"
            ? "deployed"
            : "draft";
      revision = String(operations.length).padStart(32, "0");
      return route.fulfill({ json: { data: { authorPipeline: artifact() } } });
    }
    if (query.includes("bindGolOntology")) {
      expect(variables).toMatchObject({ id, revision, ontology: "test" });
      const step = saved?.pipeline.find((item) => item.step === variables.step);
      if (!step) throw new Error("Missing step");
      operations.push("bind_" + step.type);
      step.ontology_required = true;
      revision = String(operations.length).padStart(32, "0");
      return route.fulfill({ json: { data: { bindGolOntology: revision } } });
    }
    if (query.includes("pipelineDefinition(")) {
      expect(variables.id).toBe(id);
      return route.fulfill({
        json: { data: { pipelineDefinition: artifact() } },
      });
    }
    if (query.includes("pipelineComposition")) {
      composed = parseDefinition(variables.definition);
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: JSON.stringify(composed),
              blocks: 2,
              transfers: 0,
            },
          },
        },
      });
    }
    if (query.includes("partitionReports")) {
      if (new URL(page.url()).pathname === "/builder") {
        expect(variables.run).toBe("d".repeat(64));
      }
      const report = {
        pipeline: variables.id,
        step: variables.step,
        model: "extension.Location",
        version: "1.0.0",
        revision: "abc",
        generation: "published",
        data_digest: "e".repeat(64),
        run_id: "d".repeat(64),
        request_id: requestId,
        aggregate: {
          prediction: {
            origin: 1,
            step: 2,
            point: [12, 15],
            quantiles: [{ probability: 0.9, values: [14, 17] }],
          },
        },
        nodes: [
          {
            key: "a".repeat(32),
            label: "",
            size: 5,
            parent: null,
            depth: 0,
            estimate: { values: { location: 12 } },
            decision: "keep",
          },
        ],
      };
      return route.fulfill({
        json: { data: { partitionReports: [JSON.stringify(report)] } },
      });
    }
    return route.fulfill({
      json: {
        data: {
          pipelineDiagnostics: "[]",
          pipelineCapabilities: { capabilities: [] },
        },
      },
    });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/pipeline\/[^/?]+$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.route("**/builder", (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.goto("/pipeline/new");
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /^Model/ }).click();
  await page.getByRole("button", { name: "Partitioned inference" }).click();
  const panel = page.locator('[data-ui="pipeline-inspector"]');
  await panel.getByRole("combobox", { name: "Incoming block" }).click();
  await page.getByRole("option", { name: "input", exact: true }).click();
  await panel.getByLabel("Installed model ID").fill("extension.Location");
  await panel.getByLabel("GOL row type").fill("test::Row");
  await panel.getByLabel("GOL transfer target").fill("test::Output");
  await panel.getByLabel("Model fields").fill("value");
  await panel.getByText("Configure Scenario Lab", { exact: true }).click();
  await panel
    .getByRole("button", { name: "Start from the first numeric feature" })
    .click();
  await panel.getByLabel("Scenario name", { exact: true }).fill("alternative");
  await panel.getByRole("button", { name: "Configure optimization" }).click();
  const values = panel.getByLabel("Allowed values", { exact: true });
  await values.fill("0,0");
  await expect(
    panel.getByRole("button", { name: "Apply to draft", exact: true }),
  ).toBeDisabled();
  await values.fill("1,2,3");
  await panel.getByRole("button", { name: "Add constraint" }).click();
  await panel.getByLabel("Constraint limit", { exact: true }).fill("9");
  await panel.getByLabel("Intervention value", { exact: true }).fill("4");
  await panel
    .getByRole("button", { name: "Apply to draft", exact: true })
    .click();
  await expect(panel.getByText("Plan applied to draft")).toBeVisible();
  await panel.getByRole("button", { name: "Remove optimization" }).click();
  await panel.getByText("Import a proposed problem", { exact: true }).click();
  const proposal = panel.getByLabel("Proposed problem (JSON)");
  const review = panel.getByRole("button", { name: "Review in editor" });
  const early = {
    name: "early",
    variable: "reading",
    at: 1,
    until: 2,
    values: [1, 3],
    costs: [0, 1],
    when: { variable: "total", op: "le", threshold: 8 },
  };
  const late = { ...early, name: "late", at: 3, until: 4 };
  const proposed = {
    version: 1,
    solver: "adaptive",
    batch: 2,
    evaluations: 4,
    validation: 32,
    cost_limit: 1,
    decisions: [early, late],
    objectives: [
      {
        name: "reliability",
        direction: "min",
        target: 1,
        weight: 2,
        measure: {
          metric: "total",
          level: 0,
          tick: 4,
          statistic: "success",
          success: { op: "le", threshold: 10 },
        },
      },
      { name: "price", direction: "min", measure: { metric: "cost" } },
    ],
    constraints: [
      {
        name: "peak",
        op: "le",
        threshold: 12,
        measure: { metric: "total", statistic: "max" },
      },
    ],
  };
  await proposal.fill(
    JSON.stringify({ ...proposed, decisions: [early, { ...late, at: 2 }] }),
  );
  await review.click();
  await expect(panel.getByText(/Check the proposal against/)).toBeVisible();
  await proposal.fill(JSON.stringify(proposed));
  await review.click();
  await expect(values).toHaveCount(2);
  await expect(panel.getByLabel("Solver", { exact: true })).toHaveValue(
    "adaptive",
  );
  const costs = panel.getByLabel("Costs in the same order").last();
  await expect(costs).toHaveValue("0, 1");
  await costs.fill("-1, 1");
  const applyProblem = panel.getByRole("button", {
    name: "Apply to draft",
    exact: true,
  });
  await expect(applyProblem).toBeDisabled();
  await costs.fill("0, 2");
  await applyProblem.click();
  await expect(panel.getByText("Plan applied to draft")).toBeVisible();
  await expect(costs).toHaveValue("0, 2");
  await panel.getByRole("button", { name: "Remove plan", exact: true }).click();
  await expect(panel.getByLabel("Scenario name", { exact: true })).toHaveCount(
    0,
  );
  await panel.getByLabel("Field or latitude").fill("group");
  await panel.getByRole("button", { name: "Add level", exact: true }).click();
  await panel.getByLabel("Field or latitude").last().fill("region");
  await panel.getByText("Cross dimensions", { exact: true }).click();
  await panel.getByText("Forecast a series", { exact: true }).click();
  await panel.getByLabel("Time field").fill("t");
  await panel.getByLabel("Forecast horizon").fill("2");
  await panel.getByLabel("Forecast step").fill("2");
  await panel.getByRole("button", { name: "Explore signed results" }).click();
  await expect(
    panel.getByRole("cell", { name: "17", exact: true }),
  ).toBeVisible();
  await panel.getByRole("button", { name: "Subdivide", exact: true }).click();
  await expect(panel.getByText("Clear manual decisions (1)")).toBeVisible();
  await panel.getByRole("button", { name: "Apply changes" }).click();
  await expect
    .poll(() => composed?.pipeline[0])
    .toMatchObject({
      ontology_required: true,
      model: "extension.Location",
      params: {
        partition: {
          features: ["value"],
          crossed: true,
          forecast: { tick: "t", horizon: 2, step: 2 },
          axes: [
            { kind: "category", field: "group" },
            { kind: "category", field: "region" },
          ],
          overrides: { ["a".repeat(32)]: "split" },
        },
      },
    });

  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /^Output/ }).click();
  const configure = async (kind: string) => {
    await page
      .locator(`[data-step-kind="${kind}"]`)
      .getByRole("button", { name: "Configure block" })
      .click();
  };
  await configure("sink");
  await panel.getByRole("combobox", { name: "Incoming block" }).click();
  await page.getByRole("option", { name: "Model", exact: true }).click();
  for (const field of [
    "GOL event type",
    "GOL entity type",
    "GOL transfer target",
  ]) {
    await expect(panel.getByLabel(field)).toHaveValue("test::Output");
  }
  await panel.getByLabel("GOL entity type").fill("test::Entity");
  await panel.getByRole("button", { name: "Apply changes" }).click();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await page.waitForURL(/\/pipeline\/pipeline-/);
  expect(saved?.pipeline[1]?.params).toMatchObject(targets);
  expect(saved?.pipeline[1]?.capability_id).toBeUndefined();
  for (const kind of ["inference", "sink"]) {
    await configure(kind);
    if (kind === "sink")
      await expect(panel.getByLabel("GOL entity type")).toHaveValue(
        "test::Entity",
      );
    const binding = panel
      .locator("details")
      .filter({ hasText: "Bind GOL ontology" });
    await binding.locator("summary").click();
    await binding.getByLabel("Ontology ID").fill("test");
    await binding.getByRole("button", { name: "Bind GOL ontology" }).click();
    await expect(panel).toBeHidden();
    await expect(
      page.getByText("Ontology bound to the saved block."),
    ).toBeVisible();
  }
  await page
    .getByRole("button", { name: "Publish pipeline", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Deploy published revision", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Deployed", exact: true }),
  ).toBeDisabled();
  await page.getByRole("button", { name: "Upload to pipeline" }).click();
  const staging = page.getByRole("dialog", { name: "Upload a resource" });
  await expect(staging).toBeVisible();
  await staging.getByText("Processing details").click();
  await expect(staging.getByText("Published revision abc")).toBeVisible();
  await staging.getByRole("button", { name: "Cancel", exact: true }).click();
  await configure("inference");
  await panel.getByRole("button", { name: "Explore signed results" }).click();
  await expect(
    panel.getByRole("cell", { name: "17", exact: true }),
  ).toBeVisible();
  await panel.getByText("Run or refine now", { exact: true }).click();
  await panel.getByRole("combobox", { name: "Data source" }).click();
  await page.getByRole("option", { name: "Refine selected result" }).click();
  await panel.getByRole("button", { name: "Submit inference request" }).click();
  await expect(
    panel.getByText("Result received.", { exact: true }),
  ).toBeVisible();
  expect(operations).toEqual([
    "save_draft",
    "bind_inference",
    "bind_sink",
    "approve",
    "publish",
    "deploy",
  ]);

  await page.goto("/builder");
  await page.getByRole("button", { name: "Add a widget" }).click();
  await page
    .getByRole("menuitem", { name: "Partitioned inference", exact: true })
    .click();
  const widget = page.locator('[data-widget-type="Inference"]');
  await widget.getByRole("button", { name: "Edit", exact: true }).click();
  const modal = page.locator("cds-modal[open]");
  await modal.getByLabel("Pipeline ID").fill(id);
  await modal
    .getByLabel("Inference block ID")
    .fill(text(saved?.pipeline[0]?.step));
  await modal.getByLabel("Run ID (optional)").fill("d".repeat(64));
  await modal.getByRole("button", { name: "Save", exact: true }).click();
  await expect(
    widget.getByRole("cell", { name: "17", exact: true }),
  ).toBeVisible();
  await expect(widget.getByRole("button", { name: "Subdivide" })).toHaveCount(
    0,
  );
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(
    widget.getByRole("cell", { name: "17", exact: true }),
  ).toHaveCount(0);
});

test("partitioned discovery keeps signed evidence and lifecycle scoped to access", async ({
  page,
}) => {
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  let composed: Definition | undefined;

  const model = "galadril_inference.models.discovery.RobustOutlier";
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("discoveryHistory")) {
      const node = "a".repeat(32);
      const run = "b".repeat(64);
      const report = {
        pipeline: variables.id,
        step: variables.step,
        model,
        version: "1.0.0",
        revision: "abc",
        generation: "published",
        data_digest: "d".repeat(64),
        run_id: run,
        observed_ms: 1700000000000,
        event_id: "evt",
        history_limit: 32,
        aggregate: { score: 4 },
        nodes: [
          {
            key: node,
            label: "",
            size: 5,
            parent: null,
            depth: 0,
            estimate: { values: { score: 4 } },
            decision: "keep",
          },
        ],
        discovery: {
          series: "sensor",
          method: "Median deviation",
          evaluation: "Absolute score",
          assumptions: "Comparable measurements",
          alpha: 0.05,
          truncated: false,
          family_size: 1,
          axes: [{ kind: "category", field: "region" }],
          findings: [
            {
              key: "f".repeat(32),
              node,
              phenomenon: "outlier",
              kind: "score",
              active: true,
              value: 4,
              threshold: 3.5,
              evidence: { median: 2 },
              status: "opened",
              first_run: run,
              previous_run: null,
              observations: 1,
            },
          ],
        },
      };
      return route.fulfill({
        json: { data: { discoveryHistory: [JSON.stringify(report)] } },
      });
    }
    if (query.includes("pipelineComposition")) {
      composed = parseDefinition(variables.definition);
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: JSON.stringify(composed),
              blocks: 2,
              transfers: 0,
            },
          },
        },
      });
    }
    return route.fulfill({
      json: {
        data: {
          pipelineDiagnostics: "[]",
          pipelineCapabilities: { capabilities: [] },
        },
      },
    });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/pipeline\/[^/?]+$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pipeline/new");
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /^Model/ }).click();
  await page.getByRole("button", { name: "Partitioned inference" }).click();
  const panel = page.locator('[data-ui="pipeline-inspector"]');
  await panel.getByRole("combobox", { name: "Incoming block" }).click();
  await page.getByRole("option", { name: "input", exact: true }).click();

  await panel.getByLabel("Installed model ID").fill(model);
  await panel.getByLabel("GOL row type").fill("test::Row");
  await panel.getByLabel("GOL transfer target").fill("test::Output");
  await panel.getByLabel("Model fields").fill("reading");
  await panel.getByLabel("Field or latitude").fill("region");
  await panel.getByText("Automatic discovery", { exact: true }).click();
  await panel.getByLabel("Series ID").fill("sensor");
  await panel.getByLabel("Parameter name").fill("cutoff");
  await panel.getByLabel("Parameter value").fill("3.5");
  await panel
    .getByRole("button", { name: "Add parameter", exact: true })
    .click();
  await panel.getByText("Schedule discovery", { exact: true }).click();
  await panel.getByLabel("Schedule (UTC)").fill("0 8 * * 1");
  await expect(
    panel.getByRole("combobox", { name: "Incoming block" }),
  ).toHaveCount(0);
  await panel.getByRole("button", { name: "Apply changes" }).click();
  await expect
    .poll(() => composed?.pipeline[0])
    .toMatchObject({
      model,
      input_from: [],
      params: {
        trigger: "cron",
        cron: "0 8 * * 1",
        partition: {
          features: ["reading"],
          axes: [{ kind: "category", field: "region" }],
          discovery: {
            series: "sensor",
            parameters: { cutoff: 3.5 },
            alpha: 0.05,
            max_axes: 2,
            max_depth: 2,
          },
        },
      },
    });
  await page
    .locator('[data-step-kind="inference"]')
    .getByRole("button", { name: "Configure block" })
    .click();
  await panel.getByRole("button", { name: "Explore discoveries" }).click();
  const dialog = page.getByRole("dialog", { name: "Discoveries" });
  await expect(dialog.getByText("Comparable measurements")).toBeVisible();
  await expect(
    dialog.getByText("Heuristic score", { exact: true }).first(),
  ).toBeVisible();
  await expect(dialog.getByText("median", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Inspect partition" }).click();
  await expect(dialog).toHaveCount(0);
  await panel.getByRole("button", { name: "View evidence" }).click();
  await expect(panel.getByText("Comparable measurements")).toBeVisible();
  await panel.getByRole("button", { name: "Explore discoveries" }).click();
  await expect(dialog.getByText("Comparable measurements")).toBeVisible();
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(dialog).toHaveCount(0);
});

test("causal study binds a hypothesis and its outcome to the scheduled step", async ({
  page,
}) => {
  let composed: Definition | undefined;
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "author",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (query.includes("pipelineComposition")) {
      composed = parseDefinition(variables.definition);
      return route.fulfill({
        json: {
          data: {
            pipelineComposition: {
              definition: JSON.stringify(composed),
              blocks: 2,
              transfers: 0,
            },
          },
        },
      });
    }
    return route.fulfill({
      json: {
        data: {
          pipelineDiagnostics: "[]",
          pipelineCapabilities: {
            capabilities: [
              {
                id: "core.algorithm.causal",
                pluginId: "core",
                pluginVersion: "1.0.0",
                origin: "CORE",
                execution: "REGISTERED",
                kind: "ALGORITHM",
                targets: ["PIPELINE"],
                name: "Causal analysis",
                description: "Analyze an ESKG slice.",
                stepType: "causal",
                parametersSchemaJson: JSON.stringify({
                  type: "object",
                  properties: {
                    cron: { type: "string" },
                    amarth_target_outcome: { type: "string" },
                    gol_state_symbol_key: {
                      type: "string",
                      title: "State contract",
                    },
                    gol_transfer_symbol_key: {
                      type: "string",
                      title: "Transfer contract",
                    },
                  },
                  required: [
                    "amarth_target_outcome",
                    "gol_transfer_symbol_key",
                  ],
                }),
                compatibility: { allowedModels: [], requires: [] },
              },
            ],
          },
        },
      },
    });
  });
  const shell = await page.request.get("/login");
  await page.route(/\/pipeline\/[^/?]+$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/pipeline/new");
  await page.getByRole("button", { name: "Add a block", exact: true }).click();
  await page.getByRole("menuitem", { name: /^Scheduled analysis/ }).click();
  await page
    .locator('[data-step-kind="causal"]')
    .getByRole("button", { name: "Configure block" })
    .click();
  const panel = page.locator('[data-ui="pipeline-inspector"]');
  await panel.getByLabel("Schedule (UTC)").fill("0 8 * * 1");
  await panel.getByLabel("State contract").fill("test::CausalRun");
  await panel.getByLabel("Transfer contract").fill("test::Transfer");
  await panel.getByText("Causal investigation", { exact: true }).click();
  await panel
    .getByLabel("Target (entity identifier with the entity prefix)")
    .fill("entity:observed");
  await panel.getByRole("button", { name: "Start from a hypothesis" }).click();
  const editor = panel.getByLabel("Investigation contract (JSON)");
  await editor.fill("{}");
  const apply = panel.getByRole("button", { name: "Apply investigation" });
  await expect(apply).toBeDisabled();
  await editor.fill(
    JSON.stringify({
      version: 1,
      variables: [
        { name: "x", feature: "Event.x" },
        { name: "y", feature: "Event.y" },
      ],
      treatment: "x",
      outcome: "y",
      control: 0,
      intervention: 1,
      graphs: [{ name: "base", edges: [{ source: "x", target: "y" }] }],
    }),
  );
  await apply.click();
  await panel.getByRole("button", { name: "Apply changes" }).click();
  await expect
    .poll(() => composed?.pipeline[0])
    .toMatchObject({
      ontology_required: true,
      params: {
        trigger: "cron",
        cron: "0 8 * * 1",
        gol_state_symbol_key: "test::CausalRun",
        gol_transfer_symbol_key: "test::Transfer",
        target: "entity:observed",
        amarth_target_outcome: "Event.y",
        investigation: { version: 1, outcome: "y" },
      },
    });
});
