import { record, records, text } from "../../shared/records.ts";

/** Parse non-negative integer sizes and coordinates without coercion. */
export const partitionCount = (value: unknown): number => {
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

/** Reject malformed or non-finite numeric report fields. */
export const partitionNumber = (value: unknown): number => {
  if (typeof value !== "number" || !Number.isFinite(value))
    throw new Error("INVALID_VALUE");
  return value;
};
const series = (value: unknown): number[] => {
  if (!Array.isArray(value) || !value.length || value.length > 512)
    throw new Error("INVALID_SERIES");
  return value.map(partitionNumber);
};

const predictionSeries = (name: string, raw: Record<string, unknown>) => {
  const origin = partitionNumber(raw.origin);
  const step = partitionNumber(raw.step);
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
    probability: partitionNumber(q.probability),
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

/** Decode scalar, structured and forecast outputs under a single entry budget. */
export const partitionOutput = (value: unknown) => {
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
  const lower = partitionNumber(item.lower),
    upper = partitionNumber(item.upper),
    level = partitionNumber(item.level),
    samples = partitionCount(item.samples);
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

/** Keep the estimate and its statistical metadata together at every depth. */
export const partitionEstimate = (estimate: Record<string, unknown>) => ({
  ...partitionOutput(estimate.values),
  statistical: interval(estimate.statistical),
  signals: ["heterogeneity", "loss", "uncertainty"].flatMap((label) => {
    const score = estimate[label];
    return typeof score === "number" && Number.isFinite(score)
      ? [{ label, score }]
      : [];
  }),
});
