import type {
  AnalyticsFilter,
  Field,
  Measure,
  PivotCell,
  Scalar,
} from "./analytics/index.ts";
import { decimal, order } from "./analytics/decimal.ts";

/** Display coordinates can be approximate. Never use them as a selection or aggregate. */
export const chartNumber = (input: unknown): number | undefined => {
  if (typeof input !== "string") return;
  const value = Number(input);
  if (
    !Number.isFinite(value) ||
    (Number.isInteger(value) && !Number.isSafeInteger(value))
  )
    return;
  try {
    const exact = decimal(input);
    if (value === 0 && exact.numerator !== 0n) return;
    return value;
  } catch {
    return;
  }
};

/** WGS84 in renderer order. An invalid coordinate must not become the origin. */
export const coordinates = (
  latitude: unknown,
  longitude: unknown,
): [number, number] | undefined => {
  const lat = chartNumber(latitude),
    lon = chartNumber(longitude);
  if (
    lat === undefined ||
    lon === undefined ||
    Math.abs(lat) > 90 ||
    Math.abs(lon) > 180
  )
    return;
  if (typeof latitude !== "string" || typeof longitude !== "string") return;
  const inside = (value: string, bound: string) =>
    order(decimal(value), decimal(bound)) <= 0 &&
    order(decimal(value), decimal("-" + bound)) >= 0;
  if (inside(latitude, "90") && inside(longitude, "180")) return [lon, lat];
};

/** Recover a mark only from this render's registry. Renderer payloads are untrusted. */
export const plottedMember = <T>(
  event: unknown,
  registry: ReadonlyMap<string, T>,
): T | undefined => {
  if (
    !event ||
    typeof event !== "object" ||
    !("componentType" in event) ||
    event.componentType !== "series" ||
    !("data" in event)
  )
    return;
  const { data } = event;
  if (
    data &&
    typeof data === "object" &&
    "id" in data &&
    typeof data.id === "string"
  )
    return registry.get(data.id);
};

/** Index ranges are inclusive and use SDK ordering without numeric conversion. */
export const brushRange = (
  values: readonly Scalar[],
  start: number,
  end: number,
) => {
  const min = values[Math.min(start, end)],
    max = values[Math.max(start, end)];
  if (typeof min === "string" && typeof max === "string") return { min, max };
};

/** Preserve explicit nulls and category identity, even when their labels coincide. */
export const brushFilter = (
  field: string,
  values: readonly Scalar[],
  start: number,
  end: number,
  ordered: boolean,
): AnalyticsFilter | undefined => {
  if (
    !Number.isInteger(start) ||
    !Number.isInteger(end) ||
    Math.min(start, end) < 0 ||
    Math.max(start, end) >= values.length
  )
    return;
  const range = ordered ? brushRange(values, start, end) : undefined;
  if (range) return { field, ...range };
  return {
    field,
    values: values.slice(Math.min(start, end), Math.max(start, end) + 1),
  };
};

/** Clamp a zero-based page after filtering without mutating persistent state. */
export const visiblePage = <T>(
  data: readonly T[],
  page: number,
  size: number,
) => {
  const index = Math.max(0, Math.min(page, Math.ceil(data.length / size) - 1));
  return { index, items: data.slice(index * size, (index + 1) * size) };
};

/** Index sparse cells by opaque engine keys, including arbitrary Unicode data. */
export const cellIndex = (cells: readonly PivotCell[]) => {
  const index = new Map<string, Map<string, Map<string, PivotCell>>>();
  for (const cell of cells) {
    const row =
      index.get(cell.row) ?? new Map<string, Map<string, PivotCell>>();
    const column = row.get(cell.column) ?? new Map<string, PivotCell>();
    column.set(cell.measure, cell);
    row.set(cell.column, column);
    index.set(cell.row, row);
  }
  return (row: string, column: string, measure: string) =>
    index.get(row)?.get(column)?.get(measure);
};

/** Avoid synthesizing intervals across independent models, grains or units. */
export const bandFor = (
  measures: readonly Measure[],
  forecast: Measure,
  row: string,
  column: string,
  lookup: ReturnType<typeof cellIndex>,
) => {
  const candidates = measures.filter(
    (m) => m.source === forecast.source && m.unit === forecast.unit,
  );
  const match = (role: Measure["role"]) => {
    const matches = candidates.filter((m) => m.role === role);
    return matches.length === 1 ? matches[0] : undefined;
  };
  if (match("forecast")?.id !== forecast.id) return;
  const lo = match("lower"),
    hi = match("upper");
  if (!lo || !hi) return;
  // Aggregating marginal quantiles does not yield quantiles of an aggregate.
  if (
    [lo, hi, forecast].some(
      (m) =>
        ["ratio", "count", "distinct"].includes(m.op) ||
        lookup(row, column, m.id)?.count !== 1,
    )
  )
    return;
  const left = lookup(row, column, lo.id)?.value,
    right = lookup(row, column, hi.id)?.value;
  const lower = chartNumber(left),
    upper = chartNumber(right);
  if (
    lower === undefined ||
    upper === undefined ||
    !left ||
    !right ||
    order(decimal(left), decimal(right)) > 0
  )
    return;
  return { lower, upper };
};

/** Date labels are UTC. Preserve out-of-range instants as exact epoch strings. */
export const levelText = (
  value: Scalar,
  kind: Field["kind"] | undefined,
  missing: string,
  blank: string,
): string => {
  if (value === null) return missing;
  if (value === "") return blank;
  if (kind === "timestamp" && typeof value === "string") {
    const date = new Date(Number(value));
    if (Number.isFinite(date.getTime())) return date.toISOString();
  }
  return String(value);
};

/** One aligned facet. Missing cells remain gaps, never zero or interpolated readings. */
export const plotData = (
  measures: readonly Measure[],
  rows: readonly string[],
  column: string,
  lookup: ReturnType<typeof cellIndex>,
) => {
  const highlights = new Set<number>();
  let omitted = false;
  let invalidBand = false;
  const plotted = (value: string | null | undefined) => {
    const coordinate = chartNumber(value);
    if (value != null && coordinate === undefined) omitted = true;
    return coordinate;
  };
  const lines = measures
    .filter((m) => m.role !== "lower" && m.role !== "upper")
    .map((measure) => {
      const cells = rows.map((row) => lookup(row, column, measure.id));
      const values = cells.map((cell, index) => {
        if (cell?.highlight) highlights.add(index);
        return plotted(cell?.value);
      });
      const baseline = cells.map((cell) => plotted(cell?.baseline));
      const hasBounds =
        measure.role === "forecast" &&
        measures.some(
          (m) =>
            m.source === measure.source &&
            (m.role === "lower" || m.role === "upper"),
        );
      const bounds = rows.map((row, index) => {
        if (!hasBounds || values[index] === undefined) return;
        const pair = bandFor(measures, measure, row, column, lookup);
        if (!pair) invalidBand = true;
        return pair;
      });
      return { measure, values, baseline, bounds };
    });
  return { lines, highlights, omitted, invalidBand };
};
