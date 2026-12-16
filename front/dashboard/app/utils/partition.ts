import type { Json } from "./pipeline.ts";
import { parseObject, record, records, text } from "../../shared/records.ts";

/** Preserve unknown extension parameters during incremental edits. */
export const settings = (value: Json | undefined): Record<string, Json> =>
  value && typeof value === "object" && !Array.isArray(value) ? value : {};

const count = (value: unknown): number => {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
    throw new Error("INVALID_COUNT");
  return value;
};
const metrics = (value: unknown) => {
  const values = Object.entries(record(value));
  if (!values.length || values.length > 64) throw new Error("INVALID_OUTPUT");
  return values.map(([label, score]) => {
    if (typeof score === "number" && Number.isFinite(score))
      return { label, score };
    if (
      typeof score === "boolean" ||
      (typeof score === "string" && score.length > 0 && score.length <= 512)
    )
      return { label, score: String(score) };
    if (
      Array.isArray(score) &&
      score.length > 0 &&
      score.length <= 1024 &&
      score.every(
        (item: unknown) => typeof item === "number" && Number.isFinite(item),
      )
    )
      return { label, score: score.join(", ") };
    throw new Error("INVALID_SCORE");
  });
};

const finite = (value: unknown): number => {
  if (typeof value !== "number" || !Number.isFinite(value))
    throw new Error("INVALID_VALUE");
  return value;
};
const series = (value: unknown): number[] => {
  if (!Array.isArray(value) || !value.length || value.length > 512)
    throw new Error("INVALID_SERIES");
  return value.map(finite);
};

const predictionSeries = (name: string, raw: Record<string, unknown>) => {
  const origin = finite(raw.origin);
  const step = finite(raw.step);
  const point = series(raw.point);
  if (
    !Number.isSafeInteger(origin) ||
    !Number.isInteger(step) ||
    step <= 0 ||
    step > 2 ** 53 ||
    BigInt(origin) + BigInt(step) * BigInt(point.length) >
      BigInt(Number.MAX_SAFE_INTEGER) ||
    !Array.isArray(raw.quantiles) ||
    raw.quantiles.length > 19
  )
    throw new Error("INVALID_FORECAST");
  const quantiles = records(raw.quantiles).map((q) => ({
    probability: finite(q.probability),
    values: series(q.values),
  }));
  for (const [index, q] of quantiles.entries()) {
    const previous = quantiles[index - 1];
    if (
      q.probability <= (previous?.probability ?? 0) ||
      q.probability >= 1 ||
      q.values.length !== point.length ||
      q.values.some((n, i) => n < (previous?.values[i] ?? -Infinity))
    )
      throw new Error("INVALID_QUANTILES");
  }
  const ticks = point.map((_, i) =>
    String(BigInt(origin) + BigInt(step) * BigInt(i + 1)),
  );
  return { name, origin, step, point, ticks, quantiles };
};
export type PredictionSeries = ReturnType<typeof predictionSeries>;

const output = (value: unknown) => {
  const values: ReturnType<typeof metrics> = [];
  const forecasts: PredictionSeries[] = [];
  const entries = Object.entries(record(value));
  if (!entries.length || entries.length > 64) throw new Error("INVALID_OUTPUT");
  for (const [label, score] of entries) {
    const raw = record(score);
    if ("fields" in raw) {
      for (const field of metrics(raw.fields))
        values.push({ ...field, label: label + "." + field.label });
    } else if ("point" in raw) forecasts.push(predictionSeries(label, raw));
    else values.push(...metrics({ [label]: score }));
  }
  return { values, forecasts };
};

const interval = (value: unknown) => {
  if (value == null) return null;
  const item = record(value);
  const lower = finite(item.lower),
    upper = finite(item.upper),
    level = finite(item.level),
    samples = count(item.samples);
  if (
    lower > upper ||
    !Number.isFinite(upper - lower) ||
    level <= 0 ||
    level >= 1 ||
    !samples ||
    samples > 16384
  )
    throw new Error("INVALID_INTERVAL");
  return {
    lower,
    upper,
    level,
    samples,
    target: text(item.target),
    method: text(item.method),
  };
};

/** Accept only a bounded, parent-first tree from the requested signed coordinate. */
export const parseReport = (raw: unknown, pipeline: string, step: string) => {
  const value = parseObject(raw);
  const items = records(value.nodes);
  if (
    value.pipeline !== pipeline ||
    value.step !== step ||
    !items.length ||
    items.length > 512
  )
    throw new Error("INVALID_REPORT");
  const depths = new Map<string, number>();
  const nodes = items.map((item, index) => {
    const key = text(item.key);
    const parent = item.parent === null ? null : text(item.parent);
    const depth = count(item.depth);
    const axis = item.axis_index == null ? null : count(item.axis_index);
    if (
      !/^[a-f0-9]{32}$/.test(key) ||
      depths.has(key) ||
      depth > 12 ||
      (axis !== null && (axis > 11 || depth === 0)) ||
      (parent === null
        ? index !== 0 || depth !== 0
        : depth === 0 || depths.get(parent) !== depth - 1)
    )
      throw new Error("INVALID_PARTITION");
    depths.set(key, depth);
    const estimate = record(item.estimate);
    const decision = text(item.decision);
    if (!["split", "keep", "merge", "budget", "leaf"].includes(decision))
      throw new Error("INVALID_DECISION");
    return {
      key,
      parent,
      depth,
      decision,
      label: text(item.label),
      size: count(item.size),
      axis,
      ...output(estimate.values),
      statistical: interval(estimate.statistical),
      signals: ["heterogeneity", "loss", "uncertainty"].flatMap((label) => {
        const score = estimate[label];
        return typeof score === "number" && Number.isFinite(score)
          ? [{ label, score }]
          : [];
      }),
    };
  });
  const aggregate = output(value.aggregate);
  const methods = record(value.methods);
  return {
    nodes,
    model: text(value.model),
    version: text(value.version),
    generation: text(value.generation),
    revision: text(value.revision),
    data: text(value.data_digest),
    run: value.run_id == null ? "" : text(value.run_id),
    request: value.request_id == null ? "" : text(value.request_id),
    methods: ["refinement", "evaluation", "composition", "uncertainty"].flatMap(
      (key) =>
        methods[key] == null ? [] : [{ key, description: text(methods[key]) }],
    ),
    aggregate: aggregate.values,
    forecasts: aggregate.forecasts,
  };
};
export type PartitionReport = ReturnType<typeof parseReport>;

/** Pin the ancestry of a requested split. A collapse invalidates all descendant choices. */
export const refinePlan = (
  plan: Record<string, Json>,
  report: PartitionReport,
  key: string,
  action: "split" | "merge" | "keep",
) => {
  const nodes = new Map(report.nodes.map((node) => [node.key, node]));
  const overrides = new Map(Object.entries(settings(plan.overrides)));
  const target = nodes.get(key);
  if (!target) throw new Error("UNKNOWN_PARTITION");
  let parent = target.parent;
  while (parent) {
    overrides.set(parent, "split");
    parent = nodes.get(parent)?.parent ?? null;
  }
  if (action !== "split") {
    const hidden = new Set([key]);
    for (const node of report.nodes)
      if (node.parent && hidden.has(node.parent)) {
        hidden.add(node.key);
        overrides.delete(node.key);
      }
  }
  overrides.set(key, action);
  return { ...plan, overrides: Object.fromEntries(overrides) };
};

const digest = (id: string) => {
  if (!/^[a-f0-9]{64}$/.test(id)) throw new Error("INVALID_DIGEST");
  return id;
};

/** A replay can only reference a result of the same deployed revision. */
export const replayReference = (
  report: Pick<PartitionReport, "revision" | "run" | "data">,
  revision: string,
) => {
  if (report.revision !== revision) throw new Error("STALE_REPORT");
  return {
    kind: "replay",
    run_id: digest(report.run),
    data_digest: digest(report.data),
  };
};

/** Project only the selected source's reference fields into an upload manifest. */
export const sourceReference = (
  input: Record<string, string>,
): Record<string, Json> => {
  const required = (key: string) => {
    const value = input[key]?.trim();
    if (!value || value.length > 4096) throw new Error("INVALID_REFERENCE");
    return value;
  };
  const names = (key: string, max: number) => {
    const values = required(key)
      .split(",")
      .map((value) => value.trim());
    if (
      values.some((value) => !value) ||
      values.length > max ||
      new Set(values).size !== values.length
    )
      throw new Error("INVALID_LIST");
    return values;
  };
  const kind = required("kind");
  if (kind === "raw") {
    const key = required("key");
    if (!/^[^/?#]+\/raw\/[^?#]+$/.test(key) || key.split("/").includes(".."))
      throw new Error("INVALID_KEY");
    return { kind, key };
  }
  const fields = names("fields", 32);
  if (kind === "pipeline")
    return {
      kind,
      fields,
      pipeline: required("pipeline"),
      step: required("step"),
      run: digest(required("run")),
    };
  const ids = names("ids", 64);
  if (kind === "instances")
    return {
      kind,
      fields,
      ids,
      installation: {
        capability_id: required("capability_id"),
        version: required("version"),
        revision: required("revision"),
        workspace_id: required("workspace_id"),
      },
    };
  const start = Number(required("start")),
    end = Number(required("end"));
  if (
    !["events", "history"].includes(kind) ||
    !Number.isSafeInteger(start) ||
    !Number.isSafeInteger(end) ||
    start >= end
  )
    throw new Error("INVALID_RANGE");
  return { kind, ids, fields, start_ms: start, end_ms: end };
};
