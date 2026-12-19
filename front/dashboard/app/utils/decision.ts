import { record, records, text } from "../../shared/records.ts";
import { problemDraft, type Search } from "./optimization.ts";

const check = (condition: boolean) => {
  if (!condition) throw new Error("INVALID_DECISION_RECORD");
};
const numeric = (v: unknown) => {
  if (typeof v !== "number" || !Number.isFinite(v))
    throw new Error("INVALID_QUANTITY");
  return v;
};
const bounded = (v: unknown, max: number, min = 0) => {
  const n = numeric(v);
  check(Number.isSafeInteger(n) && n >= min && n <= max);
  return n;
};
const optional = (v: unknown) => (v == null ? null : numeric(v));
const probability = (v: unknown) => {
  const n = numeric(v);
  check(n >= 0 && n <= 1);
  return n;
};
const flag = (v: unknown) => {
  if (typeof v !== "boolean") throw new Error("INVALID_FLAG");
  return v;
};
const choice = (v: unknown, options: string[]) => {
  const s = text(v);
  check(options.includes(s));
  return s;
};
const list = (v: unknown, max = 256): unknown[] => {
  if (!Array.isArray(v) || v.length > max) throw new Error("INVALID_LIST");
  return v;
};
const names = (v: unknown) => list(v).map(text);
const items = (v: unknown, max = 256) => records(list(v, max));
const digest = (v: unknown) => {
  const s = text(v);
  check(/^[a-f0-9]{64}$/.test(s));
  return s;
};
/** Validate a complete, pinned causal study. Gateway alone resolves its signed digest. */
export const studyReference = (entity: string, run: string, graph: string) => {
  check(
    /^[A-Za-z0-9_-]{1,128}$/.test(entity) &&
      /^[A-Za-z][A-Za-z0-9_]{0,62}$/.test(graph),
  );
  return { entity, run: digest(run), graph };
};
const studyEvidence = (raw: unknown) => {
  if (raw == null) return null;
  const row = record(raw);
  return {
    ...studyReference(text(row.entity), text(row.run), text(row.graph)),
    digest: digest(row.digest),
  };
};
const arm = (v: unknown) => choice(v, ["chosen", "reference"]);
const protocol = (v: unknown, depths: ReadonlyMap<string, number>) => {
  const r = record(v);
  const nodes = list(r.nodes, 8).map(text);
  check(
    nodes.length > 0 &&
      new Set(nodes).size === nodes.length &&
      nodes.every((n) => depths.has(n)),
  );
  return {
    nodes,
    indicator: text(r.indicator),
    population: text(r.population),
    objective: choice(r.objective, ["min", "max"]),
    threshold: numeric(r.threshold),
    horizon: bounded(r.horizon_ms, 31536000000, 1),
    grace: bounded(r.grace_ms, 31536000000),
    design: choice(r.design, ["randomized", "observational"]),
    assumptions: names(r.assumptions),
    cost: numeric(r.cost_weight),
    method: text(r.method),
    version: text(r.method_version),
  };
};
const calibration = (raw: unknown) => {
  if (raw == null) return null;
  const r = record(raw);
  const lower = probability(r.lower),
    upper = probability(r.upper);
  check(lower <= upper);
  return {
    lower,
    upper,
    forecast: probability(r.forecast),
    frequency: probability(r.frequency),
    brier: probability(r.brier),
    drift: flag(r.miscalibrated),
  };
};
const proposal = (raw: unknown, nodes: string[]) => {
  if (raw == null) return null;
  const r = record(raw);
  check(r.version === 1);
  return {
    version: 1,
    method: text(r.method),
    method_version: text(r.method_version),
    rules: items(r.rules).map((row) => ({
      node: choice(row.node, nodes),
      context: text(row.context),
      effect: optional(row.effect),
      arm: arm(row.arm),
    })),
    corrections: items(r.corrections).map((row) => ({
      node: choice(row.node, nodes),
      arm: arm(row.arm),
      mean: numeric(row.mean),
      probability:
        row.probability == null ? null : probability(row.probability),
    })),
  };
};
const evaluate = (raw: unknown, nodes: string[]) => {
  if (raw == null) return null;
  const r = record(raw),
    method = record(r.method);
  const experiment = record(r.experiment);
  const stage = choice(r.stage, ["learning", "validation"]);
  const proposalData = proposal(r.proposal, nodes);
  check(stage === "learning" || !proposalData);
  return {
    stage,
    method: text(method.name),
    version: text(method.version),
    contract: [
      "capabilities",
      "requirements",
      "assumptions",
      "evaluation",
      "learning",
      "revision",
    ].map((key) => ({ key, values: names(method[key]) })),
    status: choice(r.status, ["estimated", "abstained"]),
    reasons: names(r.reasons),
    failures: names(r.failures),
    revisions: names(r.revisions),
    review: choice(r.review, [
      "pending",
      "abstained",
      "improved",
      "inconclusive",
      "degraded",
    ]),
    count: bounded(r.count, 128),
    missing: bounded(r.missing, 128),
    late: bounded(r.late, 128),
    effect: optional(r.effect),
    se: optional(r.se),
    voi: optional(r.voi),
    maeGain: optional(r.mae_gain),
    brierGain: optional(r.brier_gain),
    mechanismGain: optional(r.mechanism_gain),
    experiment:
      r.experiment == null
        ? null
        : {
            design: text(experiment.design),
            assumptions: names(experiment.assumptions),
            gaps: names(experiment.gaps),
            minimum: bounded(experiment.minimum_per_arm, 128, 1),
            propensity: probability(experiment.propensity),
          },
    proposal: proposalData,
    predictions: items(r.predictions).map((row) => ({
      node: choice(row.node, nodes),
      depth: bounded(row.depth, 12),
      arm: arm(row.arm),
      count: bounded(row.count, 128),
      mean: numeric(row.mean),
      forecast: numeric(row.forecast),
      bias: numeric(row.bias),
      mae: numeric(row.mae),
      rmse: numeric(row.rmse),
      frequency: probability(row.frequency),
      calibration: calibration(row.calibration),
    })),
    effects: items(r.effects).map((row) => ({
      node: choice(row.node, nodes),
      context: text(row.context),
      count: bounded(row.count, 128),
      chosen: numeric(row.chosen),
      reference: numeric(row.reference),
      effect: numeric(row.effect),
      se: numeric(row.se),
      gain: numeric(row.gain),
      preferred: arm(row.preferred),
    })),
    policies: items(r.policies).map((row) => ({
      name: text(row.name),
      value: numeric(row.value),
      gain: numeric(row.gain),
      se: numeric(row.se),
      regret: numeric(row.regret),
    })),
  };
};
export type Evaluation = NonNullable<ReturnType<typeof evaluate>>;

const timeline = (
  r: Record<string, unknown>,
  report: Record<string, unknown>,
) => {
  const history = items(r.history, 32).map((h) => ({
    kind: choice(h.kind, [
      "register",
      "approve",
      "execute",
      "observe",
      "freeze",
    ]),
    run: digest(h.run),
    request: text(h.request_id),
    at: bounded(h.at_ms, Number.MAX_SAFE_INTEGER),
    count: bounded(h.count, 128),
    source: choice(h.source, ["attested", "raw", "control"]),
    digest: digest(h.digest),
  }));
  let phase = "none";
  const visited = new Set<string>();
  const requests = new Set<string>();
  let previous = 0;
  for (const h of history) {
    check(h.at > previous && !visited.has(h.run) && !requests.has(h.request));
    visited.add(h.run);
    requests.add(h.request);
    previous = h.at;
    if (h.kind === "observe") {
      check(
        ["executed", "learning", "frozen"].includes(phase) &&
          h.count > 0 &&
          h.source !== "control",
      );
      phase = phase === "frozen" ? "evaluated" : "learning";
    } else {
      check(h.count === 0 && h.source === "control");
      const next = [
        ["none", "register", "registered"],
        ["registered", "approve", "approved"],
        ["approved", "execute", "executed"],
        ["learning", "freeze", "frozen"],
      ].find(([state, kind]) => phase === state && kind === h.kind)?.[2];
      if (!next) throw new Error("INVALID_TRANSITION");
      phase = next;
    }
  }
  check(phase === r.phase);
  const latest = history.at(-1);
  check(
    history.length === bounded(r.sequence, 32, 1) &&
      history[0]?.run === digest(r.origin) &&
      latest?.run === report.parent_run &&
      latest?.request === report.request_id &&
      latest?.at === report.observed_ms,
  );
  return history;
};

// Keep value/cost pairs together. A warm start may reorder a finite domain only.
const canonicalDomain = (draft: Search["draft"]) =>
  JSON.stringify({
    ...draft,
    decisions: draft.decisions.map(({ values, costs, ...policy }) => {
      const charges = costs ? costs.split(", ") : [];
      const choices = values
        .split(", ")
        .map((value, index) => ({ value: Number(value), cost: charges[index] }))
        .sort((a, b) => a.value - b.value);
      return { ...policy, choices };
    }),
  });

const cohortRows = (
  raw: unknown,
  plan: ReturnType<typeof protocol>,
  history: ReturnType<typeof timeline>,
) => {
  const source = items(raw, 128);
  const units = new Set<string>();
  let start = 0;
  let offset = 0;
  const samples = history.flatMap((h) => {
    if (h.kind === "execute" || h.kind === "freeze") start = h.at;
    const rows = source.slice(offset, offset + h.count);
    offset += h.count;
    return rows.map((row) => {
      const unit = text(row.unit);
      const at = bounded(row.at_ms, Number.MAX_SAFE_INTEGER);
      const late = flag(row.late);
      check(
        !units.has(unit) &&
          at > start &&
          at <= h.at &&
          at <= start + plan.horizon + plan.grace &&
          late === at > start + plan.horizon,
      );
      units.add(unit);
      return {
        unit,
        at,
        late,
        node: choice(row.node, plan.nodes),
        context: text(row.context),
        arm: arm(row.arm),
        value: optional(row.value),
        propensity: row.propensity == null ? null : probability(row.propensity),
      };
    });
  });
  check(offset === source.length);
  return samples;
};

/** Read the signed decision chain only within its matching optimization and partition tree. */
export const parseDecision = (
  report: Record<string, unknown>,
  search: Search | null | undefined,
  ctx: Parameters<typeof problemDraft>[1] | undefined,
  depths: ReadonlyMap<string, number>,
) => {
  if (report.decision == null) return null;
  const r = record(report.decision);
  if (!ctx || !search || r.version !== 1 || r.proof !== search.proof)
    throw new Error("INVALID_DECISION_ORIGIN");
  const history = timeline(r, report);
  const plan = protocol(r.protocol, depths);
  const phase = choice(r.phase, [
    "registered",
    "approved",
    "executed",
    "learning",
    "frozen",
    "evaluated",
  ]);
  const a = record(r.approved),
    x = record(r.execution);
  const approved =
    r.approved == null
      ? null
      : {
          candidate: choice(
            a.candidate,
            search.candidates
              .filter(
                (c) =>
                  c.feasible &&
                  (!search.stochastic || c.id === search.selected),
              )
              .map((c) => c.id),
          ),
          reason: text(a.reason),
        };
  const execution =
    r.execution == null
      ? null
      : { fraction: probability(x.fraction), receipt: text(x.receipt) };
  check(
    !!approved === (phase !== "registered") &&
      !!execution === !["registered", "approved"].includes(phase),
  );
  const evaluation = evaluate(r.evaluation, plan.nodes);
  const learning = evaluate(r.learning, plan.nodes);
  const revision = proposal(r.revision, plan.nodes);
  check(!!revision === ["frozen", "evaluated"].includes(phase));
  if (phase === "evaluated") check(evaluation?.stage === "validation");
  else if (phase === "learning") check(evaluation?.stage === "learning");
  else check(!evaluation);
  check(
    !!learning === !!revision && (!learning || learning.stage === "learning"),
  );
  check(!execution || execution.fraction > 0);
  check(ctx.observe.includes(plan.indicator));
  const samples = cohortRows(r.samples, plan, history);
  const forecasts = items(r.forecasts, 520).map((row) => ({
    node: choice(row.node, plan.nodes),
    depth: bounded(row.depth, 12),
    candidate: text(row.candidate),
    mean: numeric(row.mean),
    probability: row.probability == null ? null : probability(row.probability),
    cost: numeric(row.cost),
    origin: text(row.origin),
  }));

  check(forecasts.every((f) => depths.get(f.node) === f.depth));
  let suggested = "";
  if (r.proposal != null) {
    check(evaluation?.review === "improved" && phase === "evaluated");
    check(
      canonicalDomain(problemDraft(r.proposal, ctx)) ===
        canonicalDomain(search.draft),
    );
    suggested = JSON.stringify(r.proposal, null, 2);
  }
  return {
    proposal: suggested,
    study: studyEvidence(r.study),
    origin: digest(r.origin),
    proof: search.proof,
    phase,
    sequence: history.length,
    history,
    protocol: plan,
    approved,
    execution,
    samples,
    forecasts,
    evaluation,
    learning,
    revision,
  };
};
export type Decision = NonNullable<ReturnType<typeof parseDecision>>;
