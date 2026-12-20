import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "../../testing/browser-test.ts";
import { graphQL, stagingHeaders } from "./graphql-fixture.ts";
import { parseObject, record, records, text } from "../shared/records.ts";

const readings = async (page: Page, updates = false) => {
  const shell = await page.request.get("/login");
  await page.route(/\/analytics(?:\?.*)?$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "user",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  const revision = "a".repeat(64),
    snapshot = "b".repeat(64);
  const definition = {
    version: 1,
    title: "Readings",
    group: "sensors",
    sources: [
      {
        id: "obs",
        label: "Events",
        grain: "reading",
        input: {
          kind: "events",
          ids: ["e1", "e2"],
          start_ms: 0,
          end_ms: 1000,
          fields: ["region", "reading", "station"],
        },
      },
    ],
    hierarchies: [
      { id: "sites", label: "Sites", levels: ["region", "station"] },
    ],
    fields: [
      { id: "station", label: "Station", source: "obs", kind: "text" },
      {
        id: "region",
        label: "Region",
        source: "obs",
        kind: "text",
        semantic: "region",
      },
      {
        id: "reading",
        label: "Measurement",
        source: "obs",
        kind: "decimal",
        unit: "m",
      },
    ],
    measures: [
      {
        id: "total",
        source: "obs",
        label: "Total",
        field: "reading",
        op: "sum",
        unit: "m",
      },
    ],
    widgets: [
      {
        id: "pivot",
        title: "By region",
        kind: "pivot",
        rows: ["region"],
        columns: [],
        measures: ["total"],
        width: 12,
      },
      {
        id: "kpi",
        title: "All readings",
        kind: "metric",
        rows: [],
        columns: [],
        measures: ["total"],
        width: 6,
      },
    ],
  };
  const board = {
    id: "readings",
    owned: true,
    revision,
    previous: null,
    shared: false,
    definition,
  };
  const peer = {
    ...board,
    id: "linked",
    shared: true,
    owned: false,
    definition: {
      ...definition,
      title: "Linked stations",
      widgets: definition.widgets.map((item) => ({
        ...item,
        id: "peer_" + item.id,
      })),
    },
  };
  let reads = 0;
  let saved: Record<string, unknown> | undefined;
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    const reply = (name: string, data: unknown) =>
      route.fulfill({ json: { data: { [name]: JSON.stringify(data) } } });
    if (query.includes("analyticalDashboards"))
      return reply("analyticalDashboards", {
        items: [
          {
            id: board.id,
            title: definition.title,
            owned: true,
            revision,
            shared: false,
          },
          {
            id: peer.id,
            title: peer.definition.title,
            owned: false,
            revision,
            shared: true,
          },
        ],
        after: null,
      });
    if (query.includes("analyticalDashboard(")) {
      const linked = variables.id === peer.id;
      if (!linked) reads++;
      const known = parseObject(variables.known);
      const changed = updates && reads > 1;
      if (updates && reads > 2)
        return route.fulfill({
          json: { errors: [{ extensions: { code: "FORBIDDEN" } }] },
        });
      expect(known).toEqual(linked || reads === 1 ? {} : { obs: snapshot });
      const pin = changed ? "d".repeat(64) : snapshot;
      return reply("analyticalDashboard", {
        dashboard: linked ? peer : board,
        projection: {
          snapshot: pin,
          sources:
            known.obs === pin
              ? {}
              : {
                  obs: {
                    snapshot: pin,
                    symbol: "geo::Sensor",
                    revision,
                    types: {
                      region: "String",
                      reading: "F64",
                      station: "String",
                    },
                    rows: [
                      { region: "North", reading: "32.5", station: "Alpha" },
                      {
                        region: "South",
                        reading: changed ? "23" : "12",
                        station: "Beta",
                      },
                    ],
                    ids: ["e1", "e2"],
                  },
                },
        },
      });
    }
    if (query.includes("saveAnalyticalDashboard")) {
      expect(variables.expected).toBe(revision);
      if (updates)
        return route.fulfill({
          json: { errors: [{ extensions: { code: "CONFLICT" } }] },
        });
      saved = parseObject(variables.definition);
      expect(JSON.stringify(saved)).not.toContain("North");
      return reply("saveAnalyticalDashboard", {
        ...board,
        definition: saved,
        revision: "c".repeat(64),
        previous: revision,
      });
    }
    return route.fulfill({ json: { data: { extensionUi: [] } } });
  });
  await page.goto("/analytics?id=readings");
  return { reads: () => reads, saved: () => saved };
};

test("a range tracks new matching observations through refresh, conflict and denial", async ({
  page,
}) => {
  await readings(page, true);
  const pivot = page.locator('[data-analytics-widget="pivot"]');
  await page.getByRole("combobox", { name: "Filter field" }).click();
  await page.getByRole("option", { name: "Measurement", exact: true }).click();
  await page.getByRole("checkbox", { name: "Select a range" }).check();
  await page.getByLabel("From", { exact: true }).fill("20");
  await page.getByRole("button", { name: "Apply selection" }).click();
  await expect(pivot.getByText("South", { exact: true })).toHaveCount(0);
  for (const name of ["Original", "Threshold"]) {
    await page.getByRole("button", { name: "Save selection" }).click();
    await page.getByLabel("Collection name").fill(name);
    if (name === "Threshold")
      await page.getByRole("checkbox", { name: "Dynamic" }).check();
    await page.getByRole("button", { name: "Create collection" }).click();
  }
  await page.getByRole("button", { name: "Clear selections" }).click();
  await page.getByRole("button", { name: "Threshold · Dynamic · 1" }).click();
  await expect(pivot.getByText("South", { exact: true })).toHaveCount(0);
  const refresh = page.getByRole("button", { name: "Refresh", exact: true });
  await refresh.click();
  await expect(
    page.getByRole("button", { name: "Threshold · Dynamic · 2" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Original · Static/ }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /Clear Filter .*2 records/ }),
  ).toBeVisible();
  await expect(pivot.getByText("South", { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(
    page.getByRole("button", { name: /Clear Compare .*2 records/ }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Save revision", exact: true })
    .click();
  await expect(
    page.getByText(/This dashboard has a newer revision/),
  ).toBeVisible();
  await expect(pivot).toBeVisible();
  await refresh.click();
  await expect(page.getByText(/Data could not be verified/)).toBeVisible();
  await expect(pivot).toHaveCount(0);
  await expect(page.getByText(/Threshold/)).toHaveCount(0);
});

test("linked analytics loads a revision, scopes results, pins a collection and clears access", async ({
  page,
}, info) => {
  const session = await readings(page);
  const pivot = page.locator('[data-analytics-widget="pivot"]');
  await expect(pivot.getByText("North", { exact: true }).first()).toBeVisible();
  await expect(pivot.getByText("South", { exact: true }).first()).toBeVisible();
  await page.getByRole("combobox", { name: "Filter field" }).click();
  await page.getByRole("option", { name: "Region", exact: true }).click();
  await page.getByRole("combobox", { name: "Filter value" }).click();
  await page.getByRole("option", { name: "North", exact: true }).click();
  await page.getByRole("button", { name: "Apply selection" }).click();
  await expect(pivot.getByText("South", { exact: true })).toHaveCount(0);
  expect(session.reads()).toBe(1);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(
    page.getByText("Data access rechecked. The snapshot is current."),
  ).toBeVisible();
  expect(session.reads()).toBe(2);
  await expect(pivot.getByText("South", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Save selection" }).click();
  await page.getByLabel("Collection name").fill("Test scope");
  await page.getByRole("button", { name: "Create collection" }).click();
  await page
    .getByRole("button", { name: "Save revision", exact: true })
    .click();
  await expect
    .poll(() => record(session.saved()?.state).collections)
    .toMatchObject([{ source: "obs", indices: [0] }]);
  await page.getByRole("button", { name: "Clear selections" }).click();
  await expect(pivot.getByText("South", { exact: true }).first()).toBeVisible();
  const connection = page.getByRole("combobox", {
    name: "Connect another dashboard",
  });
  await connection.click();
  await page
    .getByRole("option", { name: "Linked stations", exact: true })
    .click();
  const linkedPivot = page.locator('[data-analytics-widget="peer_pivot"]');
  const linkedSouth = linkedPivot.getByText("South", { exact: true });
  await expect(linkedSouth.first()).toBeVisible();
  const explore = (region: Locator) =>
    region
      .getByRole("row")
      .filter({ hasText: "North" })
      .getByRole("button", { name: "Explore level" })
      .first()
      .click();
  await explore(pivot);
  await expect(pivot.getByText("Alpha", { exact: true }).first()).toBeVisible();
  await expect(pivot.getByText("Beta", { exact: true })).toHaveCount(0);
  await expect(linkedSouth).toHaveCount(0);
  await pivot.getByRole("button", { name: "Roll up from Station" }).click();
  await expect(linkedSouth.first()).toBeVisible();
  await explore(linkedPivot);
  await expect(pivot.getByText("South", { exact: true })).toHaveCount(0);
  await page
    .getByRole("button", { name: "Clear both dashboards’ selections" })
    .click();
  await expect(pivot.getByText("South", { exact: true }).first()).toBeVisible();
  await connection.click();
  await page
    .getByRole("option", { name: "No connected dashboard", exact: true })
    .click();
  await expect(linkedPivot).toHaveCount(0);
  expect(session.reads()).toBe(2);
  await page.screenshot({
    path: info.outputPath("linked-analytics.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(pivot).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: info.outputPath("linked-analytics-mobile.png"),
    fullPage: true,
  });
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(pivot).toHaveCount(0);
  await expect(page.getByText("North", { exact: true })).toHaveCount(0);
});

test("linked visualizations select projected members by brush and keyboard", async ({
  page,
}, info) => {
  const shell = await page.request.get("/login");
  await page.route(/\/analytics(?:\?.*)?$/, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "user",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  const revision = "d".repeat(64),
    snapshot = "e".repeat(64);
  const roles = ["forecast", "lower", "upper", "discovery", "causal"];
  const types = {
    place: "String",
    neighbor: "String",
    time: "I64",
    lat: "F64",
    lon: "F64",
    forecast: "F64",
    lower: "F64",
    upper: "F64",
    discovery: "F64",
    causal: "F64",
  };
  const fields = Object.entries(types).map(([id, type]) => ({
    id,
    label: id,
    source: "obs",
    kind: type === "String" ? "text" : type === "I64" ? "timestamp" : "decimal",
  }));
  const measures = roles.map((role) => ({
    id: role + "Mean",
    source: "obs",
    field: role,
    label: role,
    op: "mean",
    role,
  }));
  const visual = (
    id: string,
    kind: string,
    rows: string[],
    metrics: string[],
  ) => ({
    id,
    title: id,
    kind,
    rows,
    columns: [],
    measures: metrics,
    width: 12,
    mode: "filter",
  });
  const widgets = [
    visual(
      "timeline",
      "chart",
      ["time"],
      measures.map((m) => m.id),
    ),
    visual("grid", "table", ["place"], ["forecastMean"]),
    visual("bars", "chart", ["place"], ["plain"]),
    visual("choice", "slicer", ["place"], []),
    visual("network", "graph", ["place", "neighbor"], []),
    visual("world", "map", ["lat", "lon", "place"], []),
  ];
  const definition = {
    version: 1,
    title: "Visuals",
    group: "sites",
    fields,
    measures: [
      ...measures,
      {
        id: "plain",
        source: "obs",
        label: "Unadjusted series",
        field: "forecast",
        op: "mean",
      },
    ],
    widgets,
    sources: [
      {
        id: "obs",
        label: "Sites",
        grain: "site",
        input: {
          kind: "events",
          ids: ["e1", "e2"],
          fields: Object.keys(types),
          start_ms: 0,
          end_ms: 3000,
        },
      },
    ],
  };
  const board = {
    id: "visuals",
    owned: true,
    revision,
    previous: null,
    shared: false,
    definition,
  };
  const rows = [
    {
      place: "North",
      neighbor: "South",
      time: "1000",
      lat: "41.9",
      lon: "12.5",
      forecast: "10",
      lower: "6",
      upper: "12",
      discovery: "2",
      causal: "-3",
    },
    {
      place: "South",
      neighbor: "North",
      time: "2000",
      lat: "50",
      lon: "8",
      forecast: "7",
      lower: "3",
      upper: "9",
      discovery: "1",
      causal: "0",
    },
  ];
  await page.route("**/graphql", (route) => {
    const { query } = graphQL(route.request().postDataJSON());
    const reply = (name: string, data: unknown) =>
      route.fulfill({ json: { data: { [name]: JSON.stringify(data) } } });
    if (query.includes("analyticalDashboards"))
      return reply("analyticalDashboards", {
        items: [
          {
            id: board.id,
            title: definition.title,
            owned: true,
            revision,
            shared: false,
          },
        ],
        after: null,
      });
    if (query.includes("analyticalDashboard("))
      return reply("analyticalDashboard", {
        dashboard: board,
        projection: {
          snapshot,
          sources: {
            obs: {
              snapshot,
              symbol: "geo::Site",
              revision,
              types,
              rows,
              ids: ["e1", "e2"],
            },
          },
        },
      });
    return route.fulfill({ json: { data: { extensionUi: [] } } });
  });
  await page.goto("/analytics?id=visuals");
  const widget = (id: string) =>
    page.locator(`[data-analytics-widget="${id}"]`);
  const timeline = widget("timeline");
  const north = widget("grid").getByText("North", { exact: true });
  const south = widget("grid").getByText("South", { exact: true });
  await expect(north).toBeVisible();
  await expect(south).toBeVisible();
  await expect(
    widget("grid").getByText("1 record", { exact: true }),
  ).toHaveCount(2);
  await expect(
    timeline.getByRole("listitem").filter({ hasText: "Reported bounds" }),
  ).toBeVisible();
  await expect(widget("bars").locator("svg").first()).toBeVisible();
  for (const id of ["network", "world", "timeline"])
    await expect(widget(id).locator("canvas").first()).toBeVisible();
  await page.screenshot({
    path: info.outputPath("linked-visuals.png"),
    fullPage: true,
  });
  await timeline
    .getByRole("combobox", { name: "Through", exact: true })
    .click();
  await page
    .getByRole("option", { name: "1970-01-01T00:00:01.000Z", exact: true })
    .click();
  await timeline
    .getByRole("button", { name: "Apply range", exact: true })
    .press("Enter");
  await expect(south).toHaveCount(0);
  await expect(north).toBeVisible();
  await page.getByRole("button", { name: "Clear selections" }).click();
  const checkbox = widget("choice").getByRole("checkbox", {
    name: "South",
    exact: true,
  });
  await checkbox.press("Space");
  await widget("choice")
    .getByRole("button", { name: "Apply selection (1)", exact: true })
    .press("Enter");
  await expect(north).toHaveCount(0);
  await expect(south).toBeVisible();
  await widget("choice")
    .getByRole("button", { name: "Clear choices", exact: true })
    .click();
  await expect(north).toBeVisible();
  await widget("grid")
    .getByRole("row")
    .filter({ hasText: "North" })
    .getByRole("button", { name: "Underlying records", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("41.9", { exact: true })).toBeVisible();
  await expect(dialog.getByText("50", { exact: true })).toHaveCount(0);
});

test("linked analytics authors a projection from Builder and stages only an explicit inference request", async ({
  page,
}) => {
  const shell = await page.request.get("/login");
  for (const path of ["builder", "analytics"])
    await page.route("**/" + path, (route) =>
      route.request().isNavigationRequest()
        ? route.fulfill({ response: shell })
        : route.continue(),
    );
  await page.route("**/auth/session", (route) =>
    route.fulfill({
      json: {
        subject: "user",
        tenant: "tenant",
        expiresAt: Math.floor(Date.now() / 1000) + 3600,
        requiresPasskey: false,
      },
    }),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  let requests = 0;
  let uploaded: Record<string, unknown> | undefined;
  const revision = "d".repeat(64),
    snapshot = "e".repeat(64);
  const pipeline = {
    pipeline_id: "analysis",
    name: "Live detector",
    head_revision_id: revision,
    published_revision_id: revision,
    lifecycle: "deployed",
  };
  await page.route("**/staging/analytical-upload", (route) => {
    uploaded = record(
      parseObject(route.request().postData()).galadril_partition,
    );
    return route.fulfill({ status: 200, body: "" });
  });
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    const reply = (name: string, data: unknown) =>
      route.fulfill({ json: { data: { [name]: data } } });
    if (query.includes("analyticalDashboards"))
      return reply(
        "analyticalDashboards",
        JSON.stringify({ items: [], after: null }),
      );
    if (
      query.includes("analyticalSnapshot") ||
      query.includes("analyticalScope")
    ) {
      const definition = parseObject(variables.definition);
      const source = records(definition.sources)[0];
      if (!source) throw new Error("Missing projection");
      const id = text(source.id);
      const input = record(source.input);
      expect(input.fields).toEqual(["dimension=region"]);
      if (query.includes("analyticalScope")) {
        requests++;
        expect(variables.snapshot).toBe(snapshot);
        expect(variables.selection).toBe(
          JSON.stringify([{ source: id, indices: [0] }]),
        );
        return reply(
          "analyticalScope",
          JSON.stringify({
            inputs: [
              {
                kind: "analytical",
                input,
                fields: ["dimension"],
                indices: [0],
                snapshot,
              },
            ],
          }),
        );
      }
      return reply(
        "analyticalSnapshot",
        JSON.stringify({
          snapshot,
          sources: {
            [id]: {
              snapshot,
              revision,
              symbol: "geo::Site",
              types: { dimension: "String" },
              ids: ["event"],
              rows: [{ dimension: "Ouest" }],
            },
          },
        }),
      );
    }
    if (query.includes("pipelineDefinitions"))
      return reply("pipelineDefinitions", [pipeline]);
    if (query.includes("pipelineDefinition("))
      return reply("pipelineDefinition", {
        ...pipeline,
        definition: JSON.stringify({
          name: "Live detector",
          version: 1,
          sources: [
            {
              id: "input",
              topic: "raw",
              match_pattern: ".*",
              schema_path: "schemas/avro/text.avsc",
            },
          ],
          pipeline: [
            {
              step: "detector",
              type: "inference",
              model: "model",
              input_from: ["input"],
              params: { partition: { version: "1" } },
            },
          ],
        }),
        authoring: "{}",
      });
    if (query.includes("uploadDestinations"))
      return reply("uploadDestinations", [
        {
          destination: "Evidence",
          scope: "pipeline",
          groupId: "default",
          pipelineId: pipeline.pipeline_id,
          revisionId: revision,
          sourceId: "input",
          formats: [{ mediaType: "text/plain", extensions: ["txt"] }],
          maxBytes: 65536,
          metadata: [],
          effects: ["admission"],
        },
      ]);
    if (query.includes("requestStagingUpload"))
      return reply("requestStagingUpload", {
        stageStatus: "reserved",
        uploadUrl: "/staging/analytical-upload",
        headers: stagingHeaders(variables.declaration),
        stagingKey: "analytical-upload",
      });
    if (query.includes("completeUpload"))
      return reply("completeUpload", "tenant/raw/default/partition.txt");
    if (query.includes("partitionReports")) {
      const report = {
        pipeline: "analysis",
        step: "detector",
        model: "model",
        version: "1.0.0",
        revision,
        generation: revision,
        request_id: uploaded?.request_id,
        run_id: "a".repeat(64),
        data_digest: "b".repeat(64),
        aggregate: { n: 1 },
        tables: {
          edges: [
            {
              source: "Intake",
              target: "Review",
              count: 2,
              example: "e0",
              successor: "e1",
            },
            {
              source: "Review",
              target: "Review",
              count: 1,
              example: "e1",
              successor: "e2",
            },
          ],
          variants: [
            {
              variant: "abc",
              path: "Intake > Review",
              objects: 2,
              example: "object1",
              duration_ms: 230,
            },
          ],
          summary: [
            {
              events: 3,
              objects: 2,
              variants: 1,
              repeats: 1,
              synchronizations: 1,
              violations: 0,
            },
          ],
        },
        nodes: [
          {
            key: "1".repeat(32),
            label: "Scope",
            parent: null,
            depth: 0,
            size: 1,
            decision: "keep",
            estimate: { values: { n: 1 } },
          },
        ],
      };
      return reply(
        "partitionReports",
        uploaded ? [JSON.stringify(report)] : [],
      );
    }
    return reply("extensionUi", []);
  });
  await page.goto("/builder");
  await page
    .getByRole("link", { name: "Linked analytics", exact: true })
    .last()
    .click();
  await page
    .getByRole("button", { name: "New dashboard", exact: true })
    .click();
  const editor = page.getByRole("dialog", { name: "Dashboard editor" });
  await editor.getByLabel("Dashboard title").fill("Typed projections");
  await editor.getByLabel("Identifiers, comma separated").fill("event");
  await editor.getByLabel("Source field").fill("region");
  await editor.getByLabel("Display name").fill("Region");
  await editor.getByRole("button", { name: "Apply configuration" }).click();
  await expect(page.getByText("Ouest", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "View mode" }).click();
  await page.getByRole("button", { name: "Run inference" }).click();
  const dialog = page.getByRole("dialog", { name: "Run inference" });
  await dialog.getByRole("combobox", { name: "Deployed pipeline" }).click();
  await page.getByRole("option", { name: "Live detector" }).click();
  await dialog.getByRole("combobox", { name: "Inference block" }).click();
  await page.getByRole("option", { name: /^detector/ }).click();
  expect(requests).toBe(0);
  await dialog
    .getByRole("button", { name: "Submit inference request" })
    .click();
  await expect
    .poll(() => uploaded)
    .toMatchObject({
      pipeline: "analysis",
      step: "detector",
      revision,
      inputs: [
        { kind: "analytical", snapshot, indices: [0], fields: ["dimension"] },
      ],
    });
  const processView = dialog.locator("[data-process-report]");
  await expect(processView.locator("[data-process-flow]")).toBeVisible();
  await processView
    .getByRole("button", { name: "Intake → Review", exact: true })
    .click();
  await expect(processView.locator("[data-process-rows]")).toContainText("e0");
  await expect(processView.locator("[data-process-rows]")).not.toContainText(
    "e2",
  );
  await processView.getByRole("combobox", { name: "Process view" }).click();
  await page.getByRole("option", { name: "Variants", exact: true }).click();
  await expect(processView.locator("[data-process-rows]")).toContainText(
    "Intake > Review",
  );
  await dialog.getByText("Run or refine now", { exact: true }).click();
  const refinement = dialog
    .locator("details")
    .filter({ hasText: "Run or refine now" });
  await refinement
    .getByRole("combobox", { name: "Decision for this run" })
    .click();
  await page.getByRole("option", { name: "Keep", exact: true }).click();
  await refinement
    .getByRole("button", { name: "Submit inference request" })
    .click();
  await expect
    .poll(() => uploaded)
    .toMatchObject({
      inputs: [
        { kind: "replay", run_id: "a".repeat(64), data_digest: "b".repeat(64) },
      ],
      overrides: { ["1".repeat(32)]: "keep" },
    });
  expect(requests).toBe(1);
});

test("causal study pins a run, explores a hypothesis and clears on denial", async ({
  page,
}) => {
  await readings(page);
  let denied = false;
  const run = "d".repeat(64);
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    if (!query.includes("analyticalSnapshot")) return route.fallback();
    if (denied)
      return route.fulfill({
        json: { errors: [{ extensions: { code: "FORBIDDEN" } }] },
      });
    const definition = parseObject(variables.definition);
    const input = record(records(definition.sources)[0]?.input);
    expect(input.run).toBe(run);
    expect(input.ids).toEqual(["entity-1"]);
    const types = Object.fromEntries(
      records(definition.fields).map((field) => [
        text(field.id),
        field.kind === "integer"
          ? "U64"
          : field.kind === "decimal"
            ? "Option<F64>"
            : "String",
      ]),
    );
    const row = {
      graph: "base",
      kind: "hypothesis",
      source: "exposure",
      target: "response",
      method: "declared",
      status: "assumed",
      detail: "declared edge",
      scale: "1",
      lag: "0",
      samples: "64",
      value: null,
      lower: null,
      upper: null,
      probability: null,
      run,
    };
    return route.fulfill({
      json: {
        data: {
          analyticalSnapshot: JSON.stringify({
            snapshot: run,
            sources: {
              study: {
                snapshot: run,
                symbol: "CausalRun",
                revision: run,
                ids: ["entity-1", "entity-1", "entity-1"],
                types,
                rows: [
                  row,
                  {
                    ...row,
                    kind: "total",
                    status: "estimated",
                    detail: "adjusted estimate",
                    value: "0",
                    lower: "-1",
                    upper: "1",
                  },
                  {
                    ...row,
                    source: "confounder",
                    detail: "alternative parent",
                  },
                ],
              },
            },
          }),
        },
      },
    });
  });
  await page.goto("/analytics");
  await page.getByText("Explore causal studies", { exact: true }).click();
  await page
    .getByRole("textbox", { name: "Study entity", exact: true })
    .fill("entity-1");
  await page.getByLabel("Study run", { exact: true }).fill(run);
  await page.getByRole("button", { name: "Open study" }).click();
  const study = page.locator("[data-study]");
  await expect(study).toContainText("alternative parent");
  await study.getByRole("button", { name: "exposure → response" }).click();
  await expect(study).not.toContainText("alternative parent");
  await expect(study).toContainText("adjusted estimate");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    study.getByRole("cell", { name: "0", exact: true }).first(),
  ).toBeVisible();
  denied = true;
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(study).toHaveCount(0);
});

test("Scenario Lab replays only the signed input and clears simulated results when access expires", async ({
  page,
}) => {
  await readings(page);
  const run = "a".repeat(64),
    revision = "b".repeat(64),
    data = "d".repeat(64),
    node = "1".repeat(32);
  let uploaded: Record<string, unknown> | undefined;
  const stages: string[] = [];
  const events: Record<string, unknown>[] = [];
  const ids = ["c", "9", "8", "7"].map((digit) => digit.repeat(64));
  let staged: Record<string, unknown> | undefined;
  await page.route("**/graphql", (route) => {
    const { query, variables } = graphQL(route.request().postDataJSON());
    const reply = (name: string, value: unknown) =>
      route.fulfill({ json: { data: { [name]: value } } });
    if (query.includes("saveAnalyticalDashboard")) {
      const definition = parseObject(variables.definition);
      expect(variables.shared).toBe(false);
      const input = record(records(definition.sources)[0]?.input);
      expect(input.run).toBe(run);
      expect(input.fields).toContain("delta=@table.scenario_outcomes.delta");
      expect(
        records(definition.measures).every((item) => item.role === "simulated"),
      ).toBe(true);
      return reply(
        "saveAnalyticalDashboard",
        JSON.stringify({
          id: variables.id,
          owned: true,
          revision,
          previous: null,
          shared: false,
          definition,
        }),
      );
    }
    expect(query).not.toContain("requestStagingUpload");
    if (query.includes("stageScenarioReplay")) {
      stages.push("stage");
      expect(variables.group).toBe("default");
      staged = record(parseObject(variables.body).galadril_partition);
      return reply(
        "stageScenarioReplay",
        stages.length === 1 ? "" : "staging/replay",
      );
    }
    if (query.includes("completeUpload")) {
      stages.push("complete");
      expect(variables).toEqual({
        group: "default",
        key: "staging/replay",
        name: staged?.decision ? "decision.txt" : "scenario-report.txt",
      });
      uploaded = staged;
      if (uploaded?.decision) events.push(uploaded);
      return reply("completeUpload", "tenant/raw/default/scenario-report.txt");
    }
    if (!query.includes("partitionReports")) return route.fallback();
    const name = uploaded ? "alternative" : "stress";
    const baseline = {
      cost: 0,
      utility: -1,
      objectives: { stock: 1 },
      constraints: {},
      feasible: true,
      violations: [],
      uncertainty: { stock: 0.1 },
      success: {},
      outcomes: [{ node, depth: 0, metric: "stock", value: 1 }],
    };
    const candidate = {
      ...baseline,
      id: "c0",
      ordinal: 0,
      values: { supply: 0 },
      gain: 1,
      utility: 0,
      objectives: { stock: 0 },
      outcomes: [{ node, depth: 0, metric: "stock", value: 0 }],
    };
    const proof = "e".repeat(64);
    const optimization = {
      version: 1,
      problem: data,
      proof,
      baseline,
      solver: {
        name: "enumerate",
        version: "1",
        requirements: ["finite_domains"],
        capabilities: ["batch"],
        guarantees: ["unique"],
        classes: ["stochastic"],
      },
      status: "approximate",
      stochastic: true,
      exhaustive: true,
      cardinality: 2,
      evaluated: 2,
      candidates: [candidate],
      frontier: ["c0"],
      selected: "c0",
      reused: uploaded ? 2 : 0,
      work: uploaded ? 0 : 12,
      opportunities: [
        {
          node,
          depth: 0,
          metric: "stock",
          value: 1,
          source: "risk",
          priority: 1,
          levers: ["inflow"],
        },
      ],
      rounds: [{ start: 0, ordinals: [0, 1], rejected: [1], best: "c0" }],
      validation: candidate,
      validation_baseline: baseline,
      validation_start: 3072,
    };

    const outcomes = ["reference", name].map((scenario, index) => ({
      scenario,
      node,
      metric: "stock",
      depth: 0,
      mean: index + 1,
      p05: index,
      p50: index + 1,
      p95: index + 2,
      delta: index,
      samples: 4,
      semantics: "simulated",
    }));
    return reply("partitionReports", [
      JSON.stringify({
        pipeline: "analysis",
        step: "infer",
        model: "model",
        version: "1",
        revision,
        generation: revision,
        request_id: uploaded?.request_id,
        run_id: uploaded?.decision
          ? ids[events.length]
          : uploaded
            ? "c".repeat(64)
            : run,
        ...(uploaded?.decision
          ? {
              observed_ms: events.length,
              parent_run: ids[events.length - 1],
              decision: {
                version: 1,
                proof,
                origin: "c".repeat(64),
                phase: ["registered", "approved", "executed"][
                  events.length - 1
                ],
                sequence: events.length,
                samples: [],
                protocol: record(events[0]?.decision).protocol,
                approved: events[1]?.decision,
                execution: events[2]?.decision,
                forecasts: [
                  {
                    node,
                    depth: 0,
                    candidate: "c0",
                    mean: 0,
                    probability: null,
                    cost: 0,
                    origin: "validation",
                  },
                ],
                history: events.map((e, i) => ({
                  kind: record(e.decision).kind,
                  run: ids[i],
                  request_id: e.request_id,
                  at_ms: i + 1,
                  count: 0,
                  source: "control",
                  digest: "5".repeat(64),
                })),
              },
            }
          : {}),
        data_digest: data,
        aggregate: { n: 1 },
        nodes: [
          {
            key: node,
            label: "Scope",
            parent: null,
            depth: 0,
            size: 1,
            decision: "keep",
            estimate: { values: { n: 1 } },
          },
        ],
        scenario: {
          version: 1,
          reference: data,
          methods: [
            {
              name: "example",
              version: "1",
              semantics: "simulated",
              uncertainty: ["noise"],
              assumptions: [],
              work: 1,
            },
          ],
          optimization,
          plan: {
            optimization: {
              version: 1,
              validation: 4,
              cost_limit: 0,
              decisions: [
                {
                  name: "supply",
                  variable: "inflow",
                  values: [0, 1],
                  costs: [0, 1],
                },
              ],
              objectives: [
                {
                  name: "stock",
                  direction: "min",
                  measure: { metric: "stock" },
                },
              ],
            },
            version: 1,
            seed: 7,
            horizon: 2,
            replications: 4,
            workers: 1,
            budget: 64,
            variables: [
              {
                name: "inflow",
                field: "reading",
                mutable: true,
                min: 0,
                max: 10,
              },
              { name: "stock", value: 0 },
            ],
            stages: [
              {
                id: "flow",
                method: "example",
                version: "1",
                inputs: { x: "inflow" },
                outputs: { y: "stock" },
                options: {},
              },
            ],
            observe: ["stock"],
            target: { variable: "stock", op: "le", threshold: 3 },
            variants: [
              {
                name,
                changes: [{ variable: "inflow", value: uploaded ? 4 : 9 }],
              },
            ],
          },
          tables: {
            scenario_solutions: [
              {
                scenario: "c0",
                ordinal: 0,
                cost: 0,
                utility: 0,
                feasible: 1,
                frontier: 1,
                selected: 1,
                objective_stock: 0,
                decision_supply: 0,
              },
            ],
            scenario_outcomes: outcomes,
            scenario_trajectory: outcomes.flatMap(
              ({ scenario, node, metric, depth, mean, p05, p95 }) =>
                [1, 2].map((tick) => ({
                  scenario,
                  node,
                  metric,
                  depth,
                  tick,
                  mean,
                  p05,
                  p95,
                })),
            ),
            scenario_distribution: outcomes.map(
              ({ scenario, node, metric, depth, p05, p95 }) => ({
                scenario,
                node,
                metric,
                depth,
                lower: p05,
                upper: p95,
                count: 4,
              }),
            ),
            scenario_risk: outcomes.map(
              ({ scenario, node, metric, depth }) => ({
                scenario,
                node,
                metric,
                depth,
                probability: 0.75,
                risk: 0.25,
                threshold: 3,
                op: "le",
              }),
            ),
            scenario_sensitivity: [
              {
                scenario: name,
                node,
                metric: "stock",
                depth: 0,
                variable: "inflow",
                effect: 1,
              },
            ],
          },
        },
      }),
    ]);
  });
  await page.goto("/analytics");
  const search = page
    .locator("details")
    .filter({ has: page.getByText("Scenario Lab", { exact: true }) });
  await search.locator("summary").click();
  await search.getByLabel("Source pipeline ID").fill("analysis");
  await search.getByLabel("Source block ID").fill("infer");
  const pin = search.getByLabel("Run ID (optional)");
  const find = search.getByRole("button", { name: "Find scenarios" });
  await pin.fill("broken");
  await expect(find).toBeDisabled();
  await pin.fill("f".repeat(64));
  await find.click();
  await expect(
    search
      .getByRole("status")
      .filter({ hasText: "No readable result for this model and block." }),
  ).toBeVisible();
  await expect(search.getByRole("link")).toHaveCount(0);
  await pin.fill("");
  await find.click();
  const link = search.getByRole("link", { name: /stress/ });
  await expect(link).toHaveAttribute(
    "href",
    "/analytics?pipeline=analysis&step=infer&run=" + run,
  );
  await pin.fill(run);
  await expect(link).toHaveCount(0);
  await find.click();
  await link.click();
  await page.waitForURL((url) => url.searchParams.get("run") === run);
  const lab = page.locator("[data-scenario-lab]");
  const results = lab.locator("[data-scenario-results]");
  const studio = lab.locator("[data-optimization-studio]");
  await expect(studio).toContainText("Approximate result");
  const decisions = lab.locator("[data-decision-explorer]");
  await expect(decisions).toContainText("Decision Explorer");
  await decisions.locator("[data-decision-evidence] > summary").click();
  await expect(decisions.locator("[data-decision-evidence]")).toContainText(
    "e".repeat(64),
  );
  await expect(studio.locator("[data-frontier] svg")).toBeVisible();
  await expect(studio.locator("[data-candidate=c0]")).toContainText(
    "supply = 0",
  );
  const evidence = studio.locator("details[data-optimization-proof]");
  await evidence.locator("summary").click();
  await expect(evidence).toContainText(
    "Validation from index 3072 for 4 draws",
  );
  await expect(evidence.locator("[data-proof-digest]")).toHaveText(
    "e".repeat(64),
  );
  await expect(results).toContainText("stress");
  await expect(results).toContainText("75%");
  await expect(results).toContainText("inflow");
  await lab.getByRole("button", { name: "Save as linked dashboard" }).click();
  await expect(
    lab.getByRole("link", { name: "Open linked dashboard" }),
  ).toHaveAttribute("href", /id=board_/);
  await lab.getByRole("button", { name: "Duplicate scenario" }).click();
  await expect(lab.getByLabel("Scenario name", { exact: true })).toHaveCount(2);
  await lab
    .getByRole("button", { name: "Restore recorded interventions" })
    .click();
  await lab.getByLabel("Scenario name", { exact: true }).fill("alternative");
  const input = lab.getByLabel("Intervention value", { exact: true });
  await input.fill("11");
  const submit = lab.getByRole("button", { name: "Run scenarios" });
  await expect(submit).toBeDisabled();
  await input.fill("4");
  await expect(results).toContainText("stress");
  await lab
    .getByLabel("Replay filename", { exact: true })
    .fill("scenario-report.txt");
  await submit.click();
  await expect(
    lab.getByRole("status").filter({
      hasText: "Unavailable. Check your permissions and the saved revision.",
    }),
  ).toBeVisible();
  expect(stages).toEqual(["stage"]);
  await submit.click();
  await expect(results).toContainText("alternative");
  expect(stages).toEqual(["stage", "stage", "complete"]);
  expect(uploaded?.inputs).toEqual([
    { kind: "replay", run_id: run, data_digest: data },
  ]);
  expect(uploaded).not.toHaveProperty("overrides");
  expect(uploaded?.scenario).toEqual({
    variants: [
      {
        name: "alternative",
        changes: [{ variable: "inflow", value: 4, at: 1, until: 2 }],
      },
    ],
  });
  const entry = decisions.locator("[data-decision-entry]");
  await decisions.locator("[data-decision-entry] > summary").click();
  const register = entry.getByRole("button", { name: "Record decision event" });
  await expect(register).toBeDisabled();
  await entry.getByLabel("Population ID").fill("cohort");
  await entry.getByLabel("Success threshold").fill("2");
  await entry.locator("label").filter({ hasText: /Scope/ }).click();
  await entry.getByLabel("Decision filename").fill("decision.txt");
  await expect(register).toBeEnabled();
  await entry
    .getByText("Link a causal study (optional)", { exact: true })
    .click();
  const entity = entry.getByLabel("Study entity");
  await entity.fill("entity-1");
  await expect(register).toBeDisabled();
  await entity.clear();
  await expect(register).toBeEnabled();
  await register.click();
  await expect(decisions).toHaveAttribute("data-phase", "registered");
  expect(uploaded?.inputs).toEqual([
    { kind: "replay", run_id: "c".repeat(64), data_digest: data },
  ]);
  expect(uploaded).not.toHaveProperty("scenario");
  expect(uploaded).not.toHaveProperty("overrides");
  expect(uploaded?.decision).not.toHaveProperty("study");
  expect(uploaded?.decision).toMatchObject({
    kind: "register",
    version: 1,
    protocol: {
      population: "cohort",
      indicator: "stock",
      threshold: 2,
      nodes: [node],
      design: "observational",
      assumptions: [],
    },
  });
  await expect(submit).toHaveCount(0);
  const openEntry = async () => {
    await decisions.locator("[data-decision-entry] > summary").click();
    await entry.getByLabel("Decision filename").fill("decision.txt");
    await expect(register).toBeDisabled();
  };
  await openEntry();
  await entry
    .getByRole("combobox", { name: "Record externally approved alternative" })
    .click();
  await page.getByRole("option", { name: /^c0/ }).click();
  await entry.getByLabel("Reason for selection").fill("Pilot");
  await register.click();
  await expect(decisions).toHaveAttribute("data-phase", "approved");
  expect(uploaded?.decision).toMatchObject({
    kind: "approve",
    candidate: "c0",
    reason: "Pilot",
  });
  await openEntry();
  const fraction = entry.getByLabel("Executed fraction");
  await fraction.fill("1.2");
  await entry.getByLabel("External execution reference").fill("pilot_receipt");
  await expect(register).toBeDisabled();
  await fraction.fill("1");
  await register.click();
  await expect(decisions).toHaveAttribute("data-phase", "executed");
  expect(uploaded?.decision).toMatchObject({
    kind: "execute",
    fraction: 1,
    receipt: "pilot_receipt",
  });
  await openEntry();
  await entry.getByLabel("Pseudonymous unit ID").fill("u_1");
  await entry.getByLabel("Pre-intervention context").fill("morning");
  await entry.getByLabel("Observed value").fill("3.4");
  const time = entry.getByLabel("Observation time");
  await time.fill("1970-01-01T00:00:00.003Z");
  await expect(register).toBeDisabled();
  await time.fill("1970-01-01T00:00:00.004Z");
  await expect(register).toBeEnabled();
  const source = entry.getByRole("combobox", { name: "Source", exact: true });
  await source.click();
  await page.getByRole("option", { name: "Observation batch (JSON)" }).click();
  const batch = entry.getByLabel("Observation batch (JSON)");
  const row = {
    node,
    unit: "u_2",
    context: "night",
    value: null,
    at_ms: 4,
    arm: "chosen",
    propensity: 0.5,
  };
  await batch.fill(JSON.stringify([row, row]));
  await expect(register).toBeDisabled();
  await batch.fill(JSON.stringify([row]));
  await expect(register).toBeEnabled();
  await source.click();
  await page.getByRole("option", { name: "Authorized raw file" }).click();
  await entry.getByLabel("Raw object key").fill("observations");
  await expect(register).toBeDisabled();
  await entry.getByLabel("SHA-256 of original bytes").fill("e".repeat(64));
  await expect(register).toBeEnabled();
  await page.evaluate(() =>
    window.dispatchEvent(new Event("pengolo-access-invalidated")),
  );
  await expect(lab).toHaveCount(0);
});
