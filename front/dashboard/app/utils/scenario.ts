import { problemDraft, parseSearch, opportunities } from "./optimization.ts";
import { record, records, text } from "../../shared/records.ts";
import { resultTables, type ResultRow } from "./result-tables.ts";

const valid = (condition: boolean) => {
  if (!condition) throw new Error("INVALID_SCENARIO");
};
const numeric = (value: unknown) => {
  if (
    typeof value !== "number" ||
    !Number.isFinite(value) ||
    Math.abs(value) > Number.MAX_SAFE_INTEGER
  )
    throw new Error("INVALID_NUMBER");
  return value;
};
const integer = (value: unknown, max: number, min = 1) => {
  const count = numeric(value);
  valid(Number.isSafeInteger(count) && count >= min && count <= max);
  return count;
};
const identifier = (value: unknown) => {
  const name = text(value);
  valid(/^[A-Za-z][A-Za-z0-9_]{0,62}$/.test(name));
  return name;
};
const items = (value: unknown, max: number) => {
  valid(Array.isArray(value) && value.length > 0 && value.length <= max);
  return records(value);
};
const names = (value: unknown) => {
  if (!Array.isArray(value)) throw new Error("INVALID_NAMES");
  return value.map(text);
};
const decimal = (value: string) => {
  valid(/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(value));
  return numeric(Number(value));
};

const changeDraft = (row: Record<string, unknown>, horizon: number) => {
  const when = record(row.when);
  return {
    variable: identifier(row.variable),
    value: String(numeric(row.value)),
    at: String(row.at == null ? 1 : integer(row.at, horizon)),
    until: String(row.until == null ? horizon : integer(row.until, horizon)),
    node: row.node == null ? "" : text(row.node),
    condition: row.when == null ? "" : identifier(when.variable),
    op: row.when == null ? "ge" : text(when.op),
    threshold: row.when == null ? "0" : String(numeric(when.threshold)),
  };
};
export type ScenarioVariant = {
  name: string;
  changes: ReturnType<typeof changeDraft>[];
};
const variable = (row: Record<string, unknown>) => {
  const name = identifier(row.name);
  valid(
    [row.value, row.field, row.metric].filter((item) => item != null).length ===
      1,
  );
  if (row.field != null) valid(/^[A-Za-z_]\w{0,127}$/.test(text(row.field)));
  if (row.metric != null)
    valid(/^[A-Za-z_][A-Za-z0-9_.]{0,255}$/.test(text(row.metric)));
  if (row.value != null) numeric(row.value);
  if (row.spread != null) valid(numeric(row.spread) >= 0);
  valid(row.mutable == null || typeof row.mutable === "boolean");
  const bounds = row.mutable
    ? { min: numeric(row.min), max: numeric(row.max) }
    : null;
  valid(!bounds || bounds.min <= bounds.max);
  if (bounds && row.value != null)
    valid(numeric(row.value) >= bounds.min && numeric(row.value) <= bounds.max);
  return { name, bounds, spread: row.spread == null ? 0 : numeric(row.spread) };
};
type Constraints = {
  horizon: number;
  variables: ReturnType<typeof variable>[];
  budget: number;
  replications: number;
  stages: unknown[];
  observe: string[];
};

const intervention = (
  plan: Constraints,
  change: ReturnType<typeof changeDraft>,
) => {
  const bounds = plan.variables.find((v) => v.name === change.variable)?.bounds;
  const value = decimal(change.value);
  valid(!!bounds && value >= bounds.min && value <= bounds.max);
  const at = integer(decimal(change.at), plan.horizon);
  const until = integer(decimal(change.until), plan.horizon, at);
  const { node, condition, op } = change;
  valid(!node || /^[a-f0-9]{32}$/.test(node));
  valid(
    !condition ||
      (plan.variables.some((v) => v.name === condition) &&
        ["le", "ge"].includes(op)),
  );
  return {
    variable: change.variable,
    value,
    at,
    until,
    ...(node ? { node } : {}),
    ...(condition
      ? {
          when: {
            variable: condition,
            op,
            threshold: decimal(change.threshold),
          },
        }
      : {}),
  };
};

/** Only the replacement interventions travel with a replay. The deployed plan stays authoritative. */
export const scenarioControl = (
  plan: Constraints,
  variants: ScenarioVariant[],
  scopes = 1,
  work = plan.stages.length,
) => {
  valid(variants.length >= 1 && variants.length <= 8);
  const trials = variants.reduce((count, variant) => {
    const controls = new Set(variant.changes.map((change) => change.variable))
      .size;
    return count + 1 + (controls > 1 ? controls : 0);
  }, 1);
  valid(
    trials * plan.replications * plan.horizon * work * scopes <= plan.budget,
  );
  valid(
    (variants.length + 1) * plan.horizon * plan.observe.length * scopes <= 512,
  );
  const seen = new Set(["reference"]);
  return {
    variants: variants.map((variant) => {
      const name = identifier(variant.name);
      valid(!seen.has(name));
      seen.add(name);
      valid(variant.changes.length >= 1 && variant.changes.length <= 16);
      const changes = variant.changes.map((change) =>
        intervention(plan, change),
      );
      for (const [index, entry] of changes.entries())
        valid(
          !changes
            .slice(0, index)
            .some(
              (other) =>
                other.variable === entry.variable &&
                (!entry.node || !other.node || entry.node === other.node) &&
                entry.at <= other.until &&
                other.at <= entry.until,
            ),
        );
      return { name, changes };
    }),
  };
};

const selectedLevels = (raw: unknown) => {
  if (raw === undefined) return [0];
  if (!Array.isArray(raw) || !raw.length || raw.length > 13)
    throw new Error("INVALID_LEVELS");
  const levels = raw.map((value: unknown) => integer(value, 12, 0));
  valid(levels.length === new Set(levels).size);
  return levels;
};
const targetCondition = (
  target: Record<string, unknown>,
  observe: string[],
) => {
  const variable = identifier(target.variable),
    op = text(target.op),
    threshold = numeric(target.threshold);
  valid(observe.includes(variable) && ["le", "ge"].includes(op));
  return { variable, op, threshold };
};

/** Validate editable plan constraints without interpreting implementation-specific options. */
export const parseScenarioPlan = (raw: unknown) => {
  const row = record(raw);
  valid(row.version === 1);
  const horizon = integer(row.horizon ?? 1, 96);
  const variables = items(row.variables, 32).map(variable);
  const known = new Set(variables.map((v) => v.name));
  valid(known.size === variables.length);
  const observe = names(row.observe);
  valid(
    new Set(observe).size === observe.length &&
      observe.length > 0 &&
      observe.length <= 8 &&
      observe.every((name) => known.has(name)),
  );
  const stages = items(row.stages, 12).map((stage) => {
    for (const ports of [stage.inputs, stage.outputs])
      valid(
        Object.keys(record(ports)).length > 0 &&
          Object.keys(record(ports)).length <= 32 &&
          Object.values(record(ports)).every((port) => known.has(text(port))),
      );
    const outputs = Object.values(record(stage.outputs));
    valid(new Set(outputs).size === outputs.length);
    valid(text(stage.version).length > 0 && text(stage.version).length <= 64);
    return {
      id: identifier(stage.id),
      method: identifier(stage.method),
      version: text(stage.version),
    };
  });
  valid(new Set(stages.map((stage) => stage.id)).size === stages.length);
  const levels = selectedLevels(row.levels);
  const target =
    row.target == null ? null : targetCondition(record(row.target), observe);
  const plan = {
    horizon,
    levels,
    target,
    variables,
    observe,
    stages,
    seed: integer(row.seed ?? 0, 2147483647, 0),
    budget: integer(row.budget ?? 8192, 262144),
    workers: integer(row.workers ?? 1, 8),
    replications: integer(row.replications ?? 1, 1024),
    variants: items(row.variants, 8).map((arm) => ({
      name: identifier(arm.name),
      changes: items(arm.changes, 16).map((entry) =>
        changeDraft(entry, horizon),
      ),
    })),
  };
  scenarioControl(plan, plan.variants);
  return {
    ...plan,
    optimization:
      row.optimization == null ? null : problemDraft(row.optimization, plan),
  };
};
export type ScenarioPlan = ReturnType<typeof parseScenarioPlan>;

const coordinates = (row: ResultRow) => ({
  node: text(row.node),
  metric: text(row.metric),
  scenario: text(row.scenario),
});
const quantiles = (row: ResultRow) => {
  const p05 = numeric(row.p05),
    p95 = numeric(row.p95);
  valid(p05 <= p95);
  return { ...coordinates(row), mean: numeric(row.mean), p05, p95 };
};
const probability = (value: unknown) => {
  const fraction = numeric(value);
  valid(fraction >= 0 && fraction <= 1);
  return fraction;
};

/** Reject mismatched coordinates before presenting effects or empirical frequencies. */
export const parseScenario = (
  raw: unknown,
  depths: ReadonlyMap<string, number>,
) => {
  if (raw == null) return null;
  const value = record(raw);
  const reference = text(value.reference);
  valid(value.version === 1 && /^[a-f0-9]{64}$/.test(reference));
  const plan = parseScenarioPlan(value.plan);
  const methods = records(value.methods).map((method) => ({
    name: text(method.name),
    work: integer(method.work ?? 1, 262144),
    version: text(method.version),
    semantics: text(method.semantics),
    assumptions: names(method.assumptions),
    uncertainty: names(method.uncertainty),
  }));
  const work =
    methods.reduce((cost, method) => cost + method.work, 0) ||
    plan.stages.length;
  const tables = resultTables(value.tables);
  const scenarios = new Set([
    "reference",
    ...plan.variants.map((item) => item.name),
  ]);
  const scopes = new Set<string>();
  const keys = new Map<string, string>();
  const rows = (key: string) => tables["scenario_" + key] ?? [];
  const outcomes = rows("outcomes").map((row) => {
    const result = quantiles(row);
    const key = JSON.stringify(coordinates(row));
    valid(
      scenarios.has(result.scenario) &&
        plan.observe.includes(result.metric) &&
        !keys.has(key),
    );
    keys.set(key, text(row.semantics));
    scopes.add(result.node);
    return {
      ...result,
      delta: numeric(row.delta),
      p50: numeric(row.p50),
      samples: integer(row.samples, 1024),
      semantics: text(row.semantics),
    };
  });
  valid(
    scopes.size > 0 &&
      plan.levels.every((level) =>
        [...scopes].some((node) => depths.get(node) === level),
      ) &&
      outcomes.length === scopes.size * scenarios.size * plan.observe.length,
  );
  const optimization = parseSearch(
    value.optimization,
    plan.optimization,
    depths,
    tables.scenario_solutions,
  );
  const proposal =
    value.proposal == null ? null : problemDraft(value.proposal, plan);
  for (const [tableName, table] of Object.entries(tables)) {
    if (tableName === "scenario_solutions") continue;
    for (const row of table)
      valid(
        keys.has(JSON.stringify(coordinates(row))) &&
          plan.levels.includes(numeric(row.depth)) &&
          depths.get(text(row.node)) === integer(row.depth, 12, 0),
      );
  }
  const trajectory = rows("trajectory").map((row) => ({
    ...quantiles(row),
    tick: integer(row.tick, plan.horizon),
  }));
  const distribution = rows("distribution").map((row) => ({
    ...coordinates(row),
    lower: numeric(row.lower),
    upper: numeric(row.upper),
    count: integer(row.count, 1024, 0),
  }));
  const risk = rows("risk").map((row) => {
    valid(keys.get(JSON.stringify(coordinates(row))) === "simulated");
    valid(
      !!plan.target &&
        row.metric === plan.target.variable &&
        row.op === plan.target.op &&
        row.threshold === plan.target.threshold,
    );
    valid(
      Math.abs(probability(row.probability) + probability(row.risk) - 1) <=
        Number.EPSILON,
    );
    return {
      ...coordinates(row),
      op: text(row.op),
      threshold: numeric(row.threshold),
      probability: probability(row.probability),
      risk: probability(row.risk),
    };
  });
  const sensitivity = rows("sensitivity").map((row) => ({
    ...coordinates(row),
    variable: identifier(row.variable),
    effect: numeric(row.effect),
  }));
  return {
    reference,
    plan,
    methods,
    optimization,
    proposal,
    opportunities:
      optimization?.opportunities ?? opportunities(value.opportunities, depths),
    work,
    scopes: [...scopes],
    tables,
    outcomes,
    trajectory,
    distribution,
    risk,
    sensitivity,
  };
};
export type ScenarioReport = NonNullable<ReturnType<typeof parseScenario>>;
