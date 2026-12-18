import { parseDecision } from "./decision.ts";
import { parseScenario } from "./scenario.ts";
import { resultTables } from "./result-tables.ts";
import { parseDiscovery } from "./discovery.ts";
import type { Json } from "./pipeline.ts";
import { parseObject, record, records, text } from "../../shared/records.ts";

import {
  partitionCount,
  partitionEstimate,
  partitionNumber,
  partitionOutput,
} from "./partition-estimates.ts";
export type { PredictionSeries } from "./partition-estimates.ts";

/** Preserve unknown extension parameters during incremental edits. */
export const settings = (value: Json | undefined): Record<string, Json> =>
  value && typeof value === "object" && !Array.isArray(value) ? value : {};

const partitionTree = (items: Record<string, unknown>[]) => {
  const depths = new Map<string, number>();
  const nodes = items.map((item, index) => {
    const key = text(item.key);
    const parent = item.parent === null ? null : text(item.parent);
    const depth = partitionCount(item.depth);
    const axis =
      item.axis_index == null ? null : partitionCount(item.axis_index);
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
      tables: resultTables(item.tables),
      size: partitionCount(item.size),
      axis,
      ...partitionEstimate(estimate),
    };
  });
  return { nodes, depths };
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
  const { nodes, depths } = partitionTree(items);
  const aggregate = partitionOutput(value.aggregate);
  const methods = record(value.methods);
  const scenario = parseScenario(value.scenario, depths);
  return {
    nodes,
    scenario,
    parent: value.parent_run == null ? "" : text(value.parent_run),
    decision: parseDecision(
      value,
      scenario?.optimization,
      scenario?.plan,
      depths,
    ),
    discovery: parseDiscovery(value.discovery, nodes),
    tables: resultTables(value.tables),
    observed:
      value.observed_ms == null ? null : partitionNumber(value.observed_ms),
    event: value.event_id == null ? null : text(value.event_id),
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

type Discovery = NonNullable<PartitionReport["discovery"]>;
type Occurrence = {
  report: PartitionReport;
  discovery: Discovery;
  finding: Discovery["findings"][number];
  status: string;
  date: Date;
};
type Group = { id: string; latest: Occurrence; events: Occurrence[] };

/** Preserve Gateway's scoped lifecycle. Missing groups are never negative observations. */
export const discoveryHistory = (
  rows: string[],
  pipeline: string,
  step: string,
) => {
  if (rows.length > 32) throw new Error("INVALID_HISTORY");
  const groups = new Map<string, Group>();
  const runs = new Set<string>();
  for (const raw of rows) {
    const report = parseReport(raw, pipeline, step);
    const discovery = report.discovery;
    const run = digest(report.run);
    if (
      !discovery ||
      !report.event ||
      report.observed === null ||
      !Number.isSafeInteger(report.observed) ||
      Math.abs(report.observed) > 8640000000000000 ||
      runs.has(run)
    )
      throw new Error("INVALID_OBSERVATION");
    runs.add(run);
    const date = new Date(report.observed);
    for (const finding of discovery.findings) {
      const transition = finding.transition;
      if (!transition) throw new Error("MISSING_TRANSITION");
      const id = transition.first + finding.key;
      const group = groups.get(id);
      if (
        (group?.latest.report.run ?? null) !== transition.previous ||
        (!group && transition.first !== run) ||
        transition.count !== (group?.events.length ?? 0) + 1
      )
        throw new Error("INVALID_HISTORY_LINK");
      const latest = {
        report,
        discovery,
        finding,
        status: transition.status,
        date,
      };
      const events = group?.events ?? [];
      events.push(latest);
      groups.set(id, { id, latest, events });
    }
  }
  return [...groups.values()].sort(
    (a, b) =>
      Number(b.latest.finding.active) - Number(a.latest.finding.active) ||
      b.latest.date.getTime() - a.latest.date.getTime(),
  );
};
