import { studyBoard, studyRows } from "../app/utils/boards/study.ts";
import {
  reportDashboard,
  compareRows,
  flowGraph,
} from "../app/utils/boards/process.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  decimal,
  display,
  divide,
  fraction,
  plus,
  minus,
} from "../app/utils/analytics/decimal.ts";
import { LiveCollections } from "../app/utils/boards/collections.ts";
import { required } from "./support.ts";
import {
  AnalyticsEngine,
  parseDashboard,
  parseDefinition,
  parseDashboardTemplate,
  parseSnapshot,
  cellFilters,
  matchingRows,
  saveState,
  restoreState,
  collectionFilter,
  materialize,
} from "../app/utils/analytics/index.ts";

test("exact arithmetic keeps decimal, large integer and non-terminating ratios distinct", () => {
  assert.equal(
    display(plus(decimal("9007199254740993.99"), decimal("0.01"))),
    "9007199254740994",
  );
  assert.equal(display(minus(decimal("-0.001"), decimal("-2e-3"))), "0.001");
  assert.equal(fraction(divide(decimal("2"), decimal("6"))), "1/3");
  assert.equal(display(divide(decimal("-1"), decimal("8"))), "-0.125");
  assert.equal(display(decimal("-0")), "0");
  assert.throws(() => divide(decimal("1"), decimal("0")));
  for (const input of [
    "",
    "NaN",
    " 3",
    "1,4",
    "1e9999",
    "Infinity",
    "4+5",
    "0x20",
  ])
    assert.throws(() => decimal(input));
});

const definition = parseDefinition({
  version: 1,
  title: "Observations",
  sources: [
    {
      id: "data",
      grain: "event",
      label: "Data",
      input: {
        kind: "history",
        ids: ["X"],
        start_ms: 0,
        end_ms: 1000,
        fields: ["tags", "region", "tick", "value", "base"],
      },
    },
  ],
  fields: ["tags", "region", "tick", "value", "base"].map((id) => ({
    id,
    label: id,
    source: "data",
    ...(id === "tags"
      ? { kind: "relation", many: true }
      : id === "region"
        ? { kind: "text" }
        : id === "tick"
          ? { kind: "timestamp" }
          : { kind: "decimal", unit: "m" }),
  })),
  hierarchies: [{ id: "levels", label: "Levels", levels: ["region", "tags"] }],
  measures: [
    "sum",
    "mean",
    "median",
    "ratio",
    "count",
    "distinct",
    "min",
    "max",
  ].map((op) => ({
    id: op,
    label: op,
    field: "value",
    source: "data",
    op,
    ...(op === "ratio" ? { denominator: "base" } : {}),
  })),
  widgets: [
    {
      id: "view",
      kind: "pivot",
      title: "View",
      rows: ["region", "tags"],
      columns: ["tick"],
      measures: [
        "sum",
        "mean",
        "median",
        "ratio",
        "count",
        "distinct",
        "min",
        "max",
      ],
    },
  ],
});
const widget = required(definition.widgets[0]);
const rows = [
  {
    region: "A",
    tags: ["a", "b"],
    tick: "9007199254740993",
    value: "1",
    base: "2",
  },
  { region: "A", tags: ["a"], tick: "9007199254740992", value: "3", base: "0" },
  { region: "B", tags: [], tick: "0", value: "8", base: null },
  { region: null, tags: null, tick: "0", value: null, base: "20" },
];
const rawProjection = {
  symbol: "Example",
  revision: "r",
  snapshot: "pin",
  types: {
    region: "Option<String>",
    tags: "Option<List<Ref<core::Tag>>>",
    tick: "I64",
    value: "Option<F64>",
    base: "Option<F64>",
  },
  rows,
  ids: rows.map(() => "X"),
};
const snapshot = parseSnapshot(
  { snapshot: "s", sources: { data: rawProjection } },
  definition,
);

test("rollups and drill recompute over original rows without duplicating multivalued memberships", () => {
  const engine = new AnalyticsEngine();
  const result = engine.query(snapshot, definition, widget);
  assert.equal(engine.query(snapshot, definition, widget), result);
  const totals = result.cells.filter(
    (cell) => cell.row === "[]" && cell.column === "[]",
  );
  assert.deepEqual(
    Object.fromEntries(totals.map((cell) => [cell.measure, cell.value])),
    {
      sum: "12",
      mean: "4",
      median: "3",
      ratio: "2",
      count: "4",
      distinct: "3",
      min: "1",
      max: "8",
    },
  );
  assert.equal(result.columns[1]?.path[0]?.value, "9007199254740992");
  const region = required(
    result.rows.find(
      (axis) => axis.path.length === 1 && axis.path[0]?.value === "A",
    ),
  );
  const cell = required(
    result.cells.find(
      (c) =>
        c.row === region.key && c.column === "[]" && c.measure === "median",
    ),
  );
  assert.equal(cell.value, "2");
  assert.deepEqual(
    engine.drill(result, cell),
    matchingRows(snapshot, definition, "data", cellFilters(result, cell)),
  );
  assert.equal(engine.drill(result, cell).length, 2);
  assert.equal(
    engine
      .query(
        snapshot,
        {
          ...definition,
          measures: definition.measures.map((m) => ({
            ...m,
            nonAdditive: ["tick"],
          })),
        },
        widget,
      )
      .cells.find((c) => c.column === "[]")?.value,
    null,
  );
});
test("baseline-only members, highlight and pinned selectors retain distinct semantics", () => {
  const engine = new AnalyticsEngine();
  const filters = [{ field: "region", values: ["A"] }];
  const result = engine.query(snapshot, definition, widget, [
    ...filters,
    { field: "tick", min: "9007199254740993", mode: "highlight" },
    { field: "region", values: ["B"], mode: "compare" },
  ]);
  const total = required(
    result.cells.find(
      (c) => c.measure === "sum" && c.row === "[]" && c.column === "[]",
    ),
  );
  assert.deepEqual(
    [total.value, total.baseline, total.delta, total.highlight],
    ["4", "8", "-4", 1],
  );
  assert.ok(
    result.cells.some(
      (c) => c.measure === "sum" && c.count === 0 && c.baseline === "8",
    ),
  );
  const collection = {
    source: "data",
    label: "Static",
    id: "first",
    indices: [0],
  };
  const state = saveState(
    snapshot,
    definition,
    [...filters, collectionFilter(snapshot, definition, collection)],
    [collection],
  );
  assert.deepEqual(
    materialize(snapshot, definition, restoreState(snapshot, state)),
    { data: [0] },
  );
  const previous = parseSnapshot(
    { snapshot: "s", sources: {} },
    definition,
    snapshot,
  );
  assert.equal(previous.sources.data, snapshot.sources.data);
  assert.throws(() =>
    parseSnapshot({ snapshot: "s", sources: {} }, definition),
  );
  const changed = parseSnapshot(
    {
      snapshot: "s2",
      sources: { data: { ...rawProjection, snapshot: "new" } },
    },
    definition,
  );
  assert.throws(() => restoreState(changed, state));
});
test("untrusted templates may name fields but cannot supply storage coordinates", () => {
  const minimal = {
    ...definition,
    sources: definition.sources.map((s) => ({
      ...s,
      input: { kind: s.input.kind, fields: s.input.fields },
    })),
  };
  assert.ok(parseDashboardTemplate(minimal));
  assert.equal(parseDashboardTemplate(definition), undefined);
  assert.equal(parseDashboardTemplate({ ...minimal, state: {} }), undefined);
  assert.throws(() => parseDefinition({ ...definition, query: "SELECT" }));
  assert.throws(() =>
    parseSnapshot(
      {
        snapshot: "s",
        sources: {
          data: {
            ...rawProjection,
            rows: [{ ...rows[0], value: 1 }],
            ids: ["X"],
          },
        },
      },
      definition,
    ),
  );
});

test("join paths use foreign dimensions without duplicating orphan facts or requiring reverse keys", () => {
  const joined = parseDefinition({
    ...definition,
    sources: [
      ...definition.sources,
      {
        id: "locations",
        grain: "location",
        label: "Locations",
        input: {
          kind: "history",
          ids: ["Y"],
          start_ms: 0,
          end_ms: 1000,
          fields: ["code", "country"],
        },
      },
    ],
    fields: [
      ...definition.fields,
      ...["code", "country"].map((id) => ({
        id,
        label: id,
        source: "locations",
        kind: "text",
      })),
    ],
    relations: [
      { id: "lookup", from: "region", to: "code", cardinality: "manyToOne" },
    ],
    widgets: [{ ...widget, rows: ["country"], columns: [], measures: ["sum"] }],
  });
  const locations = {
    symbol: "Location",
    revision: "r",
    snapshot: "other",
    ids: ["X", "Y"],
    types: { code: "String", country: "String" },
    rows: [
      { code: "A", country: "FR" },
      { code: "B", country: "DE" },
    ],
  };
  const data = parseSnapshot(
    { snapshot: "s", sources: { locations, data: rawProjection } },
    joined,
  );
  const engine = new AnalyticsEngine();
  const report = engine.query(data, joined, required(joined.widgets[0]));
  assert.equal(report.cells.find((c) => c.row === '["FR"]')?.value, "4");
  assert.equal(
    matchingRows(data, joined, "data", [{ field: "country", values: ["FR"] }])
      .length,
    2,
  );
  assert.equal(
    matchingRows(data, joined, "data", [{ field: "region", values: [null] }])
      .length,
    1,
  );
  assert.throws(() =>
    parseSnapshot(
      {
        snapshot: "s",
        sources: {
          locations: {
            ...locations,
            rows: [locations.rows[0], locations.rows[0]],
          },
          data: rawProjection,
        },
      },
      joined,
    ),
  );
  const many = parseDefinition({
    ...joined,
    relations: [
      { id: "overlap", from: "tags", to: "code", cardinality: "manyToMany" },
    ],
  });
  const linked = parseSnapshot(
    {
      snapshot: "s",
      sources: {
        locations: {
          ...locations,
          rows: [
            { code: "a", country: "FR" },
            { code: "b", country: "FR" },
          ],
        },
        data: rawProjection,
      },
    },
    many,
  );
  assert.deepEqual(
    materialize(linked, many, [{ field: "country", values: ["FR"] }]).data,
    [0, 1],
  );
  assert.throws(() => engine.query(linked, many, required(many.widgets[0])));
  const independent = { ...joined, relations: [] };
  const original = engine.query(data, independent, widget);
  const update = parseSnapshot(
    {
      snapshot: "s2",
      sources: { locations: { ...locations, snapshot: "new" } },
    },
    independent,
    data,
  );
  assert.equal(
    engine.query(update, independent, widget, [
      { field: "code", values: ["A"] },
    ]),
    original,
  );
  engine.clear();
  assert.throws(() => engine.drill(original, required(original.cells[0])));
});

test("seeded permutations preserve grand totals, set idempotence and disjoint drill membership", () => {
  let seed = 81221;
  const next = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed;
  };
  const engine = new AnalyticsEngine();
  for (let iteration = 0; iteration < 48; iteration++) {
    const data = Array.from({ length: 1 + (next() % 48) }, () => ({
      ...required(rows[next() % rows.length]),
      value: next() % 5 === 0 ? null : String((next() % 100) - 50),
    }));
    const filters = [{ field: "region", values: ["A", "B"] }];
    for (const input of [data, data.toReversed()]) {
      const live = parseSnapshot(
        {
          snapshot: "s",
          sources: {
            data: { ...rawProjection, rows: input, ids: input.map(() => "X") },
          },
        },
        definition,
      );
      const expected = input.filter(
        (item) => item.region === "A" || item.region === "B",
      );
      const selected = matchingRows(live, definition, "data", [
        ...filters,
        ...filters,
      ]);
      assert.equal(selected.length, expected.length);
      const result = engine.query(live, definition, widget, filters);
      const valid = expected.flatMap((row) =>
        row.value === null ? [] : [BigInt(row.value)],
      );
      const total = required(
        result.cells.find(
          (cell) =>
            cell.row === "[]" && cell.column === "[]" && cell.measure === "sum",
        ),
      );
      assert.equal(
        total.value,
        valid.length ? String(valid.reduce((a, b) => a + b, 0n)) : null,
      );
      assert.deepEqual(engine.drill(result, total), selected);
    }
  }
});

test("admission rejects type drift, rebindings, duplicate aliases and untyped intervals", () => {
  const badType = {
    ...rawProjection,
    types: { ...rawProjection.types, tick: "String" },
  };
  assert.throws(() =>
    parseSnapshot({ snapshot: "s", sources: { data: badType } }, definition),
  );
  const alias = required(definition.sources[0]);
  assert.throws(() =>
    parseDefinition({
      ...definition,
      sources: [
        {
          ...alias,
          input: { ...alias.input, fields: ["region", "region=other"] },
        },
      ],
    }),
  );
  assert.throws(() =>
    parseDefinition({
      ...definition,
      measures: definition.measures.map((m) =>
        m.op === "count" ? { ...m, role: "lower" } : m,
      ),
    }),
  );
  assert.throws(() =>
    parseSnapshot(
      { snapshot: "s", sources: {} },
      { ...definition, sources: [{ ...alias, grain: "other" }] },
      snapshot,
    ),
  );
});

test("revoked projection identities invalidate prior drill references even with repeated pins", () => {
  const engine = new AnalyticsEngine();
  const prior = engine.query(snapshot, definition, widget);
  const refreshed = parseSnapshot(
    { snapshot: "s", sources: { data: rawProjection } },
    definition,
  );
  assert.notEqual(engine.query(refreshed, definition, widget), prior);
  assert.throws(() => engine.drill(prior, required(prior.cells[0])));
});

test("bounded row fan-out refuses an implicit Cartesian product", () => {
  const data = parseDefinition({
    ...definition,
    sources: definition.sources.map((s) => ({
      ...s,
      input: { ...s.input, fields: [...s.input.fields, "other"] },
    })),
    fields: [
      ...definition.fields,
      {
        id: "other",
        label: "Other",
        source: "data",
        kind: "relation",
        many: true,
      },
    ],
    widgets: [{ ...widget, columns: ["other"] }],
  });
  const input = parseSnapshot(
    {
      snapshot: "s",
      sources: {
        data: {
          ...rawProjection,
          types: { ...rawProjection.types, other: "List<Ref<core::Tag>>" },
          rows: rows.map((row) => ({ ...row, other: ["p", "q"] })),
        },
      },
    },
    data,
  );
  assert.throws(() =>
    new AnalyticsEngine().query(input, data, required(data.widgets[0])),
  );
});

test("semantic axes align observed and forecast values while preserving each observation grain", () => {
  const view = parseDefinition({
    ...definition,
    sources: [
      ...definition.sources,
      {
        id: "future",
        grain: "prediction",
        label: "Future",
        input: {
          kind: "pipeline",
          pipeline: "pipeline",
          step: "step",
          run: "run",
          fields: ["when", "point"],
        },
      },
    ],
    fields: [
      ...definition.fields.map((field) =>
        field.id === "tick" ? { ...field, semantic: "time" } : field,
      ),
      {
        id: "when",
        source: "future",
        kind: "timestamp",
        label: "Forecast step",
        semantic: "time",
      },
      {
        id: "point",
        source: "future",
        kind: "decimal",
        label: "Point",
        unit: "m",
      },
    ],
    measures: [
      ...definition.measures,
      {
        id: "estimate",
        label: "Future",
        field: "point",
        source: "future",
        op: "mean",
        role: "forecast",
        nonAdditive: ["when"],
      },
    ],
    widgets: [
      {
        ...widget,
        kind: "chart",
        rows: ["tick"],
        columns: [],
        measures: ["mean", "estimate"],
      },
    ],
  });
  const data = parseSnapshot(
    {
      snapshot: "s",
      sources: {
        data: rawProjection,
        future: {
          snapshot: "future",
          symbol: "Prediction",
          revision: "r",
          ids: ["x", "x"],
          types: { when: "I64", point: "F64" },
          rows: [
            { when: "9007199254740993", point: "5.1" },
            { when: "9007199254740994", point: "5.3" },
          ],
        },
      },
    },
    view,
  );
  const engine = new AnalyticsEngine();
  const report = engine.query(data, view, required(view.widgets[0]), [
    { field: "tick", min: "9007199254740993" },
  ]);
  assert.deepEqual(
    report.rows.map((item) => item.key),
    ['["9007199254740993"]', '["9007199254740994"]', "[]"],
  );
  const aligned = report.cells.filter(
    (cell) => cell.row === '["9007199254740993"]',
  );
  assert.deepEqual(
    aligned.map((cell) => cell.value),
    ["1", "5.1"],
  );
  const projected = required(
    aligned.find((cell) => cell.measure === "estimate"),
  );
  assert.equal(engine.drill(report, projected)[0]?.source, "future");
  assert.equal(
    report.cells.find(
      (cell) => cell.row === "[]" && cell.measure === "estimate",
    )?.value,
    null,
  );
});

test("stale revision alerts cannot carry obsolete row references", () => {
  const stored = {
    id: "board",
    revision: "r",
    previous: null,
    owned: true,
    shared: false,
    definition,
  };
  assert.equal(parseDashboard(stored).stale, undefined);
  assert.equal(parseDashboard({ ...stored, stale: true }).stale, true);
  assert.throws(() => parseDashboard({ ...stored, stale: 1 }));
  const state = {
    pins: { data: "a".repeat(64) },
    selections: [],
    collections: [],
  };
  assert.throws(() =>
    parseDashboard({
      ...stored,
      stale: true,
      definition: { ...definition, state },
    }),
  );
});

test("semantic alignment checks reference targets including incremental replacements", () => {
  const view = parseDefinition({
    ...definition,
    sources: [
      ...definition.sources,
      {
        id: "other",
        label: "Other",
        grain: "event",
        input: {
          kind: "history",
          ids: ["Y"],
          start_ms: 0,
          end_ms: 1000,
          fields: ["links"],
        },
      },
    ],
    fields: [
      ...definition.fields.map((field) =>
        field.id === "tags" ? { ...field, semantic: "origin" } : field,
      ),
      {
        id: "links",
        source: "other",
        kind: "relation",
        many: true,
        label: "Links",
        semantic: "origin",
      },
    ],
  });
  const other = (target: string) => ({
    ...rawProjection,
    types: { links: "List<Ref<" + target + ">>" },
    rows: rows.map((row) => ({ links: row.tags ?? [] })),
  });
  const first = parseSnapshot(
    {
      snapshot: "s",
      sources: { data: rawProjection, other: other("core::Tag") },
    },
    view,
  );
  assert.throws(() =>
    parseSnapshot(
      { snapshot: "next", sources: { other: other("core::Other") } },
      view,
      first,
    ),
  );
});

test("dynamic comparisons retain the live predicate through an empty result without storing bounds", () => {
  const live = new LiveCollections();
  const active = [
    { field: "value", mode: "filter" as const, min: "2.25", max: "4.75" },
  ];
  const initial = live.create(
    snapshot,
    definition,
    active,
    "data",
    "Window",
    true,
  );
  const fixed = live.create(
    snapshot,
    definition,
    active,
    "data",
    "Frozen",
    false,
  );
  assert.deepEqual(initial.indices, [1]);
  const comparison = live.selection(snapshot, definition, initial, true);
  const direct = live.selection(snapshot, definition, fixed, false);
  const updated = (value: string) =>
    parseSnapshot(
      {
        snapshot: value,
        sources: {
          data: {
            ...rawProjection,
            snapshot: value,
            rows: rows.map((r) => ({ ...r, value })),
          },
        },
      },
      definition,
    );
  const outside = updated("9");
  const empty = live.refresh(
    snapshot,
    outside,
    definition,
    [initial, fixed],
    [comparison, direct],
  );
  assert.deepEqual(
    empty.collections.map((c) => c.indices),
    [[]],
  );
  assert.deepEqual(
    empty.filters.map((f) => f.indices),
    [[]],
  );
  const inside = updated("4");
  const result = live.refresh(
    outside,
    inside,
    definition,
    empty.collections,
    empty.filters,
  );
  assert.deepEqual(
    result.collections.map((c) => c.indices),
    [[0, 1, 2, 3]],
  );
  assert.equal(result.filters[0]?.mode, "compare");
  assert.deepEqual(result.filters[0]?.indices, [0, 1, 2, 3]);
  const persisted = saveState(
    inside,
    definition,
    result.filters,
    result.collections,
  );
  assert.doesNotMatch(JSON.stringify(persisted), /2\.25|4\.75/);
  const reopened = new LiveCollections().refresh(
    inside,
    snapshot,
    definition,
    persisted.collections,
    [],
  );
  assert.deepEqual(
    reopened.collections.map((c) => c.indices),
    [[]],
  );
  assert.throws(() =>
    live.create(snapshot, definition, [direct], "data", "Nested", true),
  );
  assert.throws(() =>
    live.create(snapshot, definition, [], "data", "Missing", false),
  );
  assert.throws(() =>
    live.create(
      snapshot,
      definition,
      [{ field: "tags", mode: "filter", values: ["a"] }],
      "data",
      "Role",
      true,
    ),
  );
});

test("process diagrams preserve loops, direction and unmatched baselines", () => {
  const edge = {
    source: "A",
    target: "B",
    count: 2,
    example: "id",
    successor: "id2",
  };
  const reverse = { ...edge, source: "B", target: "A" };
  const self = { ...edge, target: "A" };
  const graph = flowGraph([edge, self, reverse]);
  assert.deepEqual(
    graph.nodes.map((n) => n.name),
    ["A", "B"],
  );
  assert.equal(new Set(graph.edges.map((e) => e.path)).size, 3);
  assert.throws(() => flowGraph([{ ...edge, count: 0 }]));
  const paired = compareRows(
    "edges",
    [edge, self],
    [reverse, { ...edge, count: 1 }],
  );
  assert.equal(paired[0]?.reference?.count, 1);
  assert.equal(paired[1]?.reference, undefined);
  assert.equal(paired[2]?.current, undefined);
  const plan = reportDashboard(
    { pipeline: "p", step: "s", run: "a".repeat(64), revision: "b".repeat(64) },
    "edges",
    [edge, self],
    "Transitions",
    (v) => v,
  );
  assert.equal(plan.widgets[0]?.kind, "graph");
  assert.ok(
    plan.sources[0]?.input.fields.includes("source=@table.edges.source"),
  );
  assert.equal(plan.measures[0]?.op, "sum");
  const scoped = reportDashboard(
    { pipeline: "p", step: "s", run: "a".repeat(64), revision: "b".repeat(64) },
    "edges",
    [edge],
    "Transitions",
    (v) => v,
    "d".repeat(32),
  );
  assert.ok(
    scoped.sources[0]?.input.fields.includes(
      "source=@table." + "d".repeat(32) + ".edges.source",
    ),
  );
  const metrics = reportDashboard(
    { pipeline: "p", step: "s", run: "c".repeat(64), revision: "d".repeat(64) },
    "resources",
    [{ resource: "R", utilization: 0.3 }],
    "Utilization",
    (v) => v,
  );
  assert.deepEqual(metrics.measures[0]?.nonAdditive, ["resource"]);
});

test("matching object roles preserve each participating type and qualifier", () => {
  const a = {
    activity: "Handoff",
    object_type: "Batch",
    qualifier: "sender",
    count: 2,
  };
  const b = { ...a, qualifier: "receiver" };
  const rows = compareRows("bindings", [a, b], [b, a]);
  assert.equal(rows[0]?.reference?.qualifier, "sender");
  assert.equal(rows[1]?.reference?.qualifier, "receiver");
  const plan = reportDashboard(
    { pipeline: "p", step: "s", run: "a".repeat(64), revision: "b".repeat(64) },
    "bindings",
    [{ activity: "Handoff", object_type: "Batch", count: 2 }],
    "Bindings",
    (v) => v,
  );
  assert.deepEqual(plan.widgets[0]?.rows, ["activity", "object_type"]);
});

test("causal studies keep exact run pins, null evidence and competing models separate", () => {
  const run = "a".repeat(64);
  const study = studyBoard("e1", run, (key) => "Study " + key);
  const input = required(study.sources[0]).input;
  assert.equal(input.kind, "causal");
  assert.equal(input.run, run);
  for (const override of [{ run: "bad" }, { ids: ["e1", "e2"] }]) {
    assert.throws(() =>
      parseDefinition({
        ...study,
        sources: [{ ...study.sources[0], input: { ...input, ...override } }],
      }),
    );
  }
  assert.equal(
    "run" in required(studyBoard("e1", "", (key) => key).sources[0]).input,
    false,
  );
  const records = ["base", "alternative"].map((graph, i) => ({
    run,
    graph,
    kind: "total",
    source: "x",
    target: "y",
    status: i ? "abstained" : "estimated",
    detail: "",
    method: "adjust",
    scale: "1",
    lag: "0",
    samples: "64",
    value: i ? null : "0",
    lower: null,
    upper: null,
    probability: null,
  }));
  const types = Object.fromEntries(
    study.fields.map((field) => [
      field.id,
      field.kind === "integer"
        ? "U64"
        : field.kind === "decimal"
          ? "Option<F64>"
          : "String",
    ]),
  );
  const snapshot = parseSnapshot(
    {
      snapshot: run,
      sources: {
        study: {
          snapshot: run,
          symbol: "CausalRun",
          revision: run,
          types,
          rows: records,
          ids: ["e1", "e1"],
        },
      },
    },
    study,
  );
  assert.deepEqual(
    studyRows(snapshot, [1]).map((item) => item.value),
    [null],
  );
  assert.deepEqual(
    studyRows(snapshot, [0, 1]).map((item) => item.value),
    ["0", null],
  );
});

test("decision evidence is pinned and cannot be relabeled as an observation", () => {
  const definition = reportDashboard(
    {
      pipeline: "analysis",
      step: "infer",
      run: "a".repeat(64),
      revision: "b".repeat(64),
    },
    "decision_metrics",
    [
      {
        node: "c".repeat(32),
        arm: "reference",
        depth: 0,
        mean: 12,
        forecast: 9,
        frequency: 0.66,
      },
    ],
    "Evaluation",
    (key) => key,
  );
  assert.equal(definition.group, "decision");
  assert.equal(definition.measures[0]?.role, "evaluated");
  assert.deepEqual(definition.measures[0]?.nonAdditive, ["node", "arm"]);
  assert.ok(!JSON.stringify(definition).includes("0.66"));
  for (const role of ["observed", "simulated", "causal"])
    assert.throws(() =>
      parseDefinition({
        ...definition,
        measures: definition.measures.map((item) => ({ ...item, role })),
      }),
    );
});

test("scenario dashboards pin the run and retain the simulation grain without persisting result values", () => {
  const definition = reportDashboard(
    {
      pipeline: "analysis",
      step: "infer",
      run: "a".repeat(64),
      revision: "b".repeat(64),
    },
    "scenario_trajectory",
    [
      {
        node: "c".repeat(32),
        depth: 0,
        metric: "stock",
        scenario: "stress",
        tick: 1,
        mean: 3,
        p05: 0,
        p95: 8,
      },
    ],
    "Simulation",
    (key) => key,
  );
  assert.equal(definition.group, "scenario");
  assert.ok(
    definition.sources[0]?.input.fields.includes(
      "mean=@table.scenario_trajectory.mean",
    ),
  );
  assert.deepEqual(
    definition.measures.find((m) => m.field === "mean")?.nonAdditive,
    ["scenario", "node", "metric", "tick"],
  );
  assert.equal(definition.measures[0]?.role, "simulated");
  for (const role of [
    "observed",
    "causal",
    "forecast",
    "lower",
    "upper",
    "discovery",
  ])
    assert.throws(() =>
      parseDefinition({
        ...definition,
        measures: definition.measures.map((measure) => ({ ...measure, role })),
      }),
    );
  for (const table of ["edges", "a".repeat(32) + ".scenario_trajectory"])
    assert.throws(() =>
      parseDefinition(
        JSON.stringify(definition).replaceAll(
          "@table.scenario_trajectory",
          "@table." + table,
        ),
      ),
    );
  const template = {
    ...definition,
    sources: definition.sources.map((source) => ({
      ...source,
      input: { kind: "pipeline", fields: source.input.fields },
    })),
  };
  assert.ok(parseDashboardTemplate(template));
  assert.equal(
    parseDashboardTemplate({
      ...template,
      measures: template.measures.map((item) => ({
        ...item,
        role: "forecast",
      })),
    }),
    undefined,
  );
  assert.ok(!JSON.stringify(definition).includes("stress"));
});
