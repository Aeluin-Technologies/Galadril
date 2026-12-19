import type {
  AnalyticsRow,
  CellValue,
  Definition,
  Field,
  Projection,
  Scalar,
  Snapshot,
} from "./contract.ts";
import { decimal, display } from "./decimal.ts";
import { byId, decoded, ensure, list, object, selector } from "./validation.ts";

/** One canonical representation per typed value, including exact UTC milliseconds. */
export const scalar = (value: unknown, field: Field): Scalar => {
  if (value === null) return null;
  if (field.kind === "boolean") {
    ensure(typeof value === "boolean");
    return value;
  }
  ensure(typeof value === "string" && value.length <= 8192);
  if (field.kind === "decimal") return display(decimal(value));
  if (field.kind === "integer" || field.kind === "timestamp") {
    ensure(value.length <= 128 && /^-?(0|[1-9]\d*)$/.test(value));
    return BigInt(value).toString();
  }
  return value;
};
const cell = (value: unknown, field: Field): CellValue => {
  if (field.kind === "decimal" && typeof value === "string")
    ensure(value.length <= 128);
  if (value === null || !field.many) return scalar(value, field);
  return Object.freeze([...new Set(list(value, 64).map(selector))]);
};

/** Empty relation sets belong to the unassigned bucket. */
export const members = (value: CellValue): readonly Scalar[] => {
  if (value === null || typeof value !== "object") return [value];
  return value.length ? value : [null];
};

const acceptedType = (field: Field, raw: unknown) => {
  const wire = selector(raw);
  const kind =
    wire.startsWith("Option<") && wire.endsWith(">") ? wire.slice(7, -1) : wire;
  const integer = /^[IU](8|16|32|64|128)$/.test(kind);
  switch (field.kind) {
    case "timestamp":
    case "integer":
      ensure(integer);
      break;
    case "decimal":
      ensure(integer || kind === "F32" || kind === "F64");
      break;
    case "boolean":
      ensure(kind === "Bool");
      break;
    case "text":
      ensure(
        kind === "String" ||
          kind === "Char" ||
          (!kind.includes("<") && kind.includes("::")),
      );
      break;
    case "relation":
      ensure(
        field.many
          ? /^List<Ref<[^<>]+>>$/.test(kind)
          : /^Ref<[^<>]+>$/.test(kind),
      );
      break;
  }
  return wire;
};
const bindings = new WeakMap<Projection, string>();
const parseProjection = (
  value: unknown,
  source: string,
  fields: Field[],
): Projection => {
  const x = object(value, [
    "snapshot",
    "rows",
    "ids",
    "symbol",
    "revision",
    "generation",
    "types",
  ]);
  const ids = list(x.ids, 512).map(selector);
  const keys = fields.map((f) => f.id);
  const types = object(x.types, keys);
  const admittedTypes = Object.fromEntries(
    fields.map((field): [string, string] => [
      field.id,
      acceptedType(field, types[field.id]),
    ]),
  );
  const occurrence = new Map<string, number>();
  const rows = list(x.rows, ids.length, ids.length).map(
    (value, index): AnalyticsRow => {
      const row = object(value, keys);
      const raw = ids[index];
      ensure(raw !== undefined);
      const count = occurrence.get(raw) ?? 0;
      occurrence.set(raw, count + 1);
      const values = Object.fromEntries(
        fields.map((f): [string, CellValue] => [f.id, cell(row[f.id], f)]),
      );
      return Object.freeze({
        id: JSON.stringify([source, raw, count]),
        index,
        source,
        values: Object.freeze(values),
      });
    },
  );
  return Object.freeze({
    snapshot: selector(x.snapshot),
    symbol: selector(x.symbol),
    revision: selector(x.revision),
    ...(x.generation === undefined
      ? {}
      : { generation: selector(x.generation) }),
    ids: Object.freeze(ids),
    rows: Object.freeze(rows),
    types: Object.freeze(admittedTypes),
  });
};
/** Read an admitted projection and reject missing sources. */
export const projection = (snapshot: Snapshot, source: string) => {
  const value = snapshot.sources[source];
  ensure(Object.hasOwn(snapshot.sources, source) && value);
  return value;
};
const checkKeys = (snapshot: Snapshot, field: Field) => {
  const seen = new Set<Scalar>();
  for (const row of projection(snapshot, field.source).rows) {
    const value = row.values[field.id];
    if (value === null) continue;
    ensure(
      value !== undefined && typeof value !== "object" && !seen.has(value),
    );
    seen.add(value);
  }
};
/** Validate both explicit joins and semantic correspondence after merging a delta. */
const checkReferences = (snapshot: Snapshot, definition: Definition) => {
  const targets = new Map<string, string>();
  const axes = new Map<string, string>();
  for (const field of definition.fields) {
    if (field.kind !== "relation") continue;
    const type = projection(snapshot, field.source).types[field.id];
    const target = type?.match(/Ref<([^<>]+)>/)?.[1];
    ensure(target);
    targets.set(field.id, target);
    if (!field.semantic) continue;
    const previous = axes.get(field.semantic);
    ensure(!previous || previous === target);
    axes.set(field.semantic, target);
  }
  for (const relation of definition.relations ?? []) {
    const from = targets.get(relation.from),
      to = targets.get(relation.to);
    ensure(!from || !to || from === to);
    if (relation.cardinality !== "manyToMany")
      checkKeys(snapshot, byId(definition.fields, relation.to));
    if (relation.cardinality === "oneToOne")
      checkKeys(snapshot, byId(definition.fields, relation.from));
  }
};
/** Accept omissions only against the exact previous projection binding in this session. */
export const parseSnapshot = (
  raw: unknown,
  definition: Definition,
  previous?: Snapshot,
): Snapshot => {
  const x = object(decoded(raw), ["snapshot", "sources"]);
  const data = object(
    x.sources,
    definition.sources.map((s) => s.id),
  );
  const sources: Record<string, Projection> = Object.fromEntries(
    definition.sources.map((source): [string, Projection] => {
      const fields = definition.fields.filter((f) => f.source === source.id);
      const signature = JSON.stringify([source, fields]);
      if (!Object.hasOwn(data, source.id)) {
        ensure(previous);
        const prior = projection(previous, source.id);
        ensure(bindings.get(prior) === signature);
        return [source.id, prior];
      }
      const current = parseProjection(data[source.id], source.id, fields);
      bindings.set(current, signature);
      return [source.id, current];
    }),
  );
  const snapshot = Object.freeze({
    snapshot: selector(x.snapshot),
    sources: Object.freeze(sources),
  });
  checkReferences(snapshot, definition);
  return snapshot;
};
