import type {
  AnalyticsFilter,
  AnalyticsRow,
  Collection,
  Definition,
  Field,
  SavedSelection,
  Scalar,
  Snapshot,
  State,
} from "./contract.ts";
import { decimal, order } from "./decimal.ts";
import { members, projection, scalar } from "./snapshot.ts";
import { byId, ensure, name, unique } from "./validation.ts";

/** Match fields only under an explicit, typed correspondence. */
export const corresponding = (
  fields: readonly Field[],
  field: Field,
  source: string,
) => {
  if (field.source === source) return field;
  return field.semantic
    ? fields.find(
        (f) =>
          f.source === source &&
          f.semantic === field.semantic &&
          f.kind === field.kind &&
          f.unit === field.unit &&
          !!f.many === !!field.many,
      )
    : undefined;
};
const compile = (field: Field, filter: AnalyticsFilter) => {
  const { indices, values, min, max } = filter;
  ensure(indices || values || min !== undefined || max !== undefined);
  ensure((indices?.length ?? 0) <= 4096 && (values?.length ?? 0) <= 4096);
  const ordinals = indices ? new Set(indices) : undefined;
  const allowed = values
    ? new Set(values.map((value) => scalar(value, field)))
    : undefined;
  const numeric = min !== undefined || max !== undefined;
  ensure(!numeric || ["integer", "decimal", "timestamp"].includes(field.kind));
  const lower =
    min === undefined ? undefined : decimal(String(scalar(min, field)));
  const upper =
    max === undefined ? undefined : decimal(String(scalar(max, field)));
  ensure(!lower || !upper || order(lower, upper) <= 0);
  return (row: AnalyticsRow) => {
    if (ordinals && !ordinals.has(row.index)) return false;
    return members(row.values[field.id] ?? null).some((value) => {
      if (allowed && !allowed.has(value)) return false;
      if (!numeric) return true;
      if (typeof value !== "string") return false;
      const n = decimal(value);
      return (
        (!lower || order(n, lower) >= 0) && (!upper || order(n, upper) <= 0)
      );
    });
  };
};
const local = (
  fields: readonly Field[],
  source: string,
  filters: readonly AnalyticsFilter[],
) =>
  filters.flatMap((filter) => {
    const original = byId(fields, filter.field);
    if (filter.indices && original.source !== source) return [];
    const field = corresponding(fields, original, source);
    return field ? [compile(field, filter)] : [];
  });
/** Test row-local predicates. Use matchingRows for relational predicates. */
export const matches = (
  row: AnalyticsRow,
  fields: readonly Field[],
  filters: readonly AnalyticsFilter[],
) => local(fields, row.source, filters).every((predicate) => predicate(row));

type RowSet = Map<string, readonly AnalyticsRow[]>;
const getRows = (rows: RowSet, id: string) => {
  const result = rows.get(id);
  ensure(result);
  return result;
};
const semiJoin = (
  input: readonly AnalyticsRow[],
  from: Field,
  target: readonly AnalyticsRow[],
  to: Field,
) => {
  const keys = new Set<Scalar>();
  for (const row of input)
    for (const value of members(row.values[from.id] ?? null))
      if (value !== null) keys.add(value);
  return target.filter((row) =>
    members(row.values[to.id] ?? null).some((value) => keys.has(value)),
  );
};
/** Propagate only constrained scopes. A semi-join can remove rows, never duplicate them. */
export const select = (
  snapshot: Snapshot,
  definition: Definition,
  filters: readonly AnalyticsFilter[],
): RowSet => {
  ensure(filters.length <= 32);
  const rows: RowSet = new Map();
  const active = new Set<string>();
  for (const source of definition.sources) {
    const predicates = local(definition.fields, source.id, filters);
    const input = projection(snapshot, source.id).rows;
    if (predicates.length) active.add(source.id);
    rows.set(
      source.id,
      predicates.length
        ? input.filter((row) => predicates.every((test) => test(row)))
        : input,
    );
  }
  const edges = (definition.relations ?? []).flatMap((relation) => {
    const from = byId(definition.fields, relation.from),
      to = byId(definition.fields, relation.to);
    return [
      { from, to },
      { from: to, to: from },
    ];
  });
  if (!active.size || !edges.length) return rows;
  let work = 0;
  // Root each projection separately. A constraint must never travel back
  // through its own edge and remove source observations with no foreign key.
  const projected = (
    id: string,
    parent: string | undefined,
    seen: Set<string>,
  ): readonly AnalyticsRow[] | undefined => {
    ensure(!seen.has(id));
    seen.add(id);
    let result = getRows(rows, id);
    let constrained = active.has(id);
    for (const { from, to } of edges) {
      if (to.source !== id || from.source === parent) continue;
      const upstream = projected(from.source, id, seen);
      if (!upstream) continue;
      work += upstream.length + result.length;
      ensure(work <= 262144);
      result = semiJoin(upstream, from, result, to);
      constrained = true;
    }
    return constrained ? result : undefined;
  };
  return new Map(
    Array.from(rows, ([id, local]): [string, readonly AnalyticsRow[]] => [
      id,
      projected(id, undefined, new Set()) ?? local,
    ]),
  );
};
/** Materialize original observations for drill-through and explicit inference requests. */
export const matchingRows = (
  snapshot: Snapshot,
  definition: Definition,
  source: string,
  filters: readonly AnalyticsFilter[],
) => getRows(select(snapshot, definition, filters), source);
/** Pin conjunction membership without persisting selected field values. */
export const materialize = (
  snapshot: Snapshot,
  definition: Definition,
  filters: readonly AnalyticsFilter[],
): Record<string, number[]> =>
  Object.fromEntries(
    Array.from(
      select(snapshot, definition, filters),
      ([id, rows]): [string, number[]] => [id, rows.map((row) => row.index)],
    ),
  );
const indexed = (
  snapshot: Snapshot,
  source: string,
  indices: readonly number[],
) => {
  const input = projection(snapshot, source);
  ensure(indices.length <= 4096);
  return unique([...indices]).map((index) => {
    const row = input.rows[index];
    ensure(row && row.index === index);
    return row;
  });
};
/** Static membership never expands to other rows with matching labels. */
export const collectionFilter = (
  snapshot: Snapshot,
  definition: Definition,
  collection: Collection,
): AnalyticsFilter => {
  const field = definition.fields.find((f) => f.source === collection.source);
  ensure(field);
  indexed(snapshot, collection.source, collection.indices);
  return {
    field: field.id,
    indices: collection.indices,
    mode: "filter",
    origin: "static",
  };
};
const saved = (
  snapshot: Snapshot,
  definition: Definition,
  filter: AnalyticsFilter,
): SavedSelection => {
  const field = byId(definition.fields, filter.field);
  const selected = projection(snapshot, field.source).rows.filter(
    compile(field, filter),
  );
  if (filter.indices) indexed(snapshot, field.source, filter.indices);
  return {
    field: field.id,
    source: field.source,
    indices: selected.map((row) => row.index),
    mode: filter.mode ?? "filter",
    origin:
      filter.indices || field.many
        ? "static"
        : name(filter.origin ?? "context"),
  };
};
/** Persist authorized row references only. A multi-valued set cannot be uniquely reconstructed from ordinals. */
export const saveState = (
  snapshot: Snapshot,
  definition: Definition,
  filters: readonly AnalyticsFilter[],
  collections: readonly Collection[],
): State => {
  ensure(filters.length <= 32 && collections.length <= 16);
  for (const collection of collections) {
    indexed(snapshot, collection.source, collection.indices);
    for (const predicate of collection.dynamic ?? []) {
      ensure(predicate.origin !== "static");
      indexed(snapshot, predicate.source, predicate.indices);
    }
  }
  return {
    pins: Object.fromEntries(
      definition.sources.map((s): [string, string] => [
        s.id,
        projection(snapshot, s.id).snapshot,
      ]),
    ),
    selections: filters.map((filter) => saved(snapshot, definition, filter)),
    collections: [...collections],
  };
};
/** Reject stale or incomplete pins before dereferencing any saved ordinal. */
export const restoreState = (
  snapshot: Snapshot,
  state?: State,
): AnalyticsFilter[] => {
  if (!state) return [];
  ensure(
    Object.entries(snapshot.sources).every(
      ([key, p]) => state.pins[key] === p.snapshot,
    ) &&
      Object.keys(snapshot.sources).length === Object.keys(state.pins).length,
  );
  return state.selections.map(({ field, origin, mode, source, indices }) => {
    const rows = indexed(snapshot, source, indices);
    ensure(Object.hasOwn(projection(snapshot, source).types, field));
    if (origin === "static") return { field, origin, mode, indices };
    const values = [
      ...new Set(rows.flatMap((row) => members(row.values[field] ?? null))),
    ];
    return { field, origin, mode, values };
  });
};
