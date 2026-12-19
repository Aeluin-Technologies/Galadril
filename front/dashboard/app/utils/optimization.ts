import { record, records, text } from "../../shared/records.ts";

type Context = {
  observe: string[];
  variables: { name: string; bounds: { min: number; max: number } | null }[];
  levels: number[];
  horizon: number;
};
type Row = Record<string, unknown>;
const check = (condition: boolean) => {
  if (!condition) throw new Error("INVALID_OPTIMIZATION");
};
const name = (v: unknown) => {
  const s = text(v);
  check(/^[A-Za-z][A-Za-z0-9_]{0,62}$/.test(s));
  return s;
};
const number = (v: unknown) => {
  if (
    typeof v !== "number" ||
    !Number.isFinite(v) ||
    Math.abs(v) > Number.MAX_SAFE_INTEGER
  )
    throw new Error("INVALID_QUANTITY");
  return v;
};
const count = (v: unknown, max: number, min = 0) => {
  const n = number(v);
  check(Number.isInteger(n) && n >= min && n <= max);
  return n;
};
const shape = (input: unknown, keys: string[]) => {
  const row = record(input);
  check(Object.keys(row).every((k) => keys.includes(k)));
  return row;
};
const choice = (v: unknown, choices: string[]) => {
  const s = text(v);
  check(choices.includes(s));
  return s;
};
const optional = (v: unknown) => (v == null ? "" : String(number(v)));
const array = (v: unknown): unknown[] => {
  if (!Array.isArray(v)) throw new Error("INVALID_ARRAY");
  return v;
};
const entries = (v: unknown, max: number, min = 1) => {
  const rows = records(array(v));
  check(
    rows.length <= max &&
      rows.length >= min &&
      new Set(rows.map((r) => name(r.name))).size === rows.length,
  );
  return rows;
};
const key = (v: unknown) => {
  if (v == null) return "";
  const s = text(v);
  check(/^[a-f0-9]{32}$/.test(s));
  return s;
};
const test = (r: Row) => ({
  op: choice(r.op, ["le", "ge"]),
  threshold: String(number(r.threshold)),
});
const measure = (input: unknown, ctx: Context) => {
  const m = shape(input, [
      "metric",
      "level",
      "node",
      "tick",
      "aggregate",
      "statistic",
      "success",
    ]),
    metric = choice(m.metric, [...ctx.observe, "cost"]);
  const node = key(m.node),
    level = optional(m.level),
    tick = optional(m.tick);
  check(!level || (!node && ctx.levels.includes(count(m.level, 12))));
  if (tick) count(m.tick, ctx.horizon, 1);
  check(metric !== "cost" || (!level && !node && !tick));
  const statistic = choice(m.statistic ?? "mean", [
    "mean",
    "min",
    "max",
    "success",
  ]);
  check((statistic === "success") === (m.success != null));
  return {
    metric,
    node,
    level,
    tick,
    aggregate: choice(m.aggregate ?? "mean", ["mean", "min", "max"]),
    statistic,
    ...(m.success == null
      ? { op: "ge", threshold: "0" }
      : test(shape(m.success, ["op", "threshold"]))),
  };
};
const decision = (d: Row, ctx: Context) => {
  shape(d, [
    "name",
    "variable",
    "values",
    "costs",
    "at",
    "until",
    "node",
    "when",
  ]);
  const variable = name(d.variable),
    bounds = ctx.variables.find((v) => v.name === variable)?.bounds;
  const values = array(d.values).map(number),
    costs = array(d.costs ?? []).map(number);
  check(
    values.length >= 1 &&
      values.length <= 64 &&
      values.length === new Set(values).size &&
      !!bounds &&
      values.every((n) => n >= bounds.min && n <= bounds.max),
  );
  check(
    !costs.length ||
      (costs.length === values.length && costs.every((c) => c >= 0)),
  );
  const at = count(d.at ?? 1, ctx.horizon, 1),
    until = count(d.until ?? ctx.horizon, ctx.horizon, at);
  const when = shape(d.when, ["variable", "op", "threshold"]);
  return {
    name: name(d.name),
    variable,
    values: values.join(", "),
    costs: costs.join(", "),
    at: String(at),
    until: String(until),
    node: key(d.node),
    condition:
      d.when == null
        ? ""
        : choice(
            when.variable,
            ctx.variables.map((v) => v.name),
          ),
    ...(d.when == null ? { op: "ge", threshold: "0" } : test(when)),
  };
};
/** Hydrate an editable, bounded problem against the published simulator variables. */
export const problemDraft = (raw: unknown, ctx: Context) => {
  const p = shape(raw, [
    "version",
    "solver",
    "solver_version",
    "batch",
    "evaluations",
    "validation",
    "cost_limit",
    "decisions",
    "objectives",
    "constraints",
  ]);
  check(p.version === 1 && !ctx.observe.includes("cost"));
  const decisions = entries(p.decisions, 8).map((d) => decision(d, ctx));
  for (const [i, d] of decisions.entries())
    check(
      !decisions
        .slice(0, i)
        .some(
          (b) =>
            b.variable === d.variable &&
            (!b.node || !d.node || b.node === d.node) &&
            Number(b.at) <= Number(d.until) &&
            Number(d.at) <= Number(b.until),
        ),
    );
  check(space(decisions) <= 1e9);
  const objectives = entries(p.objectives, 4).map((o) => {
    shape(o, ["name", "direction", "weight", "target", "measure"]);
    const direction = choice(o.direction, ["min", "max"]),
      weight = number(o.weight ?? 1);
    check(weight > 0 && (o.target == null || direction === "min"));
    return {
      name: name(o.name),
      direction,
      weight: String(weight),
      target: optional(o.target),
      measure: measure(o.measure, ctx),
    };
  });
  const constraints = entries(p.constraints ?? [], 8, 0).map((c) => {
    shape(c, ["name", "op", "threshold", "measure"]);
    return { name: name(c.name), ...test(c), measure: measure(c.measure, ctx) };
  });
  const version = text(p.solver_version ?? "1");
  check(
    version.length > 0 &&
      version.length <= 64 &&
      number(p.cost_limit ?? 0) >= 0,
  );
  return {
    solver: name(p.solver ?? "enumerate"),
    solver_version: version,
    evaluations: String(count(p.evaluations ?? 16, 64, 1)),
    batch: String(count(p.batch ?? 4, 8, 1)),
    validation: String(count(p.validation ?? 0, 1024)),
    cost_limit: optional(p.cost_limit),
    decisions,
    objectives,
    constraints,
  };
};
export type ProblemDraft = ReturnType<typeof problemDraft>;
export type MeasureDraft = ProblemDraft["objectives"][number]["measure"];
const space = (items: { values: string }[]) =>
  items.reduce((size, d) => size * d.values.split(",").length, 1);
const decimal = (s: string) => {
  check(/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(s.trim()));
  return number(Number(s));
};
const encodeTest = (v: { op: string; threshold: string }) => ({
  op: v.op,
  threshold: decimal(v.threshold),
});
const encodeMeasure = (m: MeasureDraft) => ({
  metric: m.metric,
  aggregate: m.aggregate,
  statistic: m.statistic,
  ...(m.node ? { node: m.node } : {}),
  ...(m.level ? { level: decimal(m.level) } : {}),
  ...(m.tick ? { tick: decimal(m.tick) } : {}),
  ...(m.statistic === "success" ? { success: encodeTest(m) } : {}),
});
/** Commit only typed problem settings. They never form part of a replay control. */
export const encodeProblem = (draft: ProblemDraft, ctx: Context) => {
  const value = {
    version: 1,
    solver: draft.solver,
    solver_version: draft.solver_version,
    batch: decimal(draft.batch),
    evaluations: decimal(draft.evaluations),
    validation: decimal(draft.validation),
    ...(draft.cost_limit ? { cost_limit: decimal(draft.cost_limit) } : {}),
    decisions: draft.decisions.map((d) => ({
      name: d.name,
      variable: d.variable,
      values: d.values.split(",").map(decimal),
      costs: d.costs ? d.costs.split(",").map(decimal) : [],
      at: decimal(d.at),
      until: decimal(d.until),
      ...(d.node ? { node: d.node } : {}),
      ...(d.condition
        ? { when: { variable: d.condition, ...encodeTest(d) } }
        : {}),
    })),
    objectives: draft.objectives.map((o) => ({
      name: o.name,
      direction: o.direction,
      weight: decimal(o.weight),
      measure: encodeMeasure(o.measure),
      ...(o.target ? { target: decimal(o.target) } : {}),
    })),
    constraints: draft.constraints.map((c) => ({
      name: c.name,
      ...encodeTest(c),
      measure: encodeMeasure(c.measure),
    })),
  };
  problemDraft(value, ctx);
  return value;
};

const flag = (v: unknown) => {
  if (typeof v !== "boolean") throw new Error("INVALID_FLAG");
  return v;
};
const digest = (v: unknown) => {
  const s = text(v);
  check(/^[a-f0-9]{64}$/.test(s));
  return s;
};
const numbers = (v: unknown, expected?: { name: string }[]) => {
  const row = record(v);
  if (expected)
    check(
      expected.length === Object.keys(row).length &&
        expected.every((item) => Object.hasOwn(row, item.name)),
    );
  return Object.fromEntries(
    Object.entries(row).map(([k, value]) => [name(k), number(value)]),
  );
};
const coordinate = (r: Row, depths: ReadonlyMap<string, number>) => {
  const node = key(r.node),
    depth = count(r.depth, 12);
  check(!!node && depths.get(node) === depth);
  return { node, depth, metric: text(r.metric), value: number(r.value) };
};
/** Ensure evidence points at the authorized partition tree. */
export const opportunities = (
  raw: unknown,
  depths: ReadonlyMap<string, number>,
) =>
  records(array(raw ?? [])).map((r) => ({
    ...coordinate(r, depths),
    source: text(r.source),
    priority: number(r.priority),
    levers: array(r.levers).map(text),
  }));
const score = (
  r: Row,
  draft: ProblemDraft,
  depths: ReadonlyMap<string, number>,
) => {
  const success = numbers(r.success),
    uncertainty = numbers(r.uncertainty);
  check(
    Object.values(success).every((x) => x >= 0 && x <= 1) &&
      Object.values(uncertainty).every((x) => x >= 0),
  );
  return {
    utility: number(r.utility),
    cost: number(r.cost),
    feasible: flag(r.feasible),
    violations: array(r.violations).map(text),
    outcomes: records(array(r.outcomes)).map((o) => coordinate(o, depths)),
    objectives: numbers(r.objectives, draft.objectives),
    constraints: numbers(r.constraints, draft.constraints),
    success,
    uncertainty,
  };
};
const candidate = (
  c: Row,
  draft: ProblemDraft,
  depths: ReadonlyMap<string, number>,
  cardinality: number,
) => {
  const ordinal = count(c.ordinal, cardinality - 1);
  const values = numbers(c.values, draft.decisions);
  // Version 1 enumerates a Cartesian product with the last decision varying fastest.
  let index = ordinal;
  for (const decision of [...draft.decisions].reverse()) {
    const domain = decision.values.split(",").map(decimal);
    check(domain[index % domain.length] === values[decision.name]);
    index = Math.floor(index / domain.length);
  }
  return {
    ...score(c, draft, depths),
    id: name(c.id),
    ordinal,
    gain: number(c.gain),
    values,
  };
};
type Candidate = ReturnType<typeof candidate>;

const checkProjection = (
  rows: readonly Readonly<Row>[],
  ids: ReadonlyMap<string, Candidate>,
  frontier: ReadonlySet<string>,
  selected: string | null,
) => {
  check(
    rows.length === ids.size &&
      new Set(rows.map((row) => row.scenario)).size === rows.length,
  );
  for (const row of rows) {
    const c = ids.get(text(row.scenario));
    if (!c) throw new Error("UNKNOWN_CANDIDATE");
    check(
      c.ordinal === row.ordinal &&
        Object.entries(c.objectives).every(
          ([k, v]) => v === row["objective_" + k],
        ) &&
        Object.entries(c.values).every(([k, v]) => v === row["decision_" + k]),
    );
    check(
      c.utility === row.utility &&
        c.cost === row.cost &&
        row.selected === Number(selected === c.id) &&
        row.frontier === Number(frontier.has(c.id)) &&
        row.feasible === Number(c.feasible),
    );
  }
};

const searchRounds = (
  raw: unknown,
  ids: ReadonlyMap<string, Candidate>,
  cardinality: number,
  evaluated: number,
  batch: number,
) => {
  const ordinal = (n: unknown) => count(n, cardinality - 1);
  const admitted = new Set(Array.from(ids.values(), (c) => c.ordinal));
  check(admitted.size === ids.size);
  const seen = new Set<number>();
  const rounds = records(array(raw)).map((r) => {
    const start = count(r.start, 64);
    const ordinals = array(r.ordinals).map(ordinal);
    const rejected = array(r.rejected).map(ordinal);
    check(
      start === seen.size && ordinals.length > 0 && ordinals.length <= batch,
    );
    check(
      new Set(rejected).size === rejected.length &&
        rejected.every((item) => ordinals.includes(item)),
    );
    for (const item of ordinals) {
      check(!seen.has(item) && rejected.includes(item) !== admitted.has(item));
      seen.add(item);
    }
    const best = r.best == null ? null : name(r.best);
    if (best) {
      const leader = ids.get(best);
      check(!!leader?.feasible && seen.has(leader.ordinal));
    }
    return { start, ordinals, rejected, best };
  });
  check(
    seen.size === evaluated && [...admitted].every((item) => seen.has(item)),
  );
  return rounds;
};

const searchStatus = (
  exhaustive: boolean,
  stochastic: boolean,
  selected: string | null,
  objectives: number,
) => {
  if (!exhaustive || stochastic)
    return selected ? "approximate" : "indeterminate";
  if (!selected) return "infeasible";
  return objectives === 1 ? "optimal" : "pareto";
};

const validationEvidence = (
  r: Row,
  draft: ProblemDraft,
  depths: ReadonlyMap<string, number>,
  cardinality: number,
  evaluated: number,
  leader: Candidate | null,
) => {
  // Amarth reserves one disjoint 1024-draw block per checkpoint after search.
  const validationStart = count(r.validation_start, Number.MAX_SAFE_INTEGER);
  check(validationStart === 1024 * (1 + evaluated));
  if (!leader || !Number(draft.validation)) {
    check(r.validation == null && r.validation_baseline == null);
    return { validationStart, validation: null, validationBaseline: null };
  }
  const validation = candidate(
    record(r.validation),
    draft,
    depths,
    cardinality,
  );
  check(leader.id === validation.id && leader.ordinal === validation.ordinal);
  const validationBaseline = score(
    record(r.validation_baseline),
    draft,
    depths,
  );
  return { validationStart, validation, validationBaseline };
};

/** Bind the checkpoint, validation arm and projection to one authenticated search. */
export const parseSearch = (
  raw: unknown,
  draft: ProblemDraft | null,
  depths: ReadonlyMap<string, number>,
  rows: readonly Readonly<Row>[] = [],
) => {
  if (!draft) {
    check(raw == null && !rows.length);
    return null;
  }
  const r = record(raw),
    solver = record(r.solver);
  check(
    r.version === 1 &&
      solver.name === draft.solver &&
      solver.version === draft.solver_version,
  );
  const cardinality = count(r.cardinality, 1e9, 1),
    evaluated = count(r.evaluated, Math.min(cardinality, 64));
  check(cardinality === space(draft.decisions));
  const candidates = records(array(r.candidates)).map((c) =>
    candidate(c, draft, depths, cardinality),
  );
  const ids = new Map(candidates.map((c) => [c.id, c]));
  check(candidates.length === ids.size && candidates.length <= evaluated);
  const frontier = array(r.frontier).map(name);
  const boundary = new Set(frontier);
  check(
    boundary.size === frontier.length &&
      frontier.every((id) => !!ids.get(id)?.feasible),
  );
  const rounds = searchRounds(
    r.rounds,
    ids,
    cardinality,
    evaluated,
    Number(draft.batch),
  );
  const best = rounds.at(-1)?.best;
  const leader = best ? (ids.get(best) ?? null) : null;
  check(leader ? boundary.has(leader.id) : boundary.size === 0);
  const stochastic = flag(r.stochastic),
    exhaustive = flag(r.exhaustive);
  check(exhaustive === (evaluated === cardinality));
  check(!stochastic || Number(draft.validation) > 0);
  const evidence = validationEvidence(
    r,
    draft,
    depths,
    cardinality,
    evaluated,
    leader,
  );
  const selected = r.selected == null ? null : name(r.selected);
  check(
    selected ===
      (evidence.validation?.feasible === false ? null : (leader?.id ?? null)),
  );
  const status = searchStatus(
    exhaustive,
    stochastic,
    selected,
    draft.objectives.length,
  );
  check(r.status === status);
  checkProjection(rows, ids, boundary, selected);
  return {
    draft,
    ...evidence,
    problem: digest(r.problem),
    proof: digest(r.proof),
    solver: {
      name: draft.solver,
      version: draft.solver_version,
      requirements: array(solver.requirements).map(text),
      guarantees: array(solver.guarantees).map(text),
      capabilities: array(solver.capabilities).map(text),
      classes: array(solver.classes).map(text),
    },
    cardinality,
    evaluated,
    reused: count(r.reused, evaluated),
    work: count(r.work, 262144),
    rounds,
    selected,
    candidates,
    frontier,
    status,
    stochastic,
    exhaustive,
    baseline: score(record(r.baseline), draft, depths),
    opportunities: opportunities(r.opportunities, depths),
  };
};
export type Search = NonNullable<ReturnType<typeof parseSearch>>;
