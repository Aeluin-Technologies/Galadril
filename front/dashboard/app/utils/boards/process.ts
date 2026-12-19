import type { ResultRow } from "../result-tables.ts";
import { parseDefinition } from "../analytics/definition.ts";
import { ensure } from "../analytics/validation.ts";

/** Each row key denotes a single, comparable observation grain. */
export const processAxes = new Map([
  ["edges", ["source", "target"]],
  ["states", ["source", "target"]],
  ["activities", ["activity"]],
  ["bindings", ["activity", "object_type", "qualifier"]],
  ["variants", ["variant", "path"]],
  ["parallel", ["source", "target"]],
  ["resources", ["resource"]],
  ["diagnostics", ["kind", "subject", "unit", "status"]],
  ["summary", []],
]);

const scenarioGrain = ["scenario", "node", "metric"];
/** Extra dimensions differentiate ticks, bins and mechanism-specific effects. */
export const scenarioAxes = new Map([
  ["scenario_solutions", ["scenario"]],
  ["scenario_outcomes", [...scenarioGrain, "semantics"]],
  ["scenario_trajectory", [...scenarioGrain, "tick"]],
  ["scenario_distribution", [...scenarioGrain, "lower", "upper"]],
  ["scenario_risk", [...scenarioGrain, "op", "threshold"]],
  ["scenario_sensitivity", [...scenarioGrain, "variable"]],
]);

const axesFor = (table: string, row: ResultRow | undefined) => {
  const axes = processAxes.get(table);
  if (table !== "bindings" || !row) return axes;
  return axes?.filter((key) => key === "activity" || Object.hasOwn(row, key));
};

const rowKey = (axis: string[], row: ResultRow) =>
  JSON.stringify([...axis.map((id) => row[id]), row.currency]);

/** Preserve unmatched rows and never divide or subtract incompatible measures. */
export const compareRows = (
  table: string,
  current: readonly ResultRow[],
  reference: readonly ResultRow[],
) => {
  const axis = axesFor(table, current[0] ?? reference[0]);
  ensure(axis);
  const result = new Map<
    string,
    { current?: ResultRow; reference?: ResultRow }
  >();
  const insert = (rows: readonly ResultRow[], key: "current" | "reference") => {
    for (const row of rows) {
      if (axesFor(table, row)?.length !== axis.length) return false;
      const id = rowKey(axis, row);
      const item = result.get(id) ?? {};
      if (item[key] || axis.some((field) => !Object.hasOwn(row, field)))
        return false;
      item[key] = row;
      result.set(id, item);
    }
    return true;
  };
  if (!insert(current, "current") || !insert(reference, "reference")) {
    const separate: { current?: ResultRow; reference?: ResultRow }[] =
      current.map((row) => ({ current: row }));
    return separate.concat(reference.map((row) => ({ reference: row })));
  }
  return [...result.values()];
};

type Point = { x: number; y: number };
const path = (a: Point, b: Point) => {
  const { x, y } = a;
  if (a === b) return "M" + (x - 8) + "," + (y - 8) + " c-64,-64 80,-64 17,-2";
  const dx = b.x - x,
    dy = b.y - y;
  const length = Math.hypot(dx, dy);
  const vector = (position: number, offset: number) =>
    [
      x + (dx * position - offset * dy) / length,
      y + (dy * position + offset * dx) / length,
    ].join(",");
  return (
    "M" +
    vector(13, 3) +
    " Q" +
    vector(length / 2, Math.min(length / 4, 54)) +
    " " +
    vector(length - 16, 5)
  );
};

/** A single vertex per activity. Reverse edges and self-loops take distinct paths. */
export const flowGraph = (rows: readonly ResultRow[]) => {
  const activities = new Set<string>();
  const pairs = rows.map(({ source, target, count }) => {
    ensure(
      typeof source === "string" &&
        typeof target === "string" &&
        typeof count === "number" &&
        Number.isSafeInteger(count) &&
        count > 0,
    );
    activities.add(source);
    activities.add(target);
    return { source, target, count };
  });
  const nodes = [...activities].sort().map((name, index) => {
    const angle = (index * 2 * Math.PI) / activities.size;
    return {
      name,
      x: 320 + 212 * Math.cos(angle),
      y: 260 + 179 * Math.sin(angle),
    };
  });
  const positions = new Map(nodes.map((node) => [node.name, node]));
  const edges = pairs.map((pair) => {
    const a = positions.get(pair.source),
      b = positions.get(pair.target);
    ensure(a && b);
    return { ...pair, path: path(a, b) };
  });
  return { nodes, edges };
};
type Coordinate = {
  pipeline: string;
  step: string;
  run: string;
  revision: string;
};

const unit = (key: string, currency: ResultRow[string] | undefined) => {
  if (key.endsWith("_ms")) return "ms";
  if (key === "cost_minor" && typeof currency === "string")
    return currency + " minor";
  if (key.endsWith("utilization")) return "1";
  if (key === "throughput_per_hour") return "events/h";
  return undefined;
};

/** A dashboard references the admitted report. No displayed row or evidence identifier is embedded. */
export const reportDashboard = (
  coordinate: Coordinate,
  table: string,
  rows: readonly ResultRow[],
  title: string,
  caption: (key: string) => string,
  node = "",
) => {
  const first = rows[0],
    axes =
      table === "decision_metrics"
        ? ["node", "arm"]
        : (scenarioAxes.get(table) ?? axesFor(table, first));
  ensure(first && axes && axes.every((axis) => Object.hasOwn(first, axis)));
  const source =
    table === "decision_metrics"
      ? "decision"
      : scenarioAxes.has(table)
        ? "scenario"
        : "process";
  const grain = node ? node + "." + table : table;
  const fields = Object.entries(first).map(([id, value]) => ({
    id,
    source,
    label: caption(id),
    kind:
      typeof value === "number"
        ? "decimal"
        : typeof value === "boolean"
          ? "boolean"
          : "text",
    semantic: source + "_" + id,
    unit: unit(id, first.currency),
  }));
  const measures = fields
    .filter(
      (field) =>
        field.kind === "decimal" &&
        field.id !== "value" &&
        (source === "process" ||
          (!axes.includes(field.id) && field.id !== "depth")),
    )
    .map((field) => ({
      id: "measure_" + field.id,
      source,
      label: field.label,
      field: field.id,
      ...(source === "scenario"
        ? { role: "simulated" }
        : source === "decision"
          ? { role: "evaluated" }
          : {}),
      ...(field.id === "count" && table === "edges"
        ? { op: "sum" }
        : { op: "max", nonAdditive: axes }),
    }));
  const firstKey = Object.keys(first)[0];
  ensure(firstKey);
  if (!measures.length)
    measures.push({
      id: "records",
      label: caption("records"),
      source,
      field: firstKey,
      op: "count",
    });
  const common = {
    rows: axes,
    columns: [],
    measures: measures.map((item) => item.id),
    width: 12,
  };
  const widgets = [
    {
      id: "evidence",
      title,
      kind: axes.length ? "pivot" : "metric",
      ...common,
    },
  ];
  if (table === "edges" || table === "states")
    widgets.unshift({ id: "flow", title, kind: "graph", ...common });
  return parseDefinition({
    version: 1,
    title,
    group: source,
    sources: [
      {
        id: source,
        label: title,
        grain: table,
        input: {
          kind: "pipeline",
          ...coordinate,
          fields: fields.map(
            (field) => field.id + "=@table." + grain + "." + field.id,
          ),
        },
      },
    ],
    fields,
    measures,
    widgets,
  });
};
