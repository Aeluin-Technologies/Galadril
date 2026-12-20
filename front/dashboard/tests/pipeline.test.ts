import {
  discoveryHistory,
  parseReport,
  refinePlan,
  sourceReference,
  replayReference,
} from "../app/utils/partition.ts";
import { required } from "./support.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  partitionEventTarget,
  parseInvestigation,
  canInvestigate,
  primaryPipelineAction,
  copyConfig,
  graphFromDefinition,
  definitionFromGraph,
  validateConnections,
} from "../app/utils/pipeline.ts";
import type { Definition, GraphNode } from "../app/utils/pipeline.ts";
import {
  parameterFields,
  resourceOptions,
  pluginConfig,
  sourceConfig,
  sourceParameters,
} from "../app/utils/plugin-blocks.ts";
import { reviewChanges } from "../app/utils/pipeline-review.ts";

test("resource choices reject duplicates, HTML payload fields and unbounded lists", () => {
  const item = { value: "field_2", label: "Research station" };
  assert.deepEqual(resourceOptions([item]), [item]);
  for (const payload of [
    null,
    [item, item],
    [{ ...item, html: "<b>" }],
    [{ ...item, value: "../path" }],
    Array.from({ length: 101 }, (_, i) => ({ ...item, value: String(i) })),
  ])
    assert.throws(() => resourceOptions(payload));
});

test("registered parameter metadata can hide fields until a matching choice", () => {
  const field = parameterFields({
    id: "fixture.algorithm.compose",
    pluginId: "fixture",
    pluginVersion: "1.0.0",
    name: "Compose",
    description: "Test a conditional parameter.",
    kind: "ALGORITHM",
    origin: "PLUGIN",
    execution: "REGISTERED",
    targets: ["PIPELINE"],
    stepType: "algorithm",
    compatibility: { allowedModels: [], requires: [] },
    parametersSchemaJson: JSON.stringify({
      properties: {
        template: {
          type: "string",
          "x-galadril-visible-when": { parameter: "mode", equals: "template" },
        },
      },
    }),
  }).find((item) => item.key === "template");

  assert.deepEqual(field?.visibleWhen, {
    parameter: "mode",
    equals: "template",
  });
});

test("a source keeps its registered schema when it only declares a constant", () => {
  const schema = "schemas/avro/signalprobe/v2.avsc";
  const config = pluginConfig({
    id: "signalprobe.input.events",
    pluginId: "signalprobe",
    pluginVersion: "7.2.1",
    origin: "PLUGIN",
    execution: "REGISTERED",
    kind: "INPUT",
    targets: ["PIPELINE"],
    name: "Read telemetry events",
    description: "Read events from a registered source.",
    stepType: "source",
    compatibility: { allowedModels: [], requires: [] },
    parametersSchemaJson: JSON.stringify({
      properties: { schema_path: { type: "string", const: schema } },
    }),
  });

  assert.equal(config.capability_version, "7.2.1");
  assert.equal(config.schema_path, schema);
});

test("review groups additions, removals and field changes by authored block", () => {
  const source = {
    id: "mail",
    topic: "raw",
    match_pattern: ".*",
    schema_path: "email.avsc",
  };
  const step = { step: "reply", type: "sink", input_from: ["mail"] };
  const before: Definition = {
    name: "Mail",
    sources: [source],
    pipeline: [step],
  };
  const after = {
    ...before,
    sources: [{ ...source, id: "new" }],
    pipeline: [{ ...step, params: { subject: "Reply" } }],
  };
  const changes = reviewChanges(before, after);
  assert.deepEqual(
    changes.map((change) => [change.id, change.kind]),
    [
      ["source:mail", "removed"],
      ["source:new", "added"],
      ["step:reply", "modified"],
    ],
  );
  assert.deepEqual(reviewChanges(before, structuredClone(before)), []);
});

test("branch origins remain explicit across nested forks and legacy revisions", async () => {
  const { parseAuthoring } = await import("../app/utils/pipeline-authoring.ts");
  const definition = { name: "Review", sources: [], pipeline: [] };
  const base = {
    definition,
    base_definition: definition,
    base_revision_id: "a".repeat(32),
    author_id: "author",
    updated_at_ms: 1,
  };
  const result = parseAuthoring({
    branches: {
      first: { ...base, parent_branch: "main" },
      nested: { ...base, parent_branch: "first" },
      legacy: base,
    },
    proposals: {},
  });
  assert.equal(result.branches.first?.parent_branch, "main");
  assert.equal(result.branches.nested?.parent_branch, "first");
  assert.equal(result.branches.legacy?.parent_branch, undefined);
});

test("registered source metadata scopes incoming events independently of the capability ID", () => {
  const account = "a".repeat(32);
  const config = sourceConfig(
    { capability_id: "fixture.input.watch" },
    { station: account },
    {
      "x-galadril-match-pattern": {
        parameter: "station",
        template: "email-{value}-[a-f0-9]+[.]json$",
      },
    },
  );
  assert.equal(config.params?.station, account);
  assert.equal(
    new RegExp(config.match_pattern ?? "").test(
      `email-${account}-${"c".repeat(32)}.json`,
    ),
    true,
  );
  assert.equal(
    new RegExp(config.match_pattern ?? "").test(
      `email-${"b".repeat(32)}-${"c".repeat(32)}.json`,
    ),
    false,
  );
  const result = graphFromDefinition(
    definitionFromGraph(
      "Mail",
      [{ id: "input", data: { stepType: "source", config } }],
      [],
    ),
  );
  assert.equal(result.nodes[0]?.data.config.params?.station, account);
});

test("stored outputs keep their installed names and identify unavailable versions", () => {
  const definition = {
    name: "Mail",
    sources: [
      {
        id: "input",
        topic: "raw",
        match_pattern: ".*",
        schema_path: "email.avsc",
      },
    ],
    pipeline: [
      {
        step: "memory",
        type: "sink",
        input_from: ["input"],
        capability_id: "core.output.hipporag2",
        capability_version: "1.0.0",
        params: {},
      },
    ],
  };
  const catalog = [
    {
      id: "core.output.hipporag2",
      pluginVersion: "1.0.0",
      name: "HippoRAG2 evidence memory",
    },
  ];
  assert.equal(
    graphFromDefinition(definition, catalog).nodes[1]?.data.title,
    "HippoRAG2 evidence memory",
  );
  assert.equal(
    graphFromDefinition(
      {
        ...definition,
        pipeline: [
          { ...definition.pipeline[0], capability_version: "missing" },
        ],
      },
      catalog,
    ).nodes[1]?.data.title,
    "core.output.hipporag2",
  );
});

test("stored pipelines round-trip both parallel sinks and route outcomes", () => {
  const definition = {
    name: "Correspondence",
    sources: [
      {
        id: "mail",
        topic: "raw",
        match_pattern: ".*",
        schema_path: "schemas/avro/email.avsc",
        source_kind: "email",
        parser: "json",
        group_id: "email",
      },
    ],
    pipeline: [
      {
        step: "choose",
        type: "route",
        routing: "metadata",
        input_from: ["mail"],
        params: { field: "sender" },
        branches: { match: ["graph", "retrieval"], other: ["ignore"] },
      },
      { step: "graph", type: "sink", input_from: ["choose"], params: {} },
      {
        step: "retrieval",
        type: "sink",
        capability_id: "core.output.hipporag2",
        capability_version: "1.0.0",
        input_from: ["choose"],
        params: {},
      },
      { step: "ignore", type: "sink", input_from: ["choose"], params: {} },
    ],
  };
  const graph = graphFromDefinition(definition);
  const restored = definitionFromGraph(
    definition.name,
    graph.nodes,
    graph.edges,
  );
  assert.deepEqual(
    restored.pipeline[0]?.branches,
    definition.pipeline[0]?.branches,
  );
  assert.equal(restored.pipeline[2]?.capability_id, "core.output.hipporag2");
  assert.equal(restored.sources[0]?.source_kind, "email");
  assert.equal(graph.edges.length, 4);
  assert.throws(() =>
    graphFromDefinition({
      ...definition,
      pipeline: [...definition.pipeline, required(definition.pipeline[0])],
    }),
  );
});

test("routing exports labeled branches and immutable pipeline references", () => {
  const nodes: GraphNode[] = [
    {
      id: "input",
      data: {
        stepType: "source",
        config: { topic: "raw", match_pattern: ".*", schema_path: "text.avsc" },
      },
    },
    {
      id: "choose",
      data: {
        stepType: "route",
        config: {
          routing: "regex",
          params: {
            field: "record.raw_payload.content",
            pattern: "appeal",
            match_branch: "legal",
            default_branch: "other",
          },
        },
      },
    },
    {
      id: "send",
      data: {
        stepType: "pipeline",
        config: {
          pipeline_ref: {
            pipeline_id: "law",
            revision_id: "a".repeat(32),
            input_source: "mail",
          },
        },
      },
    },
    { id: "other", data: { stepType: "sink", config: { params: {} } } },
  ];
  const edges = [
    { source: "input", target: "choose" },
    { source: "choose", target: "send", sourceHandle: "legal" },
    { source: "choose", target: "other", sourceHandle: "other" },
  ];
  const result = definitionFromGraph("example", nodes, edges);
  assert.deepEqual(
    result.pipeline.find((step) => step.step === "choose")?.branches,
    { legal: ["send"], other: ["other"] },
  );
  assert.equal(
    result.pipeline.find((step) => step.step === "send")?.pipeline_ref
      ?.revision_id,
    "a".repeat(32),
  );
});

test("connections reject cycles, incoming source edges, and transfer continuations", () => {
  const nodes = [
    { id: "a", data: { stepType: "source", config: {} } },
    { id: "b", data: { stepType: "sink", config: {} } },
    { id: "c", data: { stepType: "pipeline", config: {} } },
  ];
  assert.throws(() =>
    validateConnections(nodes, [
      { source: "a", target: "b" },
      { source: "b", target: "a" },
    ]),
  );
  assert.throws(() =>
    validateConnections(nodes, [{ source: "c", target: "b" }]),
  );
});

test("the editor limits transfers rather than ordinary local branches", () => {
  const source = { id: "input", data: { stepType: "source", config: {} } };
  const local = Array.from({ length: 4 }, (_, index) => ({
    id: `node${index}`,
    data: { stepType: "sink", config: {} },
  }));
  validateConnections(
    [source, ...local],
    local.map((node) => ({ source: "input", target: node.id })),
  );
  const transfers = local.map((node) => ({
    ...node,
    data: { ...node.data, stepType: "pipeline" },
  }));
  assert.throws(() => validateConnections([source, ...transfers], []));
});

test("branch labels serialize as own keys even when they match prototype names", () => {
  const nodes = [
    { id: "input", data: { stepType: "source", config: {} } },
    {
      id: "route",
      data: { stepType: "route", config: { branch_labels: ["__proto__"] } },
    },
    { id: "output", data: { stepType: "sink", config: {} } },
  ];
  const definition = definitionFromGraph("safe", nodes, [
    { source: "input", target: "route" },
    { source: "route", target: "output", sourceHandle: "__proto__" },
  ]);
  const branches = definition.pipeline.find(
    (step) => step.step === "route",
  )?.branches;
  assert.ok(branches && Object.hasOwn(branches, "__proto__"));
  assert.deepEqual(JSON.parse(JSON.stringify(branches)), {
    ["__proto__"]: ["output"],
  });
});

test("editing copies nested reactive parameters without retaining proxies", () => {
  const original = {
    params: { conditions: new Proxy({ title: "Appeal" }, {}) },
  };
  const copied = copyConfig(original);
  assert.doesNotThrow(() => structuredClone(copied));
  assert.deepEqual(copied.params, { conditions: { title: "Appeal" } });
  assert.notEqual(copied.params?.conditions, original.params.conditions);
});

test("plugin sources and handlers retain deployment version pins in exports", () => {
  const result = definitionFromGraph(
    "plugins",
    [
      {
        id: "input",
        data: {
          stepType: "source",
          config: {
            capability_id: "fixture.input.text",
            capability_version: "1.2.0",
          },
        },
      },
      {
        id: "count",
        data: {
          stepType: "algorithm",
          config: {
            capability_id: "fixture.algorithm.count",
            capability_version: "1.2.0",
            params: { limit: 2 },
          },
        },
      },
    ],
    [{ source: "input", target: "count" }],
  );
  assert.equal(result.sources[0]?.capability_id, "fixture.input.text");
  assert.equal(result.sources[0]?.capability_version, "1.2.0");
  assert.equal(result.pipeline[0]?.capability_version, "1.2.0");
});

test("plugin authoring filters executable blocks, seeds parameters, and preserves pins", async () => {
  const { pluginBlocks, pluginConfig, parseParameters } =
    await import("../app/utils/plugin-blocks.ts");
  const capability = {
    id: "fixture.algorithm.count",
    pluginId: "fixture",
    pluginVersion: "1.0.0",
    origin: "PLUGIN",
    execution: "REGISTERED",
    kind: "ALGORITHM",
    targets: ["PIPELINE"],
    name: "Count",
    description: "Count records",
    stepType: "algorithm",
    parametersSchemaJson: JSON.stringify({
      type: "object",
      properties: { limit: { type: "integer", default: 2 } },
      required: ["limit"],
    }),
    compatibility: { allowedModels: [], requires: [] },
  };
  assert.equal(
    pluginBlocks([
      capability,
      { ...capability, id: "fixture.model.text", targets: ["SCRIBE"] },
      { ...capability, stepType: "route" },
    ]).length,
    1,
  );
  assert.deepEqual(pluginConfig(capability), {
    capability_id: capability.id,
    capability_version: "1.0.0",
    params: { limit: 2 },
  });
  assert.equal(
    pluginConfig({
      ...capability,
      compatibility: { allowedModels: ["local-model"], requires: [] },
    }).model,
    "local-model",
  );
  assert.deepEqual(parseParameters('{"limit":3}'), { limit: 3 });
  assert.throws(() => parseParameters("[]"));
  assert.throws(() => parseParameters('{"bad":1e999}'));
});

test("incomplete drafts keep their layout and disconnected blocks", async () => {
  const { draftFromGraph, diagnoseGraph } =
    await import("../app/utils/pipeline.ts");
  const nodes = [
    {
      id: "draft",
      position: { x: -120, y: 480 },
      data: { stepType: "inference", config: {} },
    },
  ];
  const draft = draftFromGraph("Unfinished", nodes, []);
  assert.deepEqual(draft.editor?.positions.draft, { x: -120, y: 480 });
  assert.deepEqual(draft.pipeline[0]?.input_from, []);
  assert.deepEqual(graphFromDefinition(draft).nodes[0]?.position, {
    x: -120,
    y: 480,
  });
  assert.ok(
    diagnoseGraph(nodes, []).some(
      (issue) => issue.nodeId === "draft" && issue.code === "input",
    ),
  );
  assert.throws(() => definitionFromGraph("Unfinished", nodes, []));
});

test("unions accept several event streams while ordinary blocks reject joins", () => {
  const inputs = ["a", "b"].map((id) => ({
    id,
    data: { stepType: "source", config: {} },
  }));
  const edges = inputs.map((node) => ({ source: node.id, target: "union" }));
  const union = {
    id: "union",
    data: { stepType: "forward", config: { params: { merge: "union" } } },
  };
  assert.doesNotThrow(() => validateConnections([...inputs, union], edges));
  assert.equal(
    definitionFromGraph("Union", [...inputs, union], edges).pipeline[0]
      ?.input_from.length,
    2,
  );
  assert.throws(() =>
    validateConnections(
      [...inputs, { ...union, data: { stepType: "sink", config: {} } }],
      edges,
    ),
  );
});

test("business conditions compile recipient and subject rules without user-authored paths", async () => {
  const { conditionParams } =
    await import("../app/utils/pipeline-conditions.ts");
  const result = conditionParams("filter", [
    { field: "recipient", operator: "equals", value: "help@example.org" },
    { field: "subject", operator: "contains", value: "Invoice" },
  ]);
  assert.equal(result.mode, "filter");
  assert.deepEqual(result.conditions, [
    { field: "recipient", operator: "equals", value: "help@example.org" },
    { field: "subject", operator: "contains", value: "Invoice" },
  ]);
  assert.throws(() =>
    conditionParams("filter", [
      { field: "subject", operator: "contains", value: "" },
    ]),
  );
});

test("connection repair is a reviewable proposal that never mutates the graph", async () => {
  const { proposeConnectionRepair } = await import("../app/utils/pipeline.ts");
  const nodes = [
    { id: "a", data: { stepType: "source", config: {} } },
    { id: "b", data: { stepType: "sink", config: {} } },
  ];
  const edges = [
    { source: "a", target: "b" },
    { source: "a", target: "b" },
  ];
  const proposal = proposeConnectionRepair(nodes, edges);
  assert.equal(edges.length, 2);
  assert.equal(proposal.removed.length, 1);
  assert.equal(proposal.edges.length, 1);
});

test("catalog forms preserve business help and hide fixed source implementation settings", async () => {
  const { parameterFields } = await import("../app/utils/plugin-blocks.ts");
  const fields = parameterFields({
    id: "mail",
    pluginId: "utils",
    pluginVersion: "1.0.0",
    origin: "PLUGIN",
    execution: "REGISTERED",
    kind: "INPUT",
    targets: ["PIPELINE"],
    name: "Mail",
    description: "",
    stepType: "source",
    compatibility: { allowedModels: [], requires: [] },
    parametersSchemaJson: JSON.stringify({
      type: "object",
      properties: {
        template: {
          type: "string",
          title: "Reply template",
          description: "Use sender and subject variables.",
          format: "multiline",
        },
        parser: {
          type: "string",
          const: "json",
          default: "json",
          "x-advanced": true,
        },
      },
    }),
  });
  assert.equal(fields[0]?.help, "Use sender and subject variables.");
  assert.equal(fields[0]?.format, "multiline");
  assert.equal(fields[1]?.advanced, true);
});

test("typed record ports reject unknown handle identities", () => {
  const nodes = [
    { id: "input", data: { stepType: "source", config: {} } },
    { id: "sink", data: { stepType: "sink", config: {} } },
  ];
  assert.throws(() =>
    validateConnections(nodes, [
      { source: "input", target: "sink", sourceHandle: "embedding" },
    ]),
  );
  assert.throws(() =>
    validateConnections(nodes, [
      { source: "input", target: "sink", targetHandle: "control" },
    ]),
  );
  assert.doesNotThrow(() =>
    validateConnections(nodes, [
      {
        source: "input",
        target: "sink",
        sourceHandle: "record",
        targetHandle: "record",
      },
    ]),
  );
});

test("editing configuration preserves every existing route outcome and union input", async () => {
  const { replaceIncomingConnection } =
    await import("../app/utils/pipeline.ts");
  const edges = [
    { id: "match", source: "route", target: "sink", sourceHandle: "match" },
    { id: "other", source: "route", target: "sink", sourceHandle: "other" },
  ];
  assert.deepEqual(
    replaceIncomingConnection(edges, "sink", "route", "match", false),
    edges,
  );
  const inputs = [
    { id: "a", source: "a", target: "union" },
    { id: "b", source: "b", target: "union" },
  ];
  assert.deepEqual(
    replaceIncomingConnection(inputs, "union", "a", "", true),
    inputs,
  );
});

test("graph arrangement follows dependencies and keeps parallel inputs distinct", async () => {
  const { arrangeGraph } = await import("../app/utils/pipeline.ts");
  const nodes = ["a", "b", "union", "sink"].map((id) => ({
    id,
    data: {
      stepType: id === "a" || id === "b" ? "source" : "forward",
      config: { params: { merge: "union" } },
    },
  }));
  const positions = arrangeGraph(nodes, [
    { source: "a", target: "union" },
    { source: "b", target: "union" },
    { source: "union", target: "sink" },
  ]);
  assert.notEqual(positions.a?.y, positions.b?.y);
  assert.ok((positions.union?.x ?? 0) > (positions.a?.x ?? 0));
  assert.ok((positions.sink?.x ?? 0) > (positions.union?.x ?? 0));
});

test("primary action follows the saved revision lifecycle without deploying dirty edits", () => {
  assert.equal(primaryPipelineAction(true, "deployed", "main"), "save");
  assert.equal(primaryPipelineAction(false, "draft", "main"), "publish");
  assert.equal(primaryPipelineAction(false, "approved", "main"), "publish");
  assert.equal(primaryPipelineAction(false, "published", "main"), "deploy");
  assert.equal(primaryPipelineAction(false, "deployed", "main"), "deployed");
  assert.equal(primaryPipelineAction(false, "draft", "experiment"), "save");
});

test("a timer starts a graph and can pass its result to an output", () => {
  const nodes = [
    { id: "input", data: { stepType: "source", config: {} } },
    {
      id: "timer",
      data: { stepType: "causal", config: { params: { trigger: "cron" } } },
    },
    { id: "output", data: { stepType: "sink", config: {} } },
  ];
  assert.throws(() =>
    validateConnections(nodes, [{ source: "input", target: "timer" }]),
  );
  assert.doesNotThrow(() =>
    validateConnections(nodes, [{ source: "timer", target: "output" }]),
  );
  const standalone = definitionFromGraph("Scheduled", nodes.slice(1), [
    { source: "timer", target: "output" },
  ]);
  assert.deepEqual(standalone.sources, []);
  assert.deepEqual(standalone.pipeline[0]?.input_from, []);
});

test("refinement keeps ancestors reachable and discards stale descendant choices", () => {
  const root = "a".repeat(32),
    child = "b".repeat(32);
  const request = {
    pipeline: "p",
    step: "s",
    revision: "v1",
    model: "m",
    version: "1",
    generation: "g",
    data_digest: "d",
    aggregate: { total: 42, label: "ok", vector: [0.2, 0.8] },
    nodes: [
      {
        key: root,
        parent: null,
        depth: 0,
        size: 3,
        label: "",
        decision: "split",
        estimate: { values: { total: 42 } },
      },
      {
        key: child,
        parent: root,
        depth: 1,
        size: 3,
        label: "group",
        decision: "keep",
        estimate: { values: { total: 42 } },
      },
    ],
  };
  const report = parseReport(JSON.stringify(request), "p", "s");
  assert.throws(() =>
    parseReport(
      JSON.stringify({ ...request, decision: { version: 1 } }),
      "p",
      "s",
    ),
  );
  assert.equal(report.aggregate[1]?.score, "ok");
  assert.equal(report.aggregate[2]?.score, "0.2, 0.8");
  assert.throws(() => parseReport(JSON.stringify(request), "other", "s"));
  assert.throws(() =>
    parseReport(
      JSON.stringify({ ...request, nodes: [request.nodes[1]] }),
      "p",
      "s",
    ),
  );
  const tables = { edges: [{ source: "A", target: "B", count: 2 }] };
  const decode = (raw: unknown) =>
    parseReport(JSON.stringify({ ...request, tables: raw }), "p", "s");
  assert.deepEqual(decode(tables).tables, tables);
  const local = parseReport(
    JSON.stringify({
      ...request,
      tables,
      nodes: request.nodes.map((node) =>
        node.key === child ? { ...node, tables } : node,
      ),
    }),
    "p",
    "s",
  );
  assert.deepEqual(local.nodes[1]?.tables, tables);
  for (const rows of [
    [],
    [{}, {}],
    [{ x: null }],
    [{ x: 1 }, { x: "2" }],
    [{ x: 1 }, { z: 2 }],
    Array.from({ length: 513 }, () => ({ x: 1 })),
  ])
    assert.throws(() => decode({ edges: rows }));
  const plan = refinePlan({}, report, child, "split");
  assert.deepEqual(plan.overrides, { [root]: "split", [child]: "split" });
  assert.deepEqual(refinePlan(plan, report, root, "merge").overrides, {
    [root]: "merge",
  });
});

test("partition transfer and direct ESKG event must name the same GOL type", async () => {
  const { diagnoseGraph } = await import("../app/utils/pipeline.ts");
  const definition: Definition = {
    name: "Report",
    sources: [
      {
        id: "input",
        topic: "raw",
        match_pattern: ".*",
        schema_path: "text.avsc",
      },
    ],
    pipeline: [
      {
        step: "predict",
        type: "inference",
        model: "test.Model",
        input_from: ["input"],
        ontology_required: true,
        params: {
          partition: {
            features: ["v"],
            axes: [{ field: "k", kind: "category" }],
            version: "1.0.0",
          },
          gol_symbol_key: "test::Row",
          gol_transfer_symbol_key: "test::Report",
        },
      },
      {
        step: "store",
        type: "sink",
        input_from: ["predict"],
        params: { gol_event_symbol_key: "test::Wrong" },
      },
    ],
  };
  const graph = graphFromDefinition(definition);
  const sink = required(graph.nodes.find((node) => node.id === "store"));
  assert.deepEqual(diagnoseGraph(graph.nodes, graph.edges), [
    { code: "field", nodeId: "store", field: "gol_event_symbol_key" },
  ]);
  sink.data.config.params = { gol_event_symbol_key: "test::Report" };
  assert.deepEqual(diagnoseGraph(graph.nodes, graph.edges), []);
  const saved = definitionFromGraph("Report", graph.nodes, graph.edges);
  assert.deepEqual(saved.pipeline[1]?.input_from, ["predict"]);
  assert.equal(saved.pipeline[1]?.params?.gol_event_symbol_key, "test::Report");
  assert.equal(saved.pipeline[1]?.capability_id, undefined);
  sink.data.config.capability_id = "core.output.eskg";
  assert.equal(
    partitionEventTarget(
      graph.nodes.find((node) => node.id === "predict"),
      sink,
    ),
    undefined,
  );
});

test("forecast views align quantiles, crossed axes and sample intervals", () => {
  const values = {
    origin: -2,
    step: 2,
    point: [4, 8],
    quantiles: [
      { probability: 0.1, values: [3, 7] },
      { probability: 0.9, values: [5, 9] },
    ],
  };
  const statistical = {
    method: "bootstrap",
    level: 0.95,
    lower: 2,
    upper: 11,
    target: "mean",
    samples: 42,
  };
  const key = "a".repeat(32);
  const envelope = {
    pipeline: "p",
    step: "s",
    revision: "r",
    generation: "g",
    data_digest: "d",
    model: "m",
    version: "1",
    aggregate: { prediction: values },
    nodes: [
      {
        key,
        parent: null,
        depth: 0,
        size: 42,
        label: "",
        decision: "split",
        estimate: { values: { prediction: values, mean: 3 }, statistical },
      },
      {
        key: "b".repeat(32),
        parent: key,
        axis_index: 2,
        depth: 1,
        size: 6,
        label: "a",
        decision: "leaf",
        estimate: {
          values: { result: { fields: { label: "a", vector: [4, 6] } } },
        },
      },
    ],
  };
  const read = (aggregate: unknown) =>
    parseReport(
      JSON.stringify({ ...envelope, aggregate: { prediction: aggregate } }),
      "p",
      "s",
    );
  const report = read(values);
  assert.deepEqual(report.forecasts[0]?.point, [4, 8]);
  assert.deepEqual(report.forecasts[0]?.ticks, ["0", "2"]);
  assert.deepEqual(report.nodes[0]?.statistical, statistical);
  assert.equal(report.nodes[1]?.axis, 2);
  assert.equal(report.nodes[1]?.values[1]?.score, "4, 6");
  assert.throws(() =>
    read({ ...values, quantiles: [{ probability: 0.01, values: [1] }] }),
  );
  assert.throws(() => read({ ...values, step: 0 }));
  assert.throws(() => read({ ...values, origin: Number.MAX_SAFE_INTEGER }));
  assert.throws(() =>
    read({
      ...values,
      quantiles: [
        { probability: 0.1, values: [1, 6] },
        { probability: 0.9, values: [4, 3] },
      ],
    }),
  );
  assert.throws(() =>
    read({ ...values, quantiles: [{ probability: 1, values: [1, 6] }] }),
  );
  assert.throws(() => read({ ...values, point: [null, null] }));
});

test("on demand inputs project references without copying observations or credentials", () => {
  assert.deepEqual(
    sourceReference({
      kind: "raw",
      key: "tenant/raw/g/x.txt",
      private: "secret",
    }),
    { kind: "raw", key: "tenant/raw/g/x.txt" },
  );
  assert.deepEqual(
    sourceReference({
      kind: "events",
      ids: "a, b",
      fields: "x, t",
      start: "1",
      end: "5",
    }),
    {
      kind: "events",
      ids: ["a", "b"],
      fields: ["x", "t"],
      start_ms: 1,
      end_ms: 5,
    },
  );
  assert.throws(() =>
    sourceReference({
      kind: "history",
      ids: "a",
      fields: "v",
      start: "20",
      end: "10",
    }),
  );
  assert.throws(() =>
    sourceReference({ kind: "raw", key: "https://example.test/a?token=x" }),
  );
  const run = "a".repeat(64),
    data = "b".repeat(64);
  assert.deepEqual(replayReference({ run, data, revision: "r" }, "r"), {
    kind: "replay",
    run_id: run,
    data_digest: data,
  });
  assert.throws(() => replayReference({ run, data, revision: "old" }, "r"));
});

test("discovery preserves evaluated transitions across gaps and separates series", () => {
  const node = "a".repeat(32),
    key = "b".repeat(32),
    run = (i: number) => String(i).repeat(64);
  const snapshot = (
    i: number,
    status: string,
    overrides: Record<string, unknown> = {},
    first = 1,
    axis?: number,
  ) =>
    JSON.stringify({
      pipeline: "p",
      step: "s",
      revision: "abc",
      model: "m",
      version: "1",
      generation: "g",
      data_digest: run(9),
      run_id: run(i),
      event_id: "event-" + i,
      history_limit: 32,
      observed_ms: i,
      aggregate: { score: 1 },
      nodes: [
        {
          key: node,
          label: "",
          size: 5,
          parent: null,
          depth: 0,
          estimate: { values: { score: 1 } },
          decision: axis === undefined ? "keep" : "split",
        },
        ...(axis === undefined
          ? []
          : [
              {
                key: "c".repeat(32),
                parent: node,
                label: "west",
                size: 3,
                depth: 1,
                axis_index: axis,
                estimate: { values: { score: 1 } },
                decision: "leaf",
              },
            ]),
      ],
      discovery: {
        series: "sensor",
        feature_roles: { measurement: "reading" },
        parameters: { direction: "above", horizon: 1, exact: false },
        method: "A",
        evaluation: "B",
        assumptions: "C",
        alpha: 0.05,
        truncated: false,
        family_size: 1,
        axes: [{ kind: "category", field: "region" }],
        findings: status
          ? [
              {
                key,
                node,
                phenomenon: "outlier",
                kind: "test",
                active: status !== "resolved",
                value: 1,
                threshold: 0.05,
                evidence: { median: 2 },
                p_value: status === "resolved" ? 0.7 : 0.01,
                adjusted_p: status === "resolved" ? 0.7 : 0.01,
                status,
                first_run: run(first),
                previous_run: i === first ? null : run(i === 3 ? 1 : i - 1),
                observations: i === first ? 1 : i - 1,
                ...overrides,
              },
            ]
          : [],
      },
    });
  const snapshots = [
    snapshot(1, "opened"),
    snapshot(2, ""),
    snapshot(3, "resolved"),
    snapshot(4, "reopened"),
    snapshot(5, "opened", {}, 5),
  ];
  const read = (rows: string[]) => discoveryHistory(rows, "p", "s");
  assert.equal(read(snapshots.slice(0, 2))[0]?.latest.status, "opened");
  const history = read(snapshots);
  assert.equal(history.length, 2);
  assert.deepEqual(history[0]?.latest.discovery.roles, [
    { name: "measurement", field: "reading" },
  ]);
  assert.deepEqual(history[0]?.latest.discovery.parameters, [
    { name: "direction", value: "above" },
    { name: "horizon", value: 1 },
    { name: "exact", value: false },
  ]);

  assert.deepEqual(
    history
      .find((group) => group.latest.status === "reopened")
      ?.events.map((event) => event.status),
    ["opened", "resolved", "reopened"],
  );
  const scoped = (axis: number) =>
    snapshot(1, "opened", { node: "c".repeat(32) }, 1, axis);
  assert.deepEqual(read([scoped(0)])[0]?.latest.finding.scope, [
    "1 · region = west",
  ]);
  assert.throws(() => read([scoped(2)]));
  for (const invalid of [
    { adjusted_p: 2 },
    { p_value: null },
    { probability: 1 },
    { kind: "score" },
    { kind: "prediction", probability: 0.1 },
    { node: "f".repeat(32) },
    { status: "other" },
    { first_run: "bad" },
    { evidence: { bad: "4" } },
  ]) {
    assert.throws(() => read([snapshot(1, "opened", invalid)]));
  }
  assert.throws(() =>
    read(Array.from({ length: 33 }, () => snapshot(1, "opened"))),
  );
  for (const probability of [0, 0.5, 1]) {
    const forecast = read([
      snapshot(1, "opened", {
        kind: "prediction",
        probability,
        p_value: null,
        adjusted_p: null,
      }),
    ]);
    assert.equal(forecast[0]?.latest.finding.probability, probability);
  }
});

test("investigation needs a streaming transfer sink and an independent streaming consumer", () => {
  const sink = {
    id: "sink",
    data: {
      stepType: "sink",
      config: {
        ontology_required: true,
        params: { gol_event_symbol_key: "report" },
      },
    },
  };
  const consumer = {
    id: "consumer",
    data: { stepType: "algorithm", config: { params: { trigger: "manual" } } },
  };
  const scheduled = {
    ...consumer,
    data: { ...consumer.data, config: { params: { trigger: "cron" } } },
  };
  assert.equal(canInvestigate("report", [sink, consumer]), true);
  for (const children of [
    [sink],
    [consumer],
    [sink, scheduled],
    [
      {
        ...sink,
        data: {
          ...sink.data,
          config: { ...sink.data.config, capability_id: "core.output.eskg" },
        },
      },
      consumer,
    ],
  ])
    assert.equal(canInvestigate("report", children), false);
  assert.equal(canInvestigate("another", [sink, consumer]), false);
});

test("causal investigation editor binds the declared outcome before publishing", () => {
  const draft = {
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
  };
  assert.deepEqual(parseInvestigation(JSON.stringify(draft)), {
    investigation: draft,
    amarth_target_outcome: "Event.y",
  });
  const edges = [
    { source: "u", target: "x" },
    { source: "u", target: "y" },
    { source: "x", target: "y" },
  ];
  const hidden = { name: "hidden", latent: ["u"], edges };
  assert.doesNotThrow(() =>
    parseInvestigation(JSON.stringify({ ...draft, graphs: [hidden] })),
  );
  for (const override of [
    { graphs: [{ ...hidden, latent: ["u", "x"] }] },
    { graphs: [{ ...hidden, latent: ["u", "u"] }] },
    { graphs: [{ ...hidden, latent: ["u", "unused"] }] },
    { graphs: [{ ...hidden, latent: ["u", 1] }] },
    { graphs: [{ ...hidden, latent: "u" }] },
    { graphs: [{ ...hidden, edges: [...edges, ...edges] }] },
    { graphs: [hidden, hidden] },
    { graphs: [{ name: "empty", edges: [] }] },
    {
      variables: [...draft.variables, { name: "bad name", feature: "Event.z" }],
    },
    { variables: [...draft.variables, { name: "extra", feature: "missing" }] },
    { version: 2 },
    { outcome: "z" },
    { treatment: "y" },
    { control: 1 },
    { intervention: null },
    { variables: [...draft.variables, ...draft.variables] },
    { previous_run: "stale" },
    { graphs: [{ name: "a", edges: [{ source: "x", target: "missing" }] }] },
  ])
    assert.throws(() =>
      parseInvestigation(JSON.stringify({ ...draft, ...override })),
    );
});

test("scenario edits are bounded interventions and never replace the signed scientific plan", async () => {
  const { parseScenarioPlan, scenarioControl } =
    await import("../app/utils/scenario.ts");
  const source = {
    version: 1,
    horizon: 4,
    seed: 1,
    budget: 128,
    workers: 1,
    replications: 4,
    variables: [
      { name: "x", field: "reading", mutable: true, min: 0, max: 10 },
      { name: "y", value: 0 },
    ],
    stages: [
      {
        id: "stage",
        method: "example",
        version: "1",
        inputs: { x: "x" },
        outputs: { y: "y" },
        options: {},
      },
    ],
    observe: ["y"],
    variants: [
      {
        name: "stress",
        changes: [
          {
            variable: "x",
            value: 7,
            at: 2,
            when: { variable: "y", op: "ge", threshold: 2 },
          },
        ],
      },
    ],
  };
  const plan = parseScenarioPlan(source);
  const arm = required(plan.variants[0]);
  const change = required(arm.changes[0]);
  const edit = (value: string) => ({
    ...change,
    value,
    options: { external: true },
  });
  const valid = { ...arm, changes: [edit("4.5")] };
  assert.deepEqual(scenarioControl(plan, [valid]), {
    variants: [
      {
        name: "stress",
        changes: [
          {
            variable: "x",
            value: 4.5,
            at: 2,
            until: 4,
            when: { variable: "y", op: "ge", threshold: 2 },
          },
        ],
      },
    ],
  });
  for (const invalid of ["", " ", "10.1", "1e999", "-1", "0x3"])
    assert.throws(() =>
      scenarioControl(plan, [{ ...arm, changes: [edit(invalid)] }]),
    );
  for (const changes of [
    [],
    [change, change],
    [{ ...change, variable: "y" }],
    [{ ...change, at: "5" }],
    [{ ...change, until: "1" }],
  ])
    assert.throws(() => scenarioControl(plan, [{ ...arm, changes }]));
  for (const variants of [[], [valid, valid], [{ ...arm, name: "reference" }]])
    assert.throws(() => scenarioControl(plan, variants));
  assert.equal(arm.changes[0]?.value, "7");
  assert.throws(() => parseScenarioPlan({ ...source, seed: -1 }));
});

test("Scenario Lab preserves the event-only sink when a draft is reopened", () => {
  const graph = graphFromDefinition({
    name: "Test",
    sources: [
      {
        id: "input",
        topic: "raw",
        match_pattern: ".*",
        schema_path: "text.avsc",
      },
    ],
    pipeline: [
      {
        type: "inference",
        step: "infer",
        model: "m",
        input_from: ["input"],
        ontology_required: true,
        params: {
          scenario: { version: 1 },
          partition: { version: "1" },
          gol_transfer_symbol_key: "test::Out",
        },
      },
      {
        type: "sink",
        step: "output",
        input_from: ["infer"],
        params: {
          gol_event_symbol_key: "test::Out",
          gol_symbol_key: "test::Out",
          gol_transfer_symbol_key: "test::Out",
        },
      },
    ],
  });
  const saved = definitionFromGraph("Test", graph.nodes, graph.edges, true);
  assert.equal(saved.pipeline[1]?.connector, "postgres");
  assert.equal(saved.pipeline[1]?.ontology_required, true);
  assert.deepEqual(saved.pipeline[0]?.params?.scenario, { version: 1 });
  assert.equal(saved.pipeline[1]?.capability_id, undefined);
});

test("optimization preserves conditional interventions, multi-scale goals and hard limits", async () => {
  const { problemDraft, encodeProblem } =
    await import("../app/utils/optimization.ts");
  const ctx = {
    observe: ["stock"],
    horizon: 4,
    levels: [0, 1],
    variables: [{ name: "stock", bounds: { min: 0, max: 10 } }],
  };
  const node = "a".repeat(32);
  const control = {
    name: "early",
    variable: "stock",
    values: [0, 3],
    costs: [0, 1],
    at: 1,
    until: 2,
    node,
    when: { variable: "stock", op: "le", threshold: 1 },
  };
  const later = { ...control, name: "late", at: 3, until: 4 };
  const measure = {
    metric: "stock",
    level: 0,
    tick: 4,
    aggregate: "min",
    statistic: "success",
    success: { op: "ge", threshold: 3 },
  };
  const objective = {
    name: "reliability",
    direction: "min",
    target: 1,
    weight: 2,
    measure,
  };
  const problem = {
    version: 1,
    solver: "adaptive",
    solver_version: "1",
    evaluations: 4,
    validation: 32,
    batch: 2,
    cost_limit: 1,
    decisions: [control, later],
    objectives: [objective],
    constraints: [
      {
        name: "ceiling",
        op: "le",
        threshold: 7,
        measure: { metric: "stock", node, aggregate: "max", statistic: "max" },
      },
    ],
  };
  const draft = problemDraft(problem, ctx);
  assert.deepEqual(encodeProblem(draft, ctx), problem);
  const parallel = { ...later, at: 1, node: "b".repeat(32) };
  assert.equal(
    problemDraft({ ...problem, decisions: [control, parallel] }, ctx).decisions
      .length,
    2,
  );
  for (const patch of [
    { at: 2 },
    { at: 2, node: undefined },
    { at: 4, until: 3 },
    { costs: [-1, 0] },
    { costs: [0] },
    { values: [3, 3] },
    { values: [1, 11] },
    { variable: "unknown" },
    { when: { ...control.when, variable: "missing" } },
  ])
    assert.throws(() =>
      problemDraft(
        { ...problem, decisions: [control, { ...later, ...patch }] },
        ctx,
      ),
    );
  for (const patch of [
    { node },
    { level: 2 },
    { tick: 5 },
    { metric: "cost" },
    { success: null },
    { statistic: "mean" },
  ])
    assert.throws(() =>
      problemDraft(
        {
          ...problem,
          objectives: [{ ...objective, measure: { ...measure, ...patch } }],
        },
        ctx,
      ),
    );
  for (const patch of [
    { cost_limit: -1 },
    { batch: 9 },
    { validation: 1025 },
    { evaluations: 65 },
    { solver_version: "" },
    { objectives: [{ ...objective, direction: "max" }] },
    { objectives: [{ ...objective, weight: 0 }] },
    { objectives: [objective, objective] },
  ])
    assert.throws(() => problemDraft({ ...problem, ...patch }, ctx));
  assert.throws(() => encodeProblem({ ...draft, cost_limit: "Infinity" }, ctx));
});

test("signed scenarios require complete outcomes and valid probabilities on the admitted partition tree", async () => {
  const { parseScenario, scenarioControl } =
    await import("../app/utils/scenario.ts");
  const node = "a".repeat(32);
  const known = new Map([[node, 0]]);
  const rows = ["reference", "shift"].map((scenario, index) => ({
    scenario,
    node,
    metric: "stock",
    depth: 0,
    mean: index,
    delta: index,
    p05: index,
    p50: index,
    p95: index,
    samples: 1,
    semantics: "simulated",
  }));
  const plan = {
    version: 1,
    variables: [{ name: "stock", value: 0, mutable: true, min: 0, max: 10 }],
    stages: [
      {
        id: "test",
        method: "pass",
        version: "1",
        inputs: { x: "stock" },
        outputs: { y: "stock" },
      },
    ],
    observe: ["stock"],
    variants: [{ name: "shift", changes: [{ variable: "stock", value: 1 }] }],
  };
  const data = {
    version: 1,
    reference: "a".repeat(64),
    plan,
    methods: [
      {
        name: "pass",
        version: "1",
        assumptions: [],
        uncertainty: [],
        semantics: "simulated",
        work: 32,
      },
    ],
    tables: { scenario_outcomes: rows },
  };
  const parsed = required(parseScenario(data, known));
  const problem = {
    version: 1,
    cost_limit: 0,
    decisions: [
      { name: "control", variable: "stock", values: [0, 1], costs: [0, 1] },
    ],
    objectives: [
      { name: "cost", direction: "min", measure: { metric: "cost" } },
    ],
  };
  assert.throws(() =>
    parseScenario({ ...data, plan: { ...plan, optimization: problem } }, known),
  );
  assert.throws(() =>
    parseScenario(
      {
        ...data,
        proposal: {
          ...problem,
          decisions: [{ name: "control", variable: "stock", values: [11] }],
        },
      },
      known,
    ),
  );
  assert.throws(() =>
    parseScenario({ ...data, optimization: { status: "optimal" } }, known),
  );
  const { encodeProblem, problemDraft } =
    await import("../app/utils/optimization.ts");
  const draft = problemDraft(problem, parsed.plan);
  assert.deepEqual(
    problemDraft(encodeProblem(draft, parsed.plan), parsed.plan),
    draft,
  );
  assert.throws(() =>
    problemDraft({ ...problem, override: true }, parsed.plan),
  );
  const baseline = {
    cost: 0,
    utility: 0,
    objectives: { cost: 0 },
    constraints: {},
    feasible: true,
    violations: [],
    uncertainty: {},
    success: {},
    outcomes: [{ node, depth: 0, metric: "stock", value: 0 }],
  };
  const candidate = {
    ...baseline,
    id: "c0",
    ordinal: 0,
    values: { control: 0 },
    gain: 0,
  };
  const projection = {
    scenario: "c0",
    cost: 0,
    utility: 0,
    ordinal: 0,
    feasible: 1,
    frontier: 1,
    selected: 1,
    objective_cost: 0,
    decision_control: 0,
  };
  const optimization = {
    version: 1,
    problem: "a".repeat(64),
    solver: {
      name: "enumerate",
      version: "1",
      requirements: [],
      capabilities: [],
      guarantees: [],
      classes: [],
    },
    status: "approximate",
    stochastic: false,
    cardinality: 2,
    evaluated: 1,
    reused: 0,
    work: 32,
    exhaustive: false,
    opportunities: [],
    candidates: [candidate],
    frontier: ["c0"],
    selected: "c0",
    validation: null,
    validation_baseline: null,
    validation_start: 2048,
    baseline,
    rounds: [{ start: 0, ordinals: [0], rejected: [], best: "c0" }],
    proof: "c".repeat(64),
  };
  const checkpoint = {
    ...data,
    plan: { ...plan, optimization: problem },
    optimization,
    tables: { ...data.tables, scenario_solutions: [projection] },
  };
  assert.equal(parseScenario(checkpoint, known)?.optimization?.selected, "c0");
  const { parseDecision } = await import("../app/utils/decision.ts");
  const scenario = required(parseScenario(checkpoint, known));
  const origin = "d".repeat(64);
  const event = {
    run: origin,
    request_id: "73ebbccb-e46f-4efb-8773-1d79544e3de3",
    at_ms: 10,
    kind: "register",
    source: "control",
    digest: "1".repeat(64),
    count: 0,
  };
  const protocol = {
    population: "All",
    indicator: "stock",
    nodes: [node],
    objective: "max",
    threshold: 2,
    design: "observational",
    assumptions: [],
    horizon_ms: 1000,
    grace_ms: 0,
    cost_weight: 0,
    method: "paired_policy",
    method_version: "1",
  };
  const memory = {
    version: 1,
    origin,
    proof: optimization.proof,
    phase: "registered",
    sequence: 1,
    history: [event],
    protocol,
    samples: [],
    forecasts: [
      {
        node,
        depth: 0,
        candidate: "c0",
        mean: 1,
        cost: 0,
        probability: null,
        origin: "search",
      },
    ],
  };
  const readDecision = (decision: unknown) =>
    parseDecision(
      {
        parent_run: origin,
        request_id: event.request_id,
        observed_ms: event.at_ms,
        decision,
      },
      scenario.optimization,
      scenario.plan,
      known,
    );
  assert.equal(readDecision(memory)?.phase, "registered");
  const study = { entity: "entity-1", run: origin, graph: "adjusted" };
  assert.equal(
    readDecision({ ...memory, study: { ...study, digest: memory.proof } })
      ?.study?.graph,
    "adjusted",
  );
  assert.throws(() => readDecision({ ...memory, study }));
  assert.throws(() =>
    readDecision({
      ...memory,
      study: { ...study, entity: "../other", digest: memory.proof },
    }),
  );
  for (const patch of [
    { proof: "e".repeat(64) },
    { sequence: 2 },
    { phase: "learning" },
    { protocol: { ...protocol, nodes: ["0".repeat(32)] } },
    { history: [{ ...event, kind: "approve" }] },
    { history: [{ ...event, at_ms: 11 }] },
    { history: [{ ...event, request_id: "other" }] },
    { forecasts: [{ ...required(memory.forecasts[0]), probability: 2 }] },
    { proposal: problem },
  ])
    assert.throws(() => readDecision({ ...memory, ...patch }));
  const history = [
    event,
    ...["approve", "execute", "observe", "freeze", "observe"].map(
      (kind, i) => ({
        ...event,
        kind,
        at_ms: 20 + 10 * i,
        run: String(i).repeat(64),
        count: kind === "observe" ? (i === 2 ? 4 : 1) : 0,
        source: kind === "observe" ? "attested" : "control",
        request_id: event.request_id.slice(0, -1) + String(i + 4),
      }),
    ),
  ];
  const last = required(history.at(-1));
  const method = {
    name: protocol.method,
    version: "1",
    requirements: [],
    capabilities: [],
    assumptions: [],
    evaluation: [],
    learning: [],
    revision: [],
  };
  const revision = {
    version: 1,
    method: protocol.method,
    method_version: "1",
    rules: [{ node, arm: "chosen", context: "A", effect: 1 }],
    corrections: [{ node, arm: "chosen", mean: 2, probability: 0.9 }],
  };
  const prediction = {
    node,
    arm: "chosen",
    depth: 0,
    count: 1,
    mean: 0,
    forecast: 1,
    bias: 1,
    mae: 1,
    rmse: 1,
    frequency: 0,
    calibration: {
      forecast: 0.9,
      frequency: 0,
      brier: 0.81,
      lower: 0,
      upper: 0.79,
      miscalibrated: true,
    },
  };
  const assessment = {
    stage: "validation",
    method,
    review: "inconclusive",
    count: 1,
    missing: 0,
    late: 0,
    status: "abstained",
    reasons: ["missing_control"],
    failures: ["calibration"],
    revisions: ["experiment"],
    predictions: [prediction],
    policies: [],
    effects: [],
    experiment: {
      design: "randomized",
      assumptions: [],
      propensity: 0.5,
      minimum_per_arm: 2,
      gaps: ["missing_control"],
    },
  };
  const samples = [35, 36, 37, 38, 55].map((at_ms) => ({
    unit: "u" + at_ms,
    node,
    context: "A",
    arm: at_ms === 37 || at_ms === 38 ? "reference" : "chosen",
    at_ms,
    value: 0,
    propensity: 0.5,
    late: false,
  }));
  const final = {
    ...memory,
    protocol: {
      ...protocol,
      design: "randomized",
      assumptions: [
        "random_assignment",
        "no_interference",
        "consistency",
        "positive_support",
      ],
    },
    sequence: history.length,
    history,
    phase: "evaluated",
    approved: { candidate: "c0", reason: "approved" },
    execution: { fraction: 1, receipt: "receipt" },
    samples,
    revision,
    learning: {
      ...assessment,
      stage: "learning",
      count: 4,
      proposal: revision,
      status: "estimated",
      review: "pending",
      reasons: [],
      effects: [
        {
          node,
          context: "A",
          count: 1,
          chosen: 2,
          reference: 1,
          effect: 1,
          se: 1,
          gain: 1,
          preferred: "chosen",
        },
      ],
      policies: [{ name: "chosen", gain: 0, se: 0, value: 1, regret: 0 }],
    },
    evaluation: assessment,
  };
  const validate = (decision: unknown) =>
    parseDecision(
      {
        parent_run: last.run,
        request_id: last.request_id,
        observed_ms: last.at_ms,
        decision,
      },
      scenario.optimization,
      scenario.plan,
      known,
    );
  const read = required(validate(final));
  assert.equal(read.evaluation?.predictions[0]?.calibration?.drift, true);
  assert.equal(read.evaluation?.effect, null);
  assert.equal(read.learning?.effects[0]?.effect, 1);
  for (const patch of [
    { evaluation: { ...assessment, stage: "learning" } },
    { evaluation: { ...assessment, proposal: revision } },
    {
      evaluation: {
        ...assessment,
        predictions: [{ ...prediction, frequency: 3 }],
      },
    },
    { evaluation: null },
    { learning: null },
    { execution: null },
    { approved: { candidate: "missing", reason: "x" } },
    { samples: [samples[0], samples[0]] },
    { proposal: problem },
  ])
    assert.throws(() => validate({ ...final, ...patch }));
  const promoted = {
    ...final,
    proposal: problem,
    evaluation: { ...assessment, review: "improved", status: "estimated" },
  };
  assert.equal(validate(promoted)?.proposal, JSON.stringify(problem, null, 2));
  assert.throws(() =>
    validate({ ...promoted, proposal: { ...problem, cost_limit: 5 } }),
  );
  assert.throws(() =>
    validate({
      ...final,
      samples: [...samples.slice(0, 4), { ...samples[4], at_ms: 45 }],
    }),
  );

  assert.throws(() =>
    parseScenario(
      { ...checkpoint, optimization: { ...optimization, stochastic: true } },
      known,
    ),
  );
  assert.throws(() =>
    parseScenario(
      {
        ...checkpoint,
        tables: {
          ...data.tables,
          scenario_solutions: [{ ...projection, decision_control: 1 }],
        },
      },
      known,
    ),
  );
  const completed = {
    ...optimization,
    status: "optimal",
    exhaustive: true,
    evaluated: 2,
    validation_start: 3072,
    rounds: [
      ...optimization.rounds,
      { start: 1, ordinals: [1], rejected: [1], best: "c0" },
    ],
  };
  const { parseSearch } = await import("../app/utils/optimization.ts");
  assert.equal(
    parseSearch(completed, draft, known, [projection])?.status,
    "optimal",
  );
  const excluded = {
    ...completed,
    status: "infeasible",
    selected: null,
    candidates: [],
    frontier: [],
    rounds: [{ start: 0, ordinals: [0, 1], rejected: [0, 1], best: null }],
  };
  const costly = problemDraft(
    {
      ...problem,
      decisions: [
        { name: "control", variable: "stock", values: [0, 1], costs: [1, 2] },
      ],
    },
    parsed.plan,
  );
  assert.equal(parseSearch(excluded, costly, known)?.status, "infeasible");
  const tradeoff = problemDraft(
    {
      ...problem,
      objectives: [
        ...problem.objectives,
        { name: "supply", direction: "max", measure: { metric: "stock" } },
      ],
    },
    parsed.plan,
  );
  const objectives = { cost: 0, supply: 0 };
  assert.equal(
    parseSearch(
      {
        ...completed,
        status: "pareto",
        baseline: { ...baseline, objectives },
        candidates: [{ ...candidate, objectives }],
      },
      tradeoff,
      known,
      [{ ...projection, objective_supply: 0 }],
    )?.status,
    "pareto",
  );
  const independent = {
    ...completed,
    stochastic: true,
    status: "approximate",
    validation: {
      ...candidate,
      uncertainty: { cost: 0 },
      success: { cost: 1 },
    },
    validation_baseline: baseline,
  };
  const sampling = { ...draft, validation: "32" };
  assert.equal(
    parseSearch(independent, sampling, known, [projection])?.validation?.id,
    "c0",
  );
  assert.equal(
    parseSearch(
      {
        ...independent,
        status: "indeterminate",
        selected: null,
        validation: { ...candidate, feasible: false, violations: ["limit"] },
      },
      sampling,
      known,
      [{ ...projection, selected: 0 }],
    )?.selected,
    null,
  );
  for (const invalid of [
    { validation: null },
    { validation_baseline: null },
    { validation_start: 0 },
    { validation: { ...candidate, ordinal: 1 } },
    { validation: { ...candidate, values: { control: 1 } } },
    { validation: { ...candidate, feasible: false } },
    { validation: { ...candidate, success: { cost: 1.1 } } },
    { validation: { ...candidate, uncertainty: { cost: -1 } } },
    { status: "infeasible" },
    { status: "optimal" },
    { status: "pareto" },
    { frontier: ["c0", "c0"] },
    { frontier: ["missing"] },
    { selected: "missing" },
    { candidates: [candidate, candidate] },
    { cardinality: 3 },
    { exhaustive: false },
    { solver: { ...optimization.solver, version: "2" } },
    { reused: 3 },
  ])
    assert.throws(() =>
      parseSearch({ ...independent, ...invalid }, sampling, known, [
        projection,
      ]),
    );
  for (const invalid of [
    { start: 0 },
    { ordinals: [] },
    { ordinals: [1, 1] },
    { rejected: [0] },
    { rejected: [] },
    { rejected: [1, 1] },
    { best: "unknown" },
  ])
    assert.throws(() =>
      parseSearch(
        {
          ...completed,
          rounds: [
            ...optimization.rounds,
            { start: 1, ordinals: [1], rejected: [1], best: "c0", ...invalid },
          ],
        },
        draft,
        known,
        [projection],
      ),
    );
  for (const invalid of [
    { scenario: "unknown" },
    { ordinal: 1 },
    { objective_cost: 1 },
    { utility: 1 },
    { cost: 1 },
    { frontier: 0 },
    { selected: 0 },
    { feasible: 0 },
  ])
    assert.throws(() =>
      parseSearch(completed, draft, known, [{ ...projection, ...invalid }]),
    );
  assert.throws(() =>
    parseSearch(
      { ...completed, candidates: [{ ...candidate, values: { control: 1 } }] },
      draft,
      known,
      [{ ...projection, decision_control: 1 }],
    ),
  );
  assert.equal(parsed.outcomes[1]?.mean, 1);
  assert.deepEqual(parsed.risk, []);
  assert.throws(() => parseScenario(data, new Map([[node, 1]])));
  assert.throws(() =>
    parseScenario(
      { ...data, tables: { scenario_outcomes: rows.slice(0, 1) } },
      known,
    ),
  );
  assert.throws(() =>
    parseScenario(
      {
        ...data,
        tables: {
          ...data.tables,
          scenario_risk: [
            {
              scenario: "shift",
              node,
              metric: "stock",
              depth: 0,
              probability: 1.1,
              risk: 0,
              op: "le",
              threshold: 2,
            },
          ],
        },
      },
      known,
    ),
  );
  const risk = {
    scenario: "shift",
    node,
    metric: "stock",
    depth: 0,
    probability: 0.5,
    risk: 0.5,
    op: "le",
    threshold: 2,
  };
  assert.throws(() =>
    parseScenario(
      {
        ...data,
        plan: {
          ...plan,
          target: { variable: "stock", op: "le", threshold: 2 },
        },
        tables: {
          scenario_outcomes: rows.map((row) => ({
            ...row,
            semantics: "causal_intervention",
          })),
          scenario_risk: [risk],
        },
      },
      known,
    ),
  );
  for (const levels of [[0, 0], [1], [], [-1], [13]])
    assert.throws(() =>
      parseScenario({ ...data, plan: { ...plan, levels } }, known),
    );
  assert.throws(() =>
    scenarioControl(
      { ...parsed.plan, budget: 63 },
      parsed.plan.variants,
      1,
      32,
    ),
  );
});

test("editing a pipeline keeps the logical model and rejects provider overrides", () => {
  const model_requirement = {
    slot: "document.embedding",
    capability: "embedding",
  };
  const step = {
    step: "index",
    type: "inference",
    ontology_required: true,
    input_from: [],
    model_requirement,
    params: { gol_transfer_symbol_key: "article" },
  };
  const value = { name: "search", version: 1, sources: [], pipeline: [step] };
  const graph = graphFromDefinition(value);
  const saved = definitionFromGraph("search", graph.nodes, graph.edges, true);
  assert.deepEqual(
    required(saved.pipeline[0]).model_requirement,
    model_requirement,
  );
  const scheduled = {
    ...step,
    params: {
      ...step.params,
      trigger: "manual",
      cron: null,
      retry_policy: { max_retries: 0, delay_seconds: 5 },
    },
  };
  assert.doesNotThrow(() =>
    graphFromDefinition({ ...value, pipeline: [scheduled] }),
  );
  for (const invalid of [
    { model: "m" },
    { endpoint: "https://example.org" },
    { params: { ...step.params, retry_policy: { max_retries: 1 } } },
    { params: { endpoint: "url" } },
    { ontology_required: false },
    { model_requirement: { ...model_requirement, slot: ".." } },
  ]) {
    assert.throws(() =>
      graphFromDefinition({ ...value, pipeline: [{ ...step, ...invalid }] }),
    );
  }
});

test("authored ingestion declarations survive graph history and plugin source edits", () => {
  const ingestion = {
    destination: "evidence",
    ontology_id: "case",
    symbol_key: "case::File",
    max_bytes: 1024,
    formats: [{ media_type: "text/plain", extensions: ["txt"] }],
    metadata: ["title"],
    effects: ["store"],
    model_requirements: [{ slot: "extract", capability: "generation" }],
  };
  const secondary_ingestion = {
    match_pattern: "secondary.*",
    contract: {
      ...ingestion,
      destination: "attachments",
      effects: ["attach"],
      model_requirements: [],
    },
  };
  const source = {
    id: "source",
    topic: "raw",
    match_pattern: "primary.*",
    schema_path: "text.avsc",
    ingestion,
    ingestion_block: "load",
    secondary_ingestion,
    content_types: ["text/plain"],
    group_id: "inbox",
  };
  const graph = graphFromDefinition({
    name: "Case",
    sources: [source],
    pipeline: [],
  });
  const node = required(graph.nodes[0]);
  assert.equal(node.data.config.params?.ingestion, undefined);
  const draft = copyConfig(node.data.config);
  draft.ingestion?.formats[0]?.extensions.push("md");
  assert.deepEqual(node.data.config.ingestion, ingestion);
  node.data.config = sourceConfig(
    node.data.config,
    sourceParameters(node.data.config),
    {},
  );
  const result = required(
    definitionFromGraph("Case", graph.nodes, graph.edges, true).sources[0],
  );
  assert.deepEqual(result.ingestion, ingestion);
  assert.equal(result.ingestion_block, "load");
  assert.deepEqual(result.secondary_ingestion, secondary_ingestion);
  for (const malformed of [
    { ingestion: "no" },
    { ingestion: { ...ingestion, formats: [null] } },
    { secondary_ingestion: { contract: null } },
    { ingestion_block: 3 },
  ]) {
    assert.throws(() =>
      graphFromDefinition({
        name: "Case",
        sources: [{ ...source, ...malformed }],
        pipeline: [],
      }),
    );
  }
});
