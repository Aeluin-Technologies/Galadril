import type {
  AnalyticsRow,
  CellValue,
  Definition,
  Field,
  PivotAxis,
  PivotLevel,
  Scalar,
  Snapshot,
} from "./contract.ts";
import { decimal, order } from "./decimal.ts";
import { corresponding } from "./selection.ts";
import { members, projection } from "./snapshot.ts";
import { byId, ensure } from "./validation.ts";

interface Step {
  from: Field;
  to: Field;
}
const path = (definition: Definition, source: string, destination: string) => {
  const edges: Step[] = [];
  for (const relation of definition.relations ?? []) {
    if (relation.cardinality === "manyToMany") continue;
    const from = byId(definition.fields, relation.from),
      to = byId(definition.fields, relation.to);
    edges.push({ from, to });
    if (relation.cardinality === "oneToOne") edges.push({ from: to, to: from });
  }
  const paths: Step[][] = [];
  const walk = (id: string, seen: Set<string>, steps: Step[]) => {
    if (id === destination) {
      ensure(!paths.length);
      paths.push(steps);
      return;
    }
    for (const step of edges)
      if (id === step.from.source && !seen.has(step.to.source))
        walk(step.to.source, new Set([...seen, step.to.source]), [
          ...steps,
          step,
        ]);
  };
  walk(source, new Set([source]), []);
  const result = paths[0];
  ensure(result);
  return result;
};
const lookup = (snapshot: Snapshot, { from, to }: Step) => {
  const index = new Map<Scalar, AnalyticsRow>();
  for (const row of projection(snapshot, to.source).rows) {
    const value = row.values[to.id];
    if (value === null) continue;
    ensure(
      value !== undefined && typeof value !== "object" && !index.has(value),
    );
    index.set(value, row);
  }
  return (row: AnalyticsRow) => {
    const value = row.values[from.id];
    if (value === null) return undefined;
    ensure(value !== undefined && typeof value !== "object");
    return index.get(value);
  };
};
/** Resolve only unambiguous functional paths. Many-to-many links are filter-only. */
export const accessor = (
  snapshot: Snapshot,
  definition: Definition,
  source: string,
  field: Field,
) => {
  const local = corresponding(definition.fields, field, source);
  if (local) return (row: AnalyticsRow) => row.values[local.id] ?? null;
  const steps = path(definition, source, field.source).map((step) =>
    lookup(snapshot, step),
  );
  return (row: AnalyticsRow): CellValue => {
    let current: AnalyticsRow | undefined = row;
    for (const next of steps) {
      current = next(current);
      if (!current) return null;
    }
    return current.values[field.id] ?? null;
  };
};

const compare = (field: Field, left: Scalar, right: Scalar) => {
  if (left === right) return 0;
  if (left === null) return 1;
  if (right === null) return -1;
  if (["decimal", "integer", "timestamp"].includes(field.kind))
    return order(decimal(String(left)), decimal(String(right)));
  return left < right ? -1 : 1;
};
const sorted = (fields: Field[], a: PivotAxis, b: PivotAxis) => {
  for (const [index, field] of fields.entries()) {
    const left = a.path[index],
      right = b.path[index];
    if (!left || !right) return b.path.length - a.path.length;
    const diff = compare(field, left.value, right.value);
    if (diff) return diff;
  }
  return 0;
};
/** Prefix axes include grand totals and typed null buckets. Every row enters each prefix once. */
export const axis = (fields: Field[]) => {
  const all = new Map<string, PivotAxis>();
  let size = 0;
  const admit = (path: PivotLevel[]) => {
    const key = JSON.stringify(path.map((level) => level.value));
    const known = all.get(key);
    if (known) return known;
    size += key.length;
    ensure(all.size < 8192 && key.length <= 16384 && size <= 2097152);
    const item = {
      key,
      path,
      subtotal: path.length === 0 || path.length < fields.length,
    };
    all.set(key, item);
    return item;
  };
  const grand = admit([]);
  const bind = (snapshot: Snapshot, definition: Definition, source: string) => {
    const steps = fields.map((field) => ({
      field: field.id,
      get: accessor(snapshot, definition, source, field),
    }));
    return (row: AnalyticsRow) => {
      const entries = [grand];
      let frontier = [grand];
      for (const { field, get } of steps) {
        const values = members(get(row));
        frontier = frontier.flatMap((parent) =>
          values.map((value) => admit([...parent.path, { field, value }])),
        );
        entries.push(...frontier);
      }
      return entries;
    };
  };
  return {
    grand,
    bind,
    ordered: () => [...all.values()].sort((a, b) => sorted(fields, a, b)),
  };
};
