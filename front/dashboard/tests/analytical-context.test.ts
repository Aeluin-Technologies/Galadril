import { AnalyticsEngine } from "../app/utils/analytics/index.ts";
import { instantiate } from "../app/utils/boards/authoring.ts";
import {
  changeSelection,
  evaluateViews,
  forWidget,
  linkedFilters,
  refineAxes,
  relatedSources,
} from "../app/utils/boards/context.ts";
import type {
  Definition,
  Snapshot,
  AnalyticsFilter,
} from "../app/utils/analytics/contract.ts";

import { pinnedInputs } from "../app/utils/boards/scope.ts";
import { test } from "node:test";
import assert from "node:assert/strict";
import { LiveReads } from "../app/utils/boards/reads.ts";

test("identical live reads coalesce and nothing is reused after authority reset", async () => {
  const reads = new LiveReads();
  const delayed = Promise.withResolvers<string>();
  const signals: AbortSignal[] = [];
  const fetch = (signal: AbortSignal) => {
    signals.push(signal);
    return delayed.promise;
  };
  const first = reads.read("same", fetch);
  const same = reads.read("same", fetch);
  assert.equal(signals.length, 1);
  reads.cancel();
  assert.equal(signals[0]?.aborted, true);
  const next = reads.read("same", async () => "fresh");
  delayed.resolve("old");
  await assert.rejects(first);
  await assert.rejects(same);
  assert.equal(await next, "fresh");
  assert.equal(await reads.read("same", async () => "rechecked"), "rechecked");
});

test("bound active requests and reject a late response even if transport ignores abort", async () => {
  const reads = new LiveReads();
  const request = Promise.withResolvers<string>();
  const pending = Array.from({ length: 8 }, (_, index) =>
    reads.read(String(index), () => request.promise),
  );
  await assert.rejects(reads.read("overflow", async () => "unreachable"));
  reads.cancel();
  request.resolve("late");
  await Promise.all(pending.map((value) => assert.rejects(value)));
});

const definition: Definition = {
  version: 1,
  title: "Areas",
  group: "geo",
  sources: [
    {
      id: "s",
      grain: "site",
      label: "Sites",
      input: { kind: "causal", ids: ["x"], fields: ["area", "site"] },
    },
  ],
  fields: [
    { id: "area", source: "s", label: "Area", kind: "text", semantic: "area" },
    { id: "site", source: "s", label: "Site", kind: "text", semantic: "site" },
  ],
  hierarchies: [{ id: "geo", label: "Geography", levels: ["area", "site"] }],
  measures: [
    { id: "n", source: "s", op: "count", field: "site", label: "Count" },
  ],
  widgets: [
    {
      id: "chart",
      kind: "chart",
      title: "Chart",
      rows: ["area"],
      columns: [],
      measures: ["n"],
    },
  ],
};
const target: Snapshot = {
  snapshot: "s",
  sources: {
    s: {
      snapshot: "v",
      symbol: "site",
      revision: "r",
      types: { area: "String" },
      ids: ["x"],
      rows: [
        { source: "s", id: "x", index: 0, values: { area: "west", site: "A" } },
      ],
    },
  },
};
test("linked selections respect independent widgets, explicit groups and live visible domains", () => {
  const marks: AnalyticsFilter[] = [
    {
      origin: "chart",
      field: "area",
      values: ["west", "secret"],
      mode: "highlight",
    },
  ];
  const widget = definition.widgets[0];
  assert.ok(widget);
  assert.deepEqual(
    forWidget(definition, { ...widget, mode: "independent" }, marks),
    [],
  );
  assert.deepEqual(
    forWidget(definition, { ...widget, id: "t", group: "other" }, marks),
    [],
  );
  assert.deepEqual(
    linkedFilters(definition, { ...definition, group: "other" }, target, marks),
    [],
  );
  assert.deepEqual(linkedFilters(definition, definition, target, marks), [
    { origin: "context", field: "area", mode: "highlight", values: ["west"] },
  ]);
  assert.deepEqual(
    linkedFilters(definition, definition, target, [
      { field: "area", indices: [0] },
    ]),
    [],
  );
  assert.deepEqual(
    linkedFilters(definition, definition, target, [
      { field: "area", values: ["secret"] },
    ])[0]?.values,
    [],
  );
  assert.deepEqual(refineAxes(definition, widget, "area", 1)?.rows, ["site"]);
  assert.deepEqual(
    refineAxes(definition, { ...widget, rows: ["site"] }, "site", -1)?.rows,
    ["area"],
  );
  assert.equal(refineAxes(definition, widget, "site", -1), undefined);
});
test("one interaction replaces its prior predicates atomically and toggles identical marks off", () => {
  const marks = changeSelection(
    [],
    [
      { field: "area", values: ["A"] },
      { field: "site", values: ["B"] },
    ],
    "chart",
    "filter",
  );
  assert.deepEqual(
    changeSelection(
      marks,
      [
        { field: "area", values: ["A"] },
        { field: "site", values: ["B"] },
      ],
      "chart",
      "filter",
    ),
    [],
  );
  const updated = changeSelection(
    marks,
    [{ field: "area", values: ["Z"] }],
    "chart",
    "filter",
  );
  assert.equal(updated.length, 1);
  assert.deepEqual(updated[0]?.values, ["Z"]);
});

test("inference can submit only the authorized pinned analytical slice", () => {
  const input = {
    kind: "events" as const,
    fields: ["area", "site"],
    start_ms: 0,
    end_ms: 10,
    ids: ["x"],
  };
  const view = {
    ...definition,
    sources: [{ id: "s", grain: "site", label: "Sites", input }],
  };
  const selection = [{ source: "s", indices: [0] }];
  const expected = {
    kind: "analytical",
    input,
    snapshot: "v",
    fields: input.fields,
    indices: [0],
  };
  const pin = (item: unknown) =>
    pinnedInputs(view, target, selection, { inputs: [item] });
  assert.deepEqual(pin(expected), [expected]);
  for (const invalid of [
    { kind: "events" },
    { indices: [1] },
    { snapshot: "prior" },
    { fields: ["unknown"] },
    { input: { ...input, ids: ["other"] } },
  ])
    assert.throws(() => pin({ ...expected, ...invalid }));
});
test("linked brushing forwards only in-range values visible to both views", () => {
  const view: Definition = {
    ...definition,
    fields: [
      {
        id: "v",
        source: "s",
        label: "V",
        kind: "decimal",
        semantic: "reading",
        unit: "m",
      },
    ],
  };
  const snap = (values: string[]): Snapshot => ({
    snapshot: "s",
    sources: {
      s: {
        snapshot: "v",
        symbol: "site",
        revision: "r",
        types: { v: "F64" },
        ids: values,
        rows: values.map((v, index) => ({
          id: v,
          source: "s",
          index,
          values: { v },
        })),
      },
    },
  });
  const filters: AnalyticsFilter[] = [
    { field: "v", min: "1", max: "4", mode: "highlight" },
  ];
  assert.deepEqual(
    linkedFilters(
      view,
      view,
      snap(["0", "1", "2"]),
      filters,
      snap(["0", "1", "3"]),
    )[0]?.values,
    ["1"],
  );
});

test("drill across traverses declared relations without offering disconnected sources", () => {
  const view: Definition = {
    ...definition,
    sources: [
      ...definition.sources,
      ...["b", "c", "d"].map((id) => ({
        id,
        label: id,
        grain: "asset",
        input: { kind: "causal" as const, fields: [id], ids: ["x"] },
      })),
    ],
    fields: [
      ...definition.fields,
      ...["b", "c", "d"].map((id) => ({
        id,
        source: id,
        label: id,
        kind: "text" as const,
      })),
    ],
    relations: [
      { id: "join", from: "site", to: "b", cardinality: "manyToOne" },
      { id: "next", from: "b", to: "c", cardinality: "oneToOne" },
    ],
  };
  assert.deepEqual(
    relatedSources(view, "s").map((item) => item.id),
    ["s", "b", "c"],
  );
  assert.deepEqual(
    relatedSources(view, "d").map((item) => item.id),
    ["d"],
  );
});

test("template edits remain local and ignore storage coordinates", () => {
  const first = instantiate(definition);
  const second = instantiate(definition);
  first.fields.splice(0, 1);
  first.widgets.splice(0, 1);
  first.sources[0]?.input.fields.splice(0, 1);
  assert.equal(definition.fields.length, 2);
  assert.equal(second.fields.length, 2);
  assert.equal(second.widgets.length, 1);
  assert.deepEqual(second.sources[0]?.input, {
    kind: "causal",
    fields: ["area", "site"],
    ids: [],
  });
});

test("an obsolete widget batch publishes no stale results", async () => {
  const engine = new AnalyticsEngine();
  const cancelled = new AbortController();
  cancelled.abort();
  assert.equal(
    await evaluateViews(engine, definition, target, [], cancelled.signal),
    undefined,
  );
  const current = new AbortController();
  const complete = await evaluateViews(
    engine,
    definition,
    target,
    [],
    current.signal,
  );
  assert.equal(complete?.[0]?.result?.cells[0]?.value, "1");
});

test("linked gestures must still exist in the source and match the referenced entity type", () => {
  const filters: AnalyticsFilter[] = [{ field: "area", values: ["west"] }];
  const changed: Snapshot = {
    snapshot: "new",
    sources: {
      s: {
        snapshot: "v2",
        symbol: "site",
        revision: "r",
        types: { area: "String" },
        ids: [],
        rows: [],
      },
    },
  };
  assert.deepEqual(
    linkedFilters(definition, definition, target, filters, changed)[0]?.values,
    [],
  );
  const typed: Definition = {
    ...definition,
    fields: [
      {
        id: "area",
        source: "s",
        label: "Area",
        kind: "relation",
        semantic: "area",
      },
    ],
  };
  const original = target.sources.s;
  assert.ok(original);
  const ref = (type: string): Snapshot => ({
    ...target,
    sources: { s: { ...original, types: { area: "Ref<" + type + ">" } } },
  });
  assert.deepEqual(
    linkedFilters(typed, typed, ref("a::Site"), filters, ref("b::Site")),
    [],
  );
  assert.deepEqual(
    linkedFilters(typed, typed, ref("a::Site"), filters, ref("a::Site"))[0]
      ?.values,
    ["west"],
  );
});
