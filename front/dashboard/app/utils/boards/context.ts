import type { AnalyticsEngine } from "../analytics/engine.ts";
import { matchingRows } from "../analytics/selection.ts";
import type {
  AnalyticsFilter,
  PivotResult,
  Definition,
  Snapshot,
  Widget,
  Scalar,
  SavedSelection,
} from "../analytics/contract.ts";

/** One gesture can select both coordinates, without feedback between sibling views. */
export const changeSelection = (
  current: readonly AnalyticsFilter[],
  incoming: readonly AnalyticsFilter[],
  origin: string,
  mode: SavedSelection["mode"],
) => {
  const next = incoming.map((item) => ({ ...item, origin, mode }));
  const replace = (item: AnalyticsFilter) =>
    item.origin === origin &&
    item.mode === mode &&
    (origin !== "context" ||
      next.some((filter) => filter.field === item.field));
  const rest = current.filter((item) => !replace(item));
  if (JSON.stringify(current.filter(replace)) === JSON.stringify(next))
    return rest;
  return [...rest, ...next].slice(-32);
};
const group = (definition: Definition, origin?: string) =>
  definition.widgets.find((item) => item.id === origin)?.group ??
  definition.group;

/** Selectors remain independently actionable while other views react to their marks. */
export const forWidget = (
  definition: Definition,
  widget: Widget,
  filters: readonly AnalyticsFilter[],
) => {
  if (widget.mode === "independent") return [];
  return filters.filter(
    (item) =>
      item.mode !== "scope" &&
      group(definition, item.origin) === (widget.group ?? definition.group) &&
      !(widget.kind === "slicer" && item.origin === widget.id),
  );
};

/** Read selector options from admitted observations, preserving null and boolean types. */
export const domain = (
  definition: Definition,
  snapshot: Snapshot,
  id: string,
) => {
  const field = definition.fields.find((item) => item.id === id);
  const values = new Set<Scalar>();
  if (field)
    for (const row of snapshot.sources[field.source]?.rows ?? []) {
      const item = row.values[id];
      if (item === undefined) continue;
      if (
        item === null ||
        typeof item === "string" ||
        typeof item === "boolean"
      )
        values.add(item);
      else for (const value of item) values.add(value);
    }
  return values;
};

/** Cross-board routing uses an explicit semantic binding and the receiving board's current domain. */
export const linkedFilters = (
  from: Definition,
  to: Definition,
  target: Snapshot,
  filters: readonly AnalyticsFilter[],
  source?: Snapshot,
): AnalyticsFilter[] => {
  if (!to.group || from.group !== to.group) return [];
  return filters.flatMap((filter) => {
    if (
      (!filter.values && !source) ||
      filter.indices ||
      group(from, filter.origin) !== from.group
    )
      return [];
    const field = from.fields.find((item) => item.id === filter.field);
    if (!field?.semantic) return [];
    const candidates = to.fields.filter(
      (item) =>
        item.semantic === field.semantic &&
        item.kind === field.kind &&
        item.unit === field.unit &&
        !!item.many === !!field.many,
    );
    const compatible = candidates[0];
    if (!compatible || candidates.length !== 1) return [];
    if (field.kind === "relation") {
      const expected = target.sources[compatible.source]?.types[compatible.id];
      const actual = source?.sources[field.source]?.types[field.id];
      if (
        !expected ||
        !actual ||
        expected.replace(/^Option<(.*)>$/, "$1") !==
          actual.replace(/^Option<(.*)>$/, "$1")
      )
        return [];
    }
    const allowed = domain(to, target, compatible.id);
    if (source) {
      const live = domain(from, source, field.id);
      for (const value of allowed) if (!live.has(value)) allowed.delete(value);
    }
    let values = filter.values;
    if (!values && source) {
      try {
        values = [
          ...new Set(
            matchingRows(source, from, field.source, [filter]).flatMap(
              (row) => {
                const item = row.values[field.id];
                return typeof item === "string" && allowed.has(item)
                  ? [item]
                  : [];
              },
            ),
          ),
        ];
      } catch {
        values = [];
      }
    }
    return [
      {
        field: compatible.id,
        origin: "context",
        mode: filter.mode,
        values: (values ?? []).filter((value) => allowed.has(value)),
      },
    ];
  });
};

/** Drill changes only the addressed axis, retaining the widget and measure contracts. */
export const refineAxes = (
  definition: Definition,
  widget: Widget,
  field: string,
  direction: 1 | -1,
) => {
  const axes = [...widget.rows, ...widget.columns];
  if (!axes.includes(field)) return;
  for (const { levels } of definition.hierarchies ?? []) {
    const index = levels.indexOf(field);
    const next = levels[index + direction];
    if (index < 0 || !next || axes.includes(next)) continue;
    const replace = (id: string) => (id === field ? next : id);
    return {
      ...widget,
      rows: widget.rows.map(replace),
      columns: widget.columns.map(replace),
    };
  }
};

/** Only a declared relation can carry row membership to another source. */
export const relatedSources = (definition: Definition, source: string) => {
  const byField = new Map(
    definition.fields.map((item) => [item.id, item.source]),
  );
  const connected = new Set([source]);
  for (const id of connected)
    for (const edge of definition.relations ?? []) {
      const from = byField.get(edge.from),
        to = byField.get(edge.to);
      if (from && to) {
        if (from === id) connected.add(to);
        if (to === id) connected.add(from);
      }
    }
  return definition.sources.filter((item) => connected.has(item.id));
};

/** Yield between bounded queries and discard the whole batch on a newer gesture. */
export const evaluateViews = async (
  engine: AnalyticsEngine,
  definition: Definition,
  snapshot: Snapshot,
  filters: readonly AnalyticsFilter[],
  signal: AbortSignal,
) => {
  const views: { widget: Widget; result: PivotResult | null }[] = [];
  let resume = performance.now() + 8;
  for (const widget of definition.widgets) {
    if (performance.now() >= resume) {
      await new Promise<void>((ready) => setTimeout(ready, 0));
      resume = performance.now() + 8;
    }
    if (signal.aborted) return;
    const criteria = forWidget(definition, widget, filters);
    try {
      views.push({
        widget,
        result: engine.query(snapshot, definition, widget, criteria),
      });
    } catch {
      views.push({ widget, result: null });
    }
  }
  return views;
};
