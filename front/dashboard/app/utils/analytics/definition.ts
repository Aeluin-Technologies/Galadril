import type {
  Collection,
  Dashboard,
  DashboardPage,
  DashboardTemplate,
  Definition,
  Field,
  Hierarchy,
  Measure,
  Relation,
  SavedSelection,
  State,
  StoredSource,
  Widget,
} from "./contract.ts";
import {
  bool,
  byId,
  choice,
  decoded,
  ensure,
  integer,
  label,
  list,
  name,
  object,
  selector,
  unique,
} from "./validation.ts";

const names = (raw: unknown, max: number, min = 0) =>
  unique(list(raw, max, min).map(name));
const unit = (raw: unknown) =>
  raw === undefined ? {} : { unit: label(raw, 32) };
const group = (raw: unknown) => (raw === undefined ? {} : { group: name(raw) });
const identified = <T extends { id: string }>(items: T[]) => {
  unique(items.map((item) => item.id));
  return items;
};
const inputFields = (raw: unknown) => {
  const fields = list(raw, 32, 1).map(selector);
  unique(
    fields.map((value) => {
      const parts = value.split("=");
      ensure(
        parts.length <= 2 && /^@?[a-zA-Z0-9_.]+$/.test(parts.at(-1) ?? ""),
      );
      return name(parts[0]);
    }),
  );
  return fields;
};
const inputKind = (raw: unknown) =>
  choice(raw, ["pipeline", "instances", "events", "history", "causal"]);
/** Signed evidence retains its semantic role across aliases and aggregations. */
export const evidenceRole = (
  fields: readonly string[],
): "evaluated" | "simulated" | undefined => {
  if (fields.some((field) => field.includes("=@table.decision_")))
    return "evaluated";
  if (fields.some((field) => field.includes("=@table.scenario_")))
    return "simulated";
};
/** Both evidence grains must remain isolated from operational inference. */
export const simulationProjection = (fields: readonly string[]) =>
  evidenceRole(fields) !== undefined;
const projected = (kind: StoredSource["kind"], value: unknown) => {
  const fields = inputFields(value);
  if (fields.some((field) => field.includes("=@table."))) {
    ensure(kind === "pipeline");
    const tables = new Set<string>();
    for (const field of fields) {
      const key = field.split("=")[1];
      ensure(key);
      if (["@step", "@observed_ms", "@id"].includes(key)) continue;
      const table =
        /^@table\.((?:[a-f0-9]{32}\.)?[a-zA-Z_]\w{0,127})\.[a-zA-Z_]\w{0,127}$/.exec(
          key,
        )?.[1];
      ensure(table && !/^[a-f0-9]{32}\.(?:scenario|decision)_/.test(table));
      tables.add(table);
    }
    ensure(tables.size === 1);
  }
  return fields;
};
const stored = (value: unknown): StoredSource => {
  const x = object(value);
  const kind = inputKind(x.kind);
  const keys = ["kind", "fields", "symbol", "revision"];
  const common = {
    fields: projected(kind, x.fields),
    ...(x.symbol === undefined ? {} : { symbol: selector(x.symbol) }),
    ...(x.revision === undefined ? {} : { revision: selector(x.revision) }),
  };
  if (kind === "pipeline") {
    object(value, [...keys, "pipeline", "step", "run"]);
    return {
      ...common,
      kind,
      pipeline: selector(x.pipeline),
      step: selector(x.step),
      run: selector(x.run),
    };
  }
  keys.push("ids");
  const ids = unique(list(x.ids, 64, 1).map(selector));
  if (kind === "instances") {
    object(value, [...keys, "installation"]);
    const installation = object(x.installation, [
      "capability_id",
      "revision",
      "version",
      "workspace_id",
    ]);
    return {
      ...common,
      ids,
      kind,
      installation: {
        capability_id: selector(installation.capability_id),
        revision: selector(installation.revision),
        version: selector(installation.version),
        workspace_id: selector(installation.workspace_id),
      },
    };
  }
  if (kind === "causal") {
    object(value, [...keys, "run"]);
    if (x.run === undefined) return { ...common, ids, kind };
    const run = selector(x.run);
    ensure(ids.length === 1 && /^[a-f0-9]{64}$/.test(run));
    return { ...common, ids, kind, run };
  }
  object(value, [...keys, "start_ms", "end_ms"]);
  const start_ms = integer(
    x.start_ms,
    Number.MIN_SAFE_INTEGER,
    Number.MAX_SAFE_INTEGER,
  );
  return {
    ...common,
    kind,
    ids,
    start_ms,
    end_ms: integer(x.end_ms, start_ms + 1, Number.MAX_SAFE_INTEGER),
  };
};
const sources = <T>(raw: unknown, input: (value: unknown) => T) =>
  identified(
    list(raw, 8, 1).map((value) => {
      const x = object(value, ["id", "label", "grain", "input"]);
      return {
        id: name(x.id),
        grain: name(x.grain),
        label: label(x.label),
        input: input(x.input),
      };
    }),
  );
const parseField = (value: unknown): Field => {
  const x = object(value, [
    "id",
    "label",
    "source",
    "kind",
    "many",
    "semantic",
    "unit",
  ]);
  const kind = choice(x.kind, [
    "text",
    "boolean",
    "decimal",
    "integer",
    "timestamp",
    "relation",
  ]);
  ensure(x.many === undefined || !bool(x.many) || kind === "relation");
  return {
    id: name(x.id),
    source: name(x.source),
    label: label(x.label),
    kind,
    ...unit(x.unit),
    ...(x.many === undefined ? {} : { many: bool(x.many) }),
    ...(x.semantic === undefined ? {} : { semantic: name(x.semantic) }),
  };
};
const numeric = (field: Field) =>
  field.kind === "integer" || field.kind === "decimal";
/** Aggregate output unit follows the operation, never the display label. */
export const measureUnit = (op: Measure["op"], field: Field) =>
  op === "ratio"
    ? "1"
    : op === "count" || op === "distinct"
      ? "count"
      : field.unit;
const parseMeasure = (value: unknown, fields: Field[]): Measure => {
  const x = object(value, [
    "id",
    "source",
    "label",
    "field",
    "op",
    "denominator",
    "role",
    "unit",
    "nonAdditive",
  ]);
  const field = byId(fields, name(x.field));
  const op = choice(x.op, [
    "count",
    "distinct",
    "ratio",
    "mean",
    "sum",
    "min",
    "max",
    "median",
  ]);
  ensure(
    x.source === field.source &&
      (numeric(field) || op === "count" || op === "distinct"),
  );
  ensure(x.unit === undefined || x.unit === measureUnit(op, field));
  if (x.role === "lower" || x.role === "upper")
    ensure(op !== "count" && op !== "distinct");
  if (op === "ratio") {
    const denominator = byId(fields, name(x.denominator));
    ensure(
      numeric(denominator) &&
        denominator.source === field.source &&
        denominator.unit === field.unit,
    );
  } else ensure(x.denominator === undefined);
  const nonAdditive =
    x.nonAdditive === undefined ? undefined : names(x.nonAdditive, 96);
  nonAdditive?.forEach((id) => byId(fields, id));
  return {
    id: name(x.id),
    label: label(x.label),
    source: field.source,
    field: field.id,
    op,
    ...unit(x.unit),
    ...(x.denominator === undefined
      ? {}
      : { denominator: name(x.denominator) }),
    ...(nonAdditive ? { nonAdditive } : {}),
    ...(x.role === undefined
      ? {}
      : {
          role: choice(x.role, [
            "observed",
            "forecast",
            "lower",
            "upper",
            "discovery",
            "causal",
            "simulated",
            "evaluated",
          ]),
        }),
  };
};
const parseWidget = (
  value: unknown,
  fields: Field[],
  metrics: Measure[],
): Widget => {
  const x = object(value, [
    "id",
    "title",
    "kind",
    "rows",
    "columns",
    "measures",
    "width",
    "mode",
    "group",
  ]);
  const kind = choice(x.kind, [
    "pivot",
    "chart",
    "map",
    "graph",
    "table",
    "slicer",
    "metric",
  ]);
  const rows = names(x.rows, 8),
    columns = names(x.columns, 8),
    measures = names(x.measures, 32);
  unique([...rows, ...columns]).forEach((id) => byId(fields, id));
  measures.forEach((id) => byId(metrics, id));
  ensure(measures.length || ["slicer", "table", "graph", "map"].includes(kind));
  if (kind === "metric") ensure(rows.length + columns.length === 0);
  if (kind === "slicer") ensure(rows.length === 1);
  if (kind === "chart") ensure(rows.length >= 1);
  if (kind === "graph" || kind === "map") ensure(rows.length >= 2);
  return {
    id: name(x.id),
    title: label(x.title),
    kind,
    rows,
    columns,
    measures,
    ...group(x.group),
    ...(x.width === undefined ? {} : { width: integer(x.width, 1, 12) }),
    ...(x.mode === undefined
      ? {}
      : {
          mode: choice(x.mode, ["filter", "scope", "highlight", "independent"]),
        }),
  };
};
const relation = (value: unknown, fields: Field[]): Relation => {
  const x = object(value, ["id", "from", "to", "cardinality"]);
  const from = byId(fields, name(x.from)),
    to = byId(fields, name(x.to));
  const cardinality = choice(x.cardinality, [
    "oneToOne",
    "manyToOne",
    "manyToMany",
  ]);
  ensure(
    from.source !== to.source &&
      from.unit === to.unit &&
      (from.kind === to.kind ||
        [from, to].every((f) => ["text", "relation"].includes(f.kind))),
  );
  ensure(cardinality === "manyToMany" || (!to.many && !from.many));
  return { id: name(x.id), from: from.id, to: to.id, cardinality };
};
const hierarchy = (value: unknown, fields: Field[]): Hierarchy => {
  const x = object(value, ["id", "label", "levels"]);
  const levels = names(x.levels, 8, 2);
  ensure(new Set(levels.map((id) => byId(fields, id).source)).size === 1);
  return { id: name(x.id), label: label(x.label), levels };
};
const indices = (raw: unknown) =>
  unique(list(raw, 4096).map((value) => integer(value, 0, 4095)));
const selections = (raw: unknown, fields: Field[]): SavedSelection[] =>
  list(raw, 32).map((value) => {
    const x = object(value, ["field", "source", "indices", "mode", "origin"]);
    const field = byId(fields, name(x.field));
    ensure(field.source === x.source);
    return {
      field: field.id,
      source: field.source,
      indices: indices(x.indices),
      mode: choice(x.mode, ["filter", "scope", "highlight", "compare"]),
      origin: name(x.origin),
    };
  });
const parseState = (value: unknown, definition: DashboardTemplate): State => {
  const x = object(value, ["pins", "selections", "collections"]);
  const pins = object(
    x.pins,
    definition.sources.map((s) => s.id),
  );
  const collections = identified(
    list(x.collections, 16).map((value): Collection => {
      const item = object(value, [
        "id",
        "label",
        "source",
        "indices",
        "dynamic",
      ]);
      return {
        id: name(item.id),
        label: label(item.label),
        source: byId(definition.sources, name(item.source)).id,
        indices: indices(item.indices),
        ...(item.dynamic === undefined
          ? {}
          : { dynamic: selections(item.dynamic, definition.fields) }),
      };
    }),
  );
  return {
    pins: Object.fromEntries(
      definition.sources.map((s): [string, string] => {
        const pin = selector(pins[s.id]);
        ensure(/^[a-f0-9]{64}$/.test(pin));
        return [s.id, pin];
      }),
    ),
    selections: selections(x.selections, definition.fields),
    collections,
  };
};
const keys = [
  "version",
  "title",
  "group",
  "sources",
  "fields",
  "measures",
  "hierarchies",
  "relations",
  "widgets",
];
const base = (
  x: Record<string, unknown>,
  sources: DashboardTemplate["sources"],
): Omit<DashboardTemplate, "sources"> => {
  ensure(x.version === 1);
  const fields = identified(list(x.fields, 96, 1).map(parseField));
  for (const field of fields) byId(sources, field.source);
  for (const source of sources) {
    const ids = source.input.fields.map((key) => key.split("=")[0]);
    const declared = fields.filter((f) => f.source === source.id);
    ensure(
      declared.length === ids.length &&
        declared.every((f) => ids.includes(f.id)),
    );
    unique(declared.flatMap((f) => (f.semantic ? [f.semantic] : [])));
  }
  const measures = identified(
    list(x.measures, 32, 1).map((value) => parseMeasure(value, fields)),
  );
  for (const measure of measures) {
    const source = byId(sources, measure.source);
    const role = evidenceRole(source.input.fields);
    if (measure.role)
      ensure(
        role
          ? measure.role === role
          : !["simulated", "evaluated"].includes(measure.role),
      );
  }
  const widgets = identified(
    list(x.widgets, 24, 1).map((value) => parseWidget(value, fields, measures)),
  );
  return {
    version: 1,
    title: label(x.title),
    ...group(x.group),
    fields,
    measures,
    widgets,
    ...(x.relations === undefined
      ? {}
      : {
          relations: identified(
            list(x.relations, 12).map((value) => relation(value, fields)),
          ),
        }),
    ...(x.hierarchies === undefined
      ? {}
      : {
          hierarchies: identified(
            list(x.hierarchies, 12).map((value) => hierarchy(value, fields)),
          ),
        }),
  };
};
/** Validate the full analysis and all references before query execution. */
export const parseDefinition = (raw: unknown): Definition => {
  const x = object(decoded(raw), [...keys, "state"]);
  const bindings = sources(x.sources, stored);
  const result = { sources: bindings, ...base(x, bindings) };
  return x.state === undefined
    ? result
    : { ...result, state: parseState(x.state, result) };
};
/** Parse a declarative extension with no state or persistent access coordinates. */
export const parseDashboardTemplate = (
  raw: unknown,
): DashboardTemplate | undefined => {
  try {
    const x = object(raw, keys);
    const bindings = sources(x.sources, (value) => {
      const input = object(value, ["kind", "fields"]);
      const kind = inputKind(input.kind);
      return { kind, fields: projected(kind, input.fields) };
    });
    return { sources: bindings, ...base(x, bindings) };
  } catch {
    return undefined;
  }
};
const metadata = (x: Record<string, unknown>) => ({
  id: selector(x.id),
  revision: selector(x.revision),
  shared: bool(x.shared),
  owned: bool(x.owned),
});
const summaryKeys = ["id", "revision", "shared", "owned"];
/** Parse an authorized immutable revision. */
export const parseDashboard = (value: unknown): Dashboard => {
  const x = object(decoded(value), [
    ...summaryKeys,
    "previous",
    "definition",
    "stale",
  ]);
  const definition = parseDefinition(x.definition);
  if (x.stale !== undefined) ensure(x.stale === true && !definition.state);
  const revision = {
    ...metadata(x),
    previous: x.previous === null ? null : selector(x.previous),
    definition,
  };
  return x.stale === true ? { ...revision, stale: true } : revision;
};
/** Decode a bounded revision index page. */
export const parseDashboards = (value: unknown): DashboardPage => {
  const x = object(decoded(value), ["items", "after"]);
  return {
    after: x.after === null ? null : selector(x.after),
    items: list(x.items, 256).map((item) => {
      const entry = object(item, [...summaryKeys, "title"]);
      return { ...metadata(entry), title: label(entry.title) };
    }),
  };
};
