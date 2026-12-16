import { record, records, text } from "../../shared/records.ts";

const identifier = (input: unknown) => {
  const value = text(input);
  if (!/^[a-zA-Z_][a-zA-Z_0-9]{0,127}$/.test(value))
    throw new Error("INVALID_NAME");
  return value;
};
const finite = (value: unknown) => {
  if (typeof value !== "number" || !Number.isFinite(value))
    throw new Error("INVALID_NUMBER");
  return value;
};
const rate = (value: unknown) => {
  const n = finite(value);
  if (n < 0 || n > 1) throw new Error("INVALID_RATE");
  return n;
};
const axis = (value: Record<string, unknown>) => {
  const kind = text(value.kind);
  if (
    !["category", "relation", "time", "grid", "hierarchy", "h3"].includes(kind)
  )
    throw new Error("INVALID_AXIS");
  const sizes = ["resolution", "width", "stride"].flatMap((key) =>
    value[key] == null ? [] : [{ key, value: finite(value[key]) }],
  );
  return {
    kind,
    field: identifier(value.field),
    longitude: value.longitude == null ? null : identifier(value.longitude),
    sizes,
  };
};
const roles = (raw: unknown) => {
  const entries = Object.entries(record(raw ?? {}));
  if (entries.length > 32) throw new Error("INVALID_ROLES");
  return entries.map(([name, field]) => ({
    name: identifier(name),
    field: identifier(field),
  }));
};
const parameters = (raw: unknown) => {
  const entries = Object.entries(record(raw));
  if (entries.length > 16) throw new Error("INVALID_PARAMETERS");
  return entries.map(([name, value]) => {
    if (typeof value === "number")
      return { name: identifier(name), value: finite(value) };
    if (
      typeof value === "boolean" ||
      (typeof value === "string" &&
        value.length &&
        Array.from(value).length <= 128)
    )
      return { name: identifier(name), value };
    throw new Error("INVALID_PARAMETER");
  });
};
const evidence = (raw: unknown) => {
  const items = Object.entries(record(raw));
  if (!items.length || items.length > 16) throw new Error("INVALID_EVIDENCE");
  return items.map(([name, value]) => ({
    name: identifier(name),
    value: finite(value),
  }));
};

const transition = (row: Record<string, unknown>) => {
  if (row.status == null) return null;
  const status = text(row.status),
    first = text(row.first_run),
    previous = row.previous_run === null ? null : text(row.previous_run);
  const count = finite(row.observations);
  if (
    !["opened", "reevaluated", "resolved", "reopened", "inactive"].includes(
      status,
    ) ||
    !/^[a-f0-9]{64}$/.test(first) ||
    (previous !== null && !/^[a-f0-9]{64}$/.test(previous)) ||
    !Number.isSafeInteger(count) ||
    count < 1 ||
    count > 32
  )
    throw new Error("INVALID_TRANSITION");
  return { first, status, previous, count };
};
const finding = (value: Record<string, unknown>) => {
  const kind = text(value.kind),
    key = text(value.key);
  const test = kind === "test",
    prediction = kind === "prediction";
  if (
    !["observation", "score", "test", "prediction", "hypothesis"].includes(
      kind,
    ) ||
    !/^[a-f0-9]{32}$/.test(key) ||
    typeof value.active !== "boolean" ||
    test !== (value.p_value != null) ||
    test !== (value.adjusted_p != null) ||
    prediction !== (value.probability != null)
  )
    throw new Error("INVALID_FINDING");
  return {
    key,
    kind,
    active: value.active,
    node: text(value.node),
    phenomenon: text(value.phenomenon),
    value: finite(value.value),
    threshold: finite(value.threshold),
    evidence: evidence(value.evidence),
    p: test ? rate(value.p_value) : null,
    adjusted: test ? rate(value.adjusted_p) : null,
    probability: prediction ? rate(value.probability) : null,
  };
};

type Coordinate = {
  key: string;
  parent: string | null;
  axis: number | null;
  label: string;
  size: number;
  depth: number;
};

/** Interpret findings only within the returned tree and selected axes. */
export const parseDiscovery = (raw: unknown, nodes: Coordinate[]) => {
  if (raw == null) return null;
  const value = record(raw),
    axes = records(value.axes);
  const family = finite(value.family_size),
    alpha = rate(value.alpha);
  if (
    !axes.length ||
    axes.length > 12 ||
    !Number.isSafeInteger(family) ||
    family < 0 ||
    family > 4096 ||
    alpha === 0 ||
    alpha === 1 ||
    typeof value.truncated !== "boolean" ||
    !Array.isArray(value.findings) ||
    value.findings.length > Math.min(family, 512)
  )
    throw new Error("INVALID_DISCOVERY");
  const dimensions = axes.map(axis);
  const paths = new Map<string, string[]>();
  const points = new Map(nodes.map((node) => [node.key, node]));
  for (const node of nodes) {
    const parent = node.parent === null ? [] : paths.get(node.parent);
    const dimension = node.axis === null ? undefined : dimensions[node.axis];
    if (!parent || (node.parent !== null && !dimension))
      throw new Error("INVALID_PATH");
    paths.set(
      node.key,
      dimension && node.axis !== null
        ? [
            ...parent,
            String(node.axis + 1) +
              " · " +
              dimension.field +
              " = " +
              node.label,
          ]
        : [],
    );
  }
  const seen = new Set<string>();
  const findings = records(value.findings).map((row) => {
    const item = finding(row);
    const scope = paths.get(item.node),
      point = points.get(item.node);
    if (!point || !scope || seen.has(item.key))
      throw new Error("INVALID_SCOPE");
    seen.add(item.key);
    return { ...item, scope, point, transition: transition(row) };
  });
  return {
    series: identifier(value.series),
    parameters: parameters(value.parameters),
    roles: roles(value.feature_roles),
    method: text(value.method),
    evaluation: text(value.evaluation),
    assumptions: text(value.assumptions),
    alpha,
    family,
    truncated: value.truncated,
    axes: dimensions,
    findings,
  };
};
