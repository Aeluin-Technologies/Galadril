import type {
  AnalyticsFilter,
  AnalyticsRow,
  Definition,
  Measure,
  PivotAxis,
  PivotCell,
  PivotResult,
  Projection,
  Snapshot,
  Widget,
} from "./contract.ts";
import { aggregate } from "./aggregate.ts";
import { display, fraction, minus } from "./decimal.ts";
import { measureUnit } from "./definition.ts";
import { axis } from "./paths.ts";
import { corresponding, select } from "./selection.ts";
import { projection } from "./snapshot.ts";
import { byId, ensure } from "./validation.ts";

interface Bucket {
  row: PivotAxis;
  column: PivotAxis;
  current: AnalyticsRow[];
  baseline: AnalyticsRow[];
  highlight: number;
}
const metrics = (definition: Definition, widget: Widget): Measure[] => {
  if (widget.measures.length)
    return widget.measures.map((id) => {
      const measure = byId(definition.measures, id);
      const unit = measureUnit(
        measure.op,
        byId(definition.fields, measure.field),
      );
      return unit ? { ...measure, unit } : measure;
    });
  const field = byId(
    definition.fields,
    widget.rows[0] ?? widget.columns[0] ?? definition.fields[0]?.id ?? "",
  );
  return [
    {
      field: field.id,
      source: field.source,
      op: "count",
      id: "_count",
      label: "n",
      unit: "count",
    },
  ];
};
const scopes = (
  snapshot: Snapshot,
  definition: Definition,
  filters: readonly AnalyticsFilter[],
) => {
  const permanent = filters.filter((f) => f.mode === "scope");
  const baseline = filters.filter((f) => f.mode === "compare");
  const highlights = filters.filter((f) => f.mode === "highlight");
  const active = filters.filter(
    (f) => f.mode !== "compare" && f.mode !== "highlight",
  );
  return {
    current: select(snapshot, definition, active),
    baseline: baseline.length
      ? select(snapshot, definition, [...permanent, ...baseline])
      : undefined,
    highlights: highlights.length
      ? select(snapshot, definition, [...active, ...highlights])
      : undefined,
  };
};

interface ResultEntry {
  result: PivotResult;
  projections: Projection[];
  weight: number;
}
const execute = (
  snapshot: Snapshot,
  definition: Definition,
  widget: Widget,
  measures: Measure[],
  filters: readonly AnalyticsFilter[],
  drills: WeakMap<PivotCell, readonly AnalyticsRow[]>,
) => {
  const dimensions = (ids: string[]) =>
    ids.map((id) => byId(definition.fields, id));
  const vertical = dimensions(widget.rows),
    horizontal = dimensions(widget.columns);
  ensure([...vertical, ...horizontal].filter((f) => f.many).length <= 1);
  const rows = axis(vertical),
    columns = axis(horizontal);
  const { current, baseline, highlights } = scopes(
    snapshot,
    definition,
    filters,
  );
  const cells: PivotCell[] = [];
  let total = 0,
    work = 0,
    weight = 0;
  for (const source of new Set(measures.map((m) => m.source))) {
    const rowAxes = rows.bind(snapshot, definition, source),
      columnAxes = columns.bind(snapshot, definition, source);
    const metrics = measures.filter((m) => m.source === source);
    const highlighted = new Set(highlights?.get(source));
    const buckets = new Map<PivotAxis, Map<PivotAxis, Bucket>>();
    let planned = cells.length;
    const bucket = (row: PivotAxis, column: PivotAxis) => {
      let line = buckets.get(row);
      if (!line) {
        line = new Map();
        buckets.set(row, line);
      }
      const found = line.get(column);
      if (found) return found;
      planned += metrics.length;
      ensure(planned <= 32768);
      const entry = { row, column, current: [], baseline: [], highlight: 0 };
      line.set(column, entry);
      return entry;
    };
    bucket(rows.grand, columns.grand);
    const collect = (
      observations: readonly AnalyticsRow[],
      mode: "current" | "baseline",
    ) => {
      for (const observation of observations) {
        const paths = rowAxes(observation),
          cols = columnAxes(observation);
        const visits = paths.length * cols.length;
        work += visits * metrics.length;
        weight += visits;
        ensure(work <= 524288);
        for (const row of paths)
          for (const column of cols) {
            const entry = bucket(row, column);
            entry[mode].push(observation);
            if (mode === "current" && highlighted.has(observation))
              entry.highlight++;
          }
      }
    };
    const selected = current.get(source);
    ensure(selected);
    total += selected.length;
    collect(selected, "current");
    if (baseline) collect(baseline.get(source) ?? [], "baseline");
    for (const measure of metrics) {
      const evaluate = aggregate(measure);
      const requiredAxes = measure.nonAdditive?.map((id) => {
        const field = byId(definition.fields, id);
        return new Set(
          [...vertical, ...horizontal]
            .filter(
              (axis) =>
                corresponding(definition.fields, field, axis.source)?.id ===
                axis.id,
            )
            .map((axis) => axis.id),
        );
      });
      for (const line of buckets.values())
        for (const entry of line.values()) {
          const { row, column } = entry;
          const valid =
            requiredAxes?.every((aliases) =>
              [...row.path, ...column.path].some((level) =>
                aliases.has(level.field),
              ),
            ) ?? true;
          const value = valid ? evaluate(entry.current) : null;
          const prior = valid && baseline ? evaluate(entry.baseline) : null;
          const cell = {
            row: row.key,
            column: column.key,
            measure: measure.id,
            value: value ? display(value) : null,
            exact: value ? fraction(value) : null,
            baseline: prior ? display(prior) : null,
            delta: value && prior ? display(minus(value, prior)) : null,
            count: entry.current.length,
            highlight: entry.highlight,
          };
          cells.push(Object.freeze(cell));
          drills.set(cell, entry.current);
        }
    }
  }
  const result: PivotResult = {
    rows: rows.ordered(),
    columns: columns.ordered(),
    cells,
    measures,
    total,
    comparison: !!baseline,
    highlighting: !!highlights,
  };
  return { result: Object.freeze(result), weight: weight + cells.length * 12 };
};

/** Convert a pivot coordinate to a conjunctive filter, omitting rolled-up dimensions. */
export const cellFilters = (
  result: PivotResult,
  cell: PivotCell,
): AnalyticsFilter[] => {
  const row = result.rows.find((axis) => axis.key === cell.row),
    column = result.columns.find((axis) => axis.key === cell.column);
  ensure(row && column);
  return [...row.path, ...column.path].map((level) => ({
    field: level.field,
    values: [level.value],
  }));
};
const dependencies = (definition: Definition, measures: Measure[]) => {
  const sources = new Set(measures.map((m) => m.source));
  const links = (definition.relations ?? []).map((r) => [
    byId(definition.fields, r.from).source,
    byId(definition.fields, r.to).source,
  ]);
  for (const id of sources)
    for (const link of links)
      if (link.includes(id)) for (const other of link) sources.add(other);
  return [...sources];
};

/** Per-board query cache. Reuse requires identity of every participating authorized projection. */
export class AnalyticsEngine {
  private cache = new Map<string, ResultEntry>();
  private weight = 0;
  private live = new Set<Projection>();
  private bindings = new WeakMap<PivotResult, readonly Projection[]>();
  private drills = new WeakMap<PivotCell, readonly AnalyticsRow[]>();

  /** Drop all active materializations and drill references on epoch changes. */
  clear() {
    this.cache.clear();
    this.live.clear();
    this.bindings = new WeakMap();
    this.weight = 0;
    this.drills = new WeakMap();
  }

  /** Execute over the caller's widget group. Presentation-only changes do not invalidate aggregates. */
  query(
    snapshot: Snapshot,
    definition: Definition,
    widget: Widget,
    filters: readonly AnalyticsFilter[] = [],
  ): PivotResult {
    this.live = new Set(Object.values(snapshot.sources));
    for (const [key, entry] of this.cache) {
      if (entry.projections.every((p) => this.live.has(p))) continue;
      this.cache.delete(key);
      this.weight -= entry.weight;
    }
    ensure(filters.length <= 32);
    const measures = metrics(definition, widget);
    const sources = dependencies(definition, measures);
    const projections = sources.map((id) => projection(snapshot, id));
    const relevant = filters.filter((f) => {
      const field = byId(definition.fields, f.field);
      return f.indices
        ? sources.includes(field.source)
        : sources.some((id) => corresponding(definition.fields, field, id));
    });
    const key = JSON.stringify([
      definition.fields,
      definition.relations,
      widget.rows,
      widget.columns,
      measures,
      relevant,
    ]);
    ensure(key.length <= 2097152);
    const previous = this.cache.get(key);
    if (previous) {
      this.cache.delete(key);
      if (projections.every((p, i) => previous.projections[i] === p)) {
        this.cache.set(key, previous);
        return previous.result;
      }
      this.weight -= previous.weight;
    }
    const entry = execute(
      snapshot,
      definition,
      widget,
      measures,
      relevant,
      this.drills,
    );
    const weight = entry.weight + Math.ceil(key.length / 4);
    this.bindings.set(entry.result, projections);
    this.cache.set(key, { ...entry, weight, projections });
    this.weight += weight;
    while (this.cache.size > 32 || this.weight > 1048576) {
      const oldest = this.cache.entries().next().value;
      if (!oldest) break;
      this.cache.delete(oldest[0]);
      this.weight -= oldest[1].weight;
    }
    return entry.result;
  }

  /** Return a copy of original current observations, never a sum of children. */
  drill(result: PivotResult, cell: PivotCell): AnalyticsRow[] {
    ensure(this.bindings.get(result)?.every((p) => this.live.has(p)));
    const observations = this.drills.get(cell);
    ensure(observations && result.cells.includes(cell));
    return [...observations];
  }
}
