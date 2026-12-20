/** Keeps the authored graph distinct from Registry's immutable execution graph. */
export type Json =
  string | number | boolean | null | Json[] | { [key: string]: Json };
export type StepKind =
  | "source"
  | "inference"
  | "resolve"
  | "sink"
  | "causal"
  | "dbt"
  | "algorithm"
  | "route"
  | "pipeline"
  | "forward"
  | "filter";
export type RoutingKind = "regex" | "slm" | "metadata" | "conditions";
export interface PipelineReference {
  pipeline_id: string;
  revision_id: string;
  input_source: string;
}
interface LogicalModel {
  slot: string;
  capability:
    | "generation"
    | "embedding"
    | "reranking"
    | "vision"
    | "ocr"
    | "transcription"
    | "forecast"
    | "scientific";
}
interface IngestionContract {
  destination: string;
  ontology_id: string;
  symbol_key: string;
  max_bytes: number;
  formats: { media_type: string; extensions: string[] }[];
  metadata?: string[];
  effects?: string[];
  model_requirements?: LogicalModel[];
}
interface IngestionFields {
  ingestion?: IngestionContract;
  ingestion_block?: string;
  secondary_ingestion?: { match_pattern: string; contract: IngestionContract };
}
export interface NodeConfig extends IngestionFields {
  ontology_required?: boolean;
  connector?: string;
  topic?: string;
  match_pattern?: string;
  schema_path?: string;
  parser?: string;
  source_kind?: string;
  group_id?: string;
  content_types?: string[];
  model?: string;
  model_requirement?: LogicalModel;
  artifact_path?: string;
  capability_id?: string;
  capability_version?: string;
  routing?: RoutingKind;
  branch_labels?: string[];
  pipeline_ref?: PipelineReference;
  params?: Record<string, Json>;
}
export interface GraphNode {
  position?: { x: number; y: number };
  id: string;
  data: { stepType: string; config: NodeConfig; title?: string };
}
export interface GraphEdge {
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
}
export const sourceKeys = new Set([
  "id",
  "capability_id",
  "capability_version",
  "topic",
  "match_pattern",
  "schema_path",
  "parser",
  "source_kind",
  "group_id",
  "content_types",
  "ingestion",
  "ingestion_block",
  "secondary_ingestion",
]);
export interface SourceDefinition extends IngestionFields {
  capability_id?: string;
  capability_version?: string;
  id: string;
  topic: string;
  match_pattern: string;
  schema_path: string;
  parser?: string;
  source_kind?: string;
  group_id?: string;
  content_types?: string[];
}
export interface StepDefinition {
  ontology_required?: boolean;
  connector?: string;
  step: string;
  type: string;
  input_from: string[];
  model?: string;
  model_requirement?: LogicalModel;
  capability_id?: string;
  capability_version?: string;
  artifact_path?: string;
  routing?: RoutingKind;
  pipeline_ref?: PipelineReference;
  params?: Record<string, Json>;
  branches?: Record<string, string[]>;
}
export interface Definition {
  name: string;
  version?: number;
  sources: SourceDefinition[];
  pipeline: StepDefinition[];
  editor?: {
    positions: Record<string, { x: number; y: number }>;
    labels?: Record<string, string>;
  };
}
export interface PipelineArtifact {
  pipeline_id: string;
  name: string;
  head_revision_id: string;
  published_revision_id: string | null;
  definition: Definition;
  lifecycle?: "draft" | "approved" | "published" | "deployed";
  authoring?: AuthoringState;
  branch_names?: string[];
}
export interface AuthoringState {
  branches: Record<
    string,
    {
      definition: Definition;
      base_definition: Definition;
      base_revision_id: string;
      parent_branch?: string;
      author_id: string;
      updated_at_ms: number;
    }
  >;
  proposals: Record<
    string,
    {
      source_branch: string;
      source_hash: string;
      target_hash: string;
      author_id: string;
      created_at_ms: number;
    }
  >;
  approval: {
    definition_hash: string;
    author_id: string;
    reviewed_at_ms: number;
  } | null;
  release: {
    definition_hash: string;
    revision_id: string;
    author_id: string;
    published_at_ms: number;
  } | null;
}
export type AuthoringCommand =
  | { operation: "delete_branch"; branch: string }
  | { operation: "save_draft"; branch: string }
  | { operation: "create_branch"; branch: string; from_branch: string }
  | { operation: "propose_merge"; source_branch: string }
  | {
      operation: "merge";
      proposal_id: string;
      resolutions: Record<string, "target" | "source">;
    }
  | { operation: "approve" | "publish" | "deploy" };
export type PipelineSummary = Omit<PipelineArtifact, "definition">;

export interface CapabilityLabel {
  id: string;
  pluginVersion: string;
  name: string;
}
export interface StoredGraph {
  nodes: Array<
    GraphNode & {
      type: "custom";
      position: { x: number; y: number };
      data: { stepType: StepKind; config: NodeConfig; title?: string };
    }
  >;
  edges: Array<GraphEdge & { id: string }>;
}

const pluginSourceParameters = (
  source: Record<string, unknown>,
): Record<string, Json> => {
  const parameters: [string, Json][] = [];
  for (const [key, value] of Object.entries(source)) {
    if (sourceKeys.has(key)) continue;
    if (!json(value)) throw new Error("PIPELINE_UNAVAILABLE");
    parameters.push([key, value]);
  }
  return Object.fromEntries(parameters);
};

/** Reconstruct authored fan-out and labeled routes without expanding linked pipelines. */
export function graphFromDefinition(
  value: unknown,
  capabilities: readonly CapabilityLabel[] = [],
): StoredGraph {
  const labels = new Map<string, string>();
  for (const item of capabilities) {
    labels.set(`${item.id}@${item.pluginVersion}`, item.name);
    labels.set(`${item.id}@`, item.name);
  }
  const title = (config: NodeConfig) =>
    config.capability_id
      ? (labels.get(
          `${config.capability_id}@${config.capability_version ?? ""}`,
        ) ?? config.capability_id)
      : undefined;
  const definition = parseDefinition(value);
  const nodes: StoredGraph["nodes"] = definition.sources.map(
    ({ id, ...config }, index) => ({
      id,
      type: "custom",
      position: { x: 40, y: 80 + index * 180 },
      data: {
        stepType: "source",
        config: copyConfig({
          ...config,
          params: pluginSourceParameters(config),
        }),
        title: definition.editor?.labels?.[id] ?? title(config),
      },
    }),
  );
  const edges: StoredGraph["edges"] = [];
  for (const [index, step] of definition.pipeline.entries()) {
    const kind = step.type;
    if (
      kind !== "inference" &&
      kind !== "resolve" &&
      kind !== "sink" &&
      kind !== "causal" &&
      kind !== "dbt" &&
      kind !== "algorithm" &&
      kind !== "route" &&
      kind !== "pipeline" &&
      kind !== "forward" &&
      kind !== "filter"
    )
      throw new Error("unsupported");
    const { step: id, type: _type, input_from, branches, ...config } = step;
    nodes.push({
      id,
      type: "custom",
      position: {
        x: 360 + Math.floor(index / 3) * 320,
        y: 80 + (index % 3) * 180,
      },
      data: {
        stepType: kind,
        title: definition.editor?.labels?.[id] ?? title(config),
        config: copyConfig({
          ...config,
          ...(branches ? { branch_labels: Object.keys(branches) } : {}),
        }),
      },
    });
    for (const source of input_from) {
      const parent = definition.pipeline.find(
        (candidate) => candidate.step === source,
      );
      const labels: Array<string | undefined> =
        parent?.type === "route"
          ? Object.entries(parent.branches ?? {})
              .filter(([, targets]) => targets.includes(id))
              .map(([label]) => label)
          : [undefined];
      if (!labels.length) labels.push(undefined);
      for (const label of labels)
        edges.push({
          id: `stored-${edges.length}`,
          source,
          target: id,
          sourceHandle: label,
        });
    }
  }
  if (new Set(nodes.map((node) => node.id)).size !== nodes.length)
    throw new Error("duplicate");
  for (const node of nodes) {
    const saved = definition.editor?.positions[node.id];
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y))
      node.position = { x: saved.x, y: saved.y };
  }
  return { nodes, edges };
}

function copyJson(value: Json): Json {
  if (Array.isArray(value)) return value.map(copyJson);
  if (value !== null && typeof value === "object")
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, copyJson(item)]),
    );
  return value;
}

const copyIngestion = (contract: IngestionContract): IngestionContract => ({
  ...contract,
  formats: contract.formats.map((format) => ({
    ...format,
    extensions: [...format.extensions],
  })),
  ...(contract.metadata ? { metadata: [...contract.metadata] } : {}),
  ...(contract.effects ? { effects: [...contract.effects] } : {}),
  ...(contract.model_requirements
    ? {
        model_requirements: contract.model_requirements.map((item) => ({
          ...item,
        })),
      }
    : {}),
});

/** Reads reactive values into plain data before history or draft ownership changes. */
export function copyConfig(config: NodeConfig): NodeConfig {
  return {
    ...config,
    ingestion: config.ingestion && copyIngestion(config.ingestion),
    secondary_ingestion: config.secondary_ingestion && {
      ...config.secondary_ingestion,
      contract: copyIngestion(config.secondary_ingestion.contract),
    },
    params:
      config.params &&
      Object.fromEntries(
        Object.entries(config.params).map(([key, value]) => [
          key,
          copyJson(value),
        ]),
      ),
    model_requirement: config.model_requirement && {
      ...config.model_requirement,
    },
    pipeline_ref: config.pipeline_ref && { ...config.pipeline_ref },
    branch_labels: config.branch_labels && [...config.branch_labels],
    content_types: config.content_types && [...config.content_types],
  };
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
/** Validate the bounded JSON parameter tree used by native blocks. */
export function json(value: unknown, depth = 0): value is Json {
  if (depth > 32) return false;
  if (value === null || typeof value === "string" || typeof value === "boolean")
    return true;
  if (typeof value === "number") return Number.isFinite(value);
  return Array.isArray(value)
    ? value.every((item) => json(item, depth + 1))
    : record(value) &&
        Object.values(value).every((item) => json(item, depth + 1));
}

/** GraphQL's native JSON scalar uses an explicit JSON string representation. */
export function parseDefinition(value: unknown): Definition {
  const decoded: unknown =
    typeof value === "string" ? JSON.parse(value) : value;
  if (!isDefinition(decoded)) throw new Error("PIPELINE_UNAVAILABLE");
  return decoded;
}

const validLogicalParams = (params: Record<string, unknown>) => {
  if (
    !Object.keys(params).every((key) =>
      ["trigger", "cron", "retry_policy", "gol_transfer_symbol_key"].includes(
        key,
      ),
    )
  )
    return false;
  if (
    params.cron != null ||
    (params.trigger !== undefined &&
      params.trigger !== "manual" &&
      params.trigger !== "on_demand")
  )
    return false;
  const policy = params.retry_policy;
  return (
    policy === undefined ||
    (record(policy) &&
      Object.entries(policy).every(([key, value]) =>
        key === "max_retries"
          ? value === 0
          : key === "delay_seconds" &&
            typeof value === "number" &&
            Number.isFinite(value) &&
            value >= 0,
      ))
  );
};
const validLogicalModel = (requirement: unknown): requirement is LogicalModel =>
  record(requirement) &&
  Object.keys(requirement).length === 2 &&
  typeof requirement.slot === "string" &&
  /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/.test(requirement.slot) &&
  typeof requirement.capability === "string" &&
  [
    "generation",
    "embedding",
    "reranking",
    "vision",
    "ocr",
    "transcription",
    "forecast",
    "scientific",
  ].includes(requirement.capability);
const strings = (value: unknown) =>
  Array.isArray(value) && value.every((item) => typeof item === "string");
const validIngestion = (value: unknown): value is IngestionContract =>
  record(value) &&
  typeof value.destination === "string" &&
  typeof value.ontology_id === "string" &&
  typeof value.symbol_key === "string" &&
  typeof value.max_bytes === "number" &&
  Number.isSafeInteger(value.max_bytes) &&
  Array.isArray(value.formats) &&
  value.formats.every(
    (format: unknown) =>
      record(format) &&
      typeof format.media_type === "string" &&
      strings(format.extensions),
  ) &&
  (value.metadata === undefined || strings(value.metadata)) &&
  (value.effects === undefined || strings(value.effects)) &&
  (value.model_requirements === undefined ||
    (Array.isArray(value.model_requirements) &&
      value.model_requirements.every(validLogicalModel)));
const validIngestionFields = (
  value: Record<string, unknown>,
): value is Record<string, unknown> & IngestionFields => {
  const secondary = value.secondary_ingestion;
  return (
    (value.ingestion === undefined || validIngestion(value.ingestion)) &&
    (value.ingestion_block === undefined ||
      typeof value.ingestion_block === "string") &&
    (secondary === undefined ||
      (record(secondary) &&
        typeof secondary.match_pattern === "string" &&
        validIngestion(secondary.contract)))
  );
};

/** Keep host-owned ingestion fields separate from mutable plugin parameters. */
export const ingestionFields = (
  value: Record<string, unknown>,
): IngestionFields => {
  if (!validIngestionFields(value)) throw new Error("PIPELINE_UNAVAILABLE");
  return {
    ingestion: value.ingestion,
    ingestion_block: value.ingestion_block,
    secondary_ingestion: value.secondary_ingestion,
  };
};

const validLogicalStep = (step: Record<string, unknown>) => {
  const requirement = step.model_requirement;
  const params = step.params;
  return (
    step.type === "inference" &&
    step.ontology_required === true &&
    [
      "model",
      "artifact_path",
      "capability_id",
      "capability_version",
      "capability_binding",
      "endpoint",
      "provider",
      "credential",
      "api_key",
    ].every((key) => step[key] == null) &&
    validLogicalModel(requirement) &&
    record(params) &&
    validLogicalParams(params) &&
    typeof params.gol_transfer_symbol_key === "string" &&
    params.gol_transfer_symbol_key.trim().length > 0 &&
    params.gol_transfer_symbol_key.length <= 1024
  );
};

function isDefinition(value: unknown): value is Definition {
  if (
    !record(value) ||
    typeof value.name !== "string" ||
    !Array.isArray(value.sources) ||
    !Array.isArray(value.pipeline)
  )
    return false;
  return (
    value.sources.every(
      (source) =>
        record(source) &&
        validIngestionFields(source) &&
        ["id", "topic", "match_pattern", "schema_path"].every(
          (key) => typeof source[key] === "string",
        ),
    ) &&
    value.pipeline.every((step) => {
      if (
        !record(step) ||
        typeof step.step !== "string" ||
        typeof step.type !== "string" ||
        !Array.isArray(step.input_from) ||
        !step.input_from.every((input) => typeof input === "string")
      )
        return false;
      if (
        step.params !== undefined &&
        (!record(step.params) || !json(step.params))
      )
        return false;
      if (step.model_requirement != null && !validLogicalStep(step))
        return false;
      const reference = step.pipeline_ref;
      if (
        reference !== undefined &&
        reference !== null &&
        (!record(reference) ||
          !["pipeline_id", "revision_id", "input_source"].every(
            (key) => typeof reference[key] === "string",
          ))
      )
        return false;
      return [
        "model",
        "connector",
        "capability_id",
        "capability_version",
        "artifact_path",
      ].every(
        (key) =>
          step[key] === undefined ||
          step[key] === null ||
          typeof step[key] === "string",
      );
    })
  );
}

export function branchLabels(config: NodeConfig): string[] {
  return (
    config.branch_labels ?? [
      String(config.params?.match_branch ?? "match"),
      String(config.params?.default_branch ?? "other"),
    ]
  );
}

/** Rejects invalid links immediately; full expanded limits remain server-owned. */
export function isScheduled(config: NodeConfig): boolean {
  return (
    config.params?.trigger === "cron" || config.params?.trigger === "on_demand"
  );
}

export function validateConnections(
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
): void {
  if (nodes.length > 256) throw new Error("blocks");
  if (nodes.filter((node) => node.data.stepType === "pipeline").length > 3)
    throw new Error("transfers");
  const byId = new Map(nodes.map((node) => [node.id, node]));
  if (byId.size !== nodes.length) throw new Error("duplicate");
  const indegree = new Map(nodes.map((node) => [node.id, 0]));
  const children = new Map<string, string[]>();
  const incoming = new Map<string, Set<string>>();
  const seen = new Set<string>();
  for (const edge of edges) {
    const source = byId.get(edge.source),
      target = byId.get(edge.target);
    if (
      !source ||
      !target ||
      source.data.stepType === "pipeline" ||
      target.data.stepType === "source" ||
      isScheduled(target.data.config)
    )
      throw new Error("connection");
    if (
      (edge.targetHandle && edge.targetHandle !== "record") ||
      (source.data.stepType !== "route" &&
        edge.sourceHandle &&
        edge.sourceHandle !== "record")
    )
      throw new Error("connection");
    const key = JSON.stringify([
      edge.source,
      edge.target,
      edge.sourceHandle ?? "",
    ]);
    if (seen.has(key)) throw new Error("duplicate");
    seen.add(key);
    if (
      source.data.stepType === "route" &&
      !branchLabels(source.data.config).includes(edge.sourceHandle ?? "")
    )
      throw new Error("branch");
    const parents = incoming.get(edge.target) ?? new Set<string>();
    parents.add(edge.source);
    incoming.set(edge.target, parents);
    if (
      parents.size > 1 &&
      !(
        target.data.stepType === "forward" &&
        target.data.config.params?.merge === "union"
      )
    )
      throw new Error("join");
    indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1);
    const next = children.get(edge.source) ?? [];
    next.push(edge.target);
    children.set(edge.source, next);
  }
  const ready = [...indegree]
    .filter(([, count]) => count === 0)
    .map(([id]) => id);
  let visited = 0;
  for (let index = 0; index < ready.length; index++) {
    const id = ready[index];
    if (!id) continue;
    visited++;
    for (const child of children.get(id) ?? []) {
      const count = (indegree.get(child) ?? 0) - 1;
      indegree.set(child, count);
      if (count === 0) ready.push(child);
    }
  }
  if (visited !== nodes.length) throw new Error("cycle");
}

export function definitionFromGraph(
  name: string,
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
  draft = false,
): Definition {
  if (!draft) validateConnections(nodes, edges);
  if (!draft && !name.trim()) throw new Error("name");
  const sources: SourceDefinition[] = [];
  const pipeline: StepDefinition[] = [];
  for (const node of nodes) {
    const config = node.data.config;
    if (node.data.stepType === "source") {
      sources.push({
        ...config.params,
        id: node.id,
        capability_id: config.capability_id,
        capability_version: config.capability_version,
        topic: config.topic ?? "raw",
        match_pattern: config.match_pattern ?? ".*",
        schema_path: config.schema_path ?? "schemas/avro/text.avsc",
        parser: config.parser,
        source_kind: config.source_kind,
        group_id: config.group_id,
        content_types: config.content_types,
        ingestion: config.ingestion,
        ingestion_block: config.ingestion_block,
        secondary_ingestion: config.secondary_ingestion,
      });
      continue;
    }
    const inputs = [
      ...new Set(
        edges
          .filter((edge) => edge.target === node.id)
          .map((edge) => edge.source),
      ),
    ];
    if (
      !draft &&
      inputs.length !== 1 &&
      !(
        node.data.stepType === "forward" &&
        config.params?.merge === "union" &&
        inputs.length > 0
      ) &&
      config.params?.trigger !== "cron" &&
      config.params?.trigger !== "on_demand"
    )
      throw new Error("input");
    const step: StepDefinition = {
      ontology_required: config.ontology_required,
      step: node.id,
      type: node.data.stepType,
      input_from: inputs,
      model: config.model,
      model_requirement: config.model_requirement,
      capability_id: config.capability_id,
      capability_version: config.capability_version,
      artifact_path: config.artifact_path,
      routing: config.routing,
      pipeline_ref: config.pipeline_ref,
      params: config.params ?? {},
    };
    if (step.type === "sink" && !step.capability_id) {
      const parent = nodes.find((candidate) => candidate.id === inputs[0]);
      if (
        parent?.data.config.params?.scenario &&
        partitionEventTarget(parent, node)
      ) {
        step.ontology_required = true;
        step.connector = config.connector ?? "postgres";
      }
    }
    if (step.type === "route") {
      step.branches = Object.fromEntries(
        branchLabels(config).map((label) => {
          const targets = edges
            .filter(
              (edge) => edge.source === node.id && edge.sourceHandle === label,
            )
            .map((edge) => edge.target);
          if (!draft && (!label.trim() || !targets.length))
            throw new Error("branch");
          return [label, targets];
        }),
      );
    }
    if (!draft && step.type === "pipeline" && !step.pipeline_ref)
      throw new Error("reference");
    pipeline.push(step);
  }
  if (
    !draft &&
    !sources.length &&
    !nodes.some((node) => isScheduled(node.data.config))
  )
    throw new Error("source");
  return {
    name: name.trim(),
    version: 1,
    sources,
    pipeline,
    editor: {
      labels: Object.fromEntries(
        nodes
          .filter((node) => node.data.title)
          .map((node) => [node.id, node.data.title ?? ""]),
      ),
      positions: Object.fromEntries(
        nodes
          .filter((node) => node.position)
          .map((node) => [
            node.id,
            { x: node.position?.x ?? 0, y: node.position?.y ?? 0 },
          ]),
      ),
    },
  };
}

/** Drafts preserve unfinished work; execution checks belong to validation and review. */
export function draftFromGraph(
  name: string,
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
): Definition {
  return definitionFromGraph(name, nodes, edges, true);
}

export interface PipelineDiagnostic {
  code:
    | "source"
    | "input"
    | "model"
    | "field"
    | "branch"
    | "cycle"
    | "connection"
    | "duplicate"
    | "join"
    | "blocks"
    | "transfers"
    | "reference"
    | "backend";
  nodeId?: string;
  field?: string;
  edgeIndex?: number;
}

/** A streaming investigation still needs its own durable report output. */
export const canInvestigate = (
  transfer: Json | undefined,
  children: readonly GraphNode[],
) => {
  if (typeof transfer !== "string" || !transfer.trim()) return false;
  let sink = false,
    consumer = false;
  for (const {
    data: { stepType, config },
  } of children) {
    const trigger = config.params?.trigger;
    if (trigger !== undefined && trigger !== "manual") continue;
    if (stepType !== "sink") consumer = true;
    else if (
      !config.capability_id &&
      config.ontology_required &&
      config.params?.gol_event_symbol_key === transfer
    )
      sink = true;
  }
  return sink && consumer;
};

/** Derive the ESKG event type from the direct upstream partition transfer. */
export const partitionEventTarget = (
  source: GraphNode | undefined,
  target: GraphNode,
) => {
  const selector = source?.data.config.params?.gol_transfer_symbol_key;
  if (
    target.data.stepType === "sink" &&
    !target.data.config.capability_id &&
    source?.data.stepType === "inference" &&
    source.data.config.params?.partition &&
    typeof selector === "string" &&
    selector.trim()
  )
    return selector;
  return undefined;
};

/** One bounded traversal keeps diagnostics out of render-time graph walks. */
export function diagnoseGraph(
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
): PipelineDiagnostic[] {
  const issues: PipelineDiagnostic[] = [];
  if (
    !nodes.some(
      (node) =>
        node.data.stepType === "source" || isScheduled(node.data.config),
    )
  )
    issues.push({ code: "source" });
  const parents = new Map(edges.map((edge) => [edge.target, edge.source]));
  const byId = new Map(nodes.map((node) => [node.id, node]));
  for (const node of nodes) {
    const { stepType: kind, config } = node.data;
    if (kind !== "source" && !parents.has(node.id) && !isScheduled(config))
      issues.push({ code: "input", nodeId: node.id });
    if (
      config.params?.trigger === "cron" &&
      (typeof config.params.cron !== "string" || !config.params.cron.trim())
    )
      issues.push({ code: "field", nodeId: node.id, field: "cron" });
    const eventTarget = partitionEventTarget(
      byId.get(parents.get(node.id) ?? ""),
      node,
    );
    if (eventTarget && config.params?.gol_event_symbol_key !== eventTarget)
      issues.push({
        code: "field",
        nodeId: node.id,
        field: "gol_event_symbol_key",
      });
    if (
      kind === "inference" &&
      !config.model &&
      !config.model_requirement &&
      !config.capability_id
    )
      issues.push({ code: "model", nodeId: node.id, field: "model" });
    if (kind === "source") {
      for (const field of ["topic", "match_pattern", "schema_path"] as const)
        if (!config[field]?.trim())
          issues.push({ code: "field", nodeId: node.id, field });
    }
    if (kind === "pipeline" && !config.pipeline_ref)
      issues.push({ code: "reference", nodeId: node.id });
    if (kind === "route")
      for (const label of branchLabels(config)) {
        if (
          !label.trim() ||
          !edges.some(
            (edge) => edge.source === node.id && edge.sourceHandle === label,
          )
        )
          issues.push({ code: "branch", nodeId: node.id, field: label });
      }
  }
  try {
    validateConnections(nodes, edges);
  } catch (error) {
    const code = error instanceof Error ? error.message : "connection";
    switch (code) {
      case "cycle":
      case "connection":
      case "duplicate":
      case "join":
      case "blocks":
      case "transfers":
      case "branch":
        issues.push({ code });
    }
  }
  return issues;
}

/** Produces a candidate only; callers must show removed links before applying it. */
export function proposeConnectionRepair<T extends GraphEdge>(
  nodes: readonly GraphNode[],
  edges: readonly T[],
): { edges: T[]; removed: T[] } {
  const accepted: T[] = [],
    removed: T[] = [];
  for (const edge of edges) {
    try {
      validateConnections(nodes, [...accepted, edge]);
      accepted.push(edge);
    } catch {
      removed.push(edge);
    }
  }
  return { edges: accepted, removed };
}

/** A settings edit must not collapse existing fan-in or shared route outcomes. */
export function replaceIncomingConnection(
  edges: readonly (GraphEdge & { id: string })[],
  target: string,
  source: string,
  label: string,
  union: boolean,
): Array<GraphEdge & { id: string }> {
  const current = edges.find((edge) => edge.target === target);
  const currentLabel =
    current?.sourceHandle === "record" ? "" : (current?.sourceHandle ?? "");
  if (
    (!current && !source) ||
    (current?.source === source && currentLabel === label)
  )
    return [...edges];
  const result = edges.filter(
    (edge) => edge.target !== target || (union && edge.id !== current?.id),
  );
  if (source)
    result.push({
      id: `connection:${source}:${target}:${label}`,
      source,
      target,
      sourceHandle: label || "record",
      targetHandle: "record",
    });
  return result;
}

/** A deterministic topological layout preserves fan-in without overlapping blocks. */
export function arrangeGraph(
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
): Record<string, { x: number; y: number }> {
  const degree = new Map(nodes.map((node) => [node.id, 0]));
  const depth = new Map(nodes.map((node) => [node.id, 0]));
  const children = new Map<string, string[]>();
  for (const edge of edges) {
    if (!degree.has(edge.source) || !degree.has(edge.target)) continue;
    degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
    const next = children.get(edge.source) ?? [];
    next.push(edge.target);
    children.set(edge.source, next);
  }
  const ready = [...degree]
    .filter(([, value]) => value === 0)
    .map(([id]) => id);
  for (let index = 0; index < ready.length; index++) {
    const id = ready[index];
    if (!id) continue;
    for (const child of children.get(id) ?? []) {
      depth.set(
        child,
        Math.max(depth.get(child) ?? 0, (depth.get(id) ?? 0) + 1),
      );
      const remaining = (degree.get(child) ?? 0) - 1;
      degree.set(child, remaining);
      if (!remaining) ready.push(child);
    }
  }
  if (ready.length !== nodes.length) throw new Error("cycle");
  const rows = new Map<number, number>();
  return Object.fromEntries(
    nodes.map((node) => {
      const column = depth.get(node.id) ?? 0;
      const row = rows.get(column) ?? 0;
      rows.set(column, row + 1);
      return [node.id, { x: 40 + column * 320, y: 80 + row * 180 }];
    }),
  );
}

/** Unsaved edits always return to draft persistence before release transitions. */
export function primaryPipelineAction(
  dirty: boolean,
  lifecycle: string | undefined,
  branch: string,
): "save" | "publish" | "deploy" | "deployed" {
  if (dirty || branch !== "main" || !lifecycle) return "save";
  if (lifecycle === "published") return "deploy";
  if (lifecycle === "deployed") return "deployed";
  return "publish";
}

function studyName(value: unknown): value is string {
  return (
    typeof value === "string" && /^[a-zA-Z][a-zA-Z0-9_]{0,62}$/.test(value)
  );
}

function studyVariables(variables: readonly unknown[]) {
  const names = new Map<string, string>();
  for (const variable of variables) {
    if (
      !record(variable) ||
      !studyName(variable.name) ||
      typeof variable.feature !== "string" ||
      variable.feature.length > 256 ||
      !/^[a-zA-Z0-9_:-]+\.[a-zA-Z0-9_.:-]+$/.test(variable.feature) ||
      names.has(variable.name)
    )
      throw new Error("INVALID_VARIABLE");
    names.set(variable.name, variable.feature);
  }
  return names;
}

/** Latent nodes are private to a hypothesis and cannot shadow observed variables. */
function studyEdges(
  graph: Record<string, unknown>,
  observed: ReadonlyMap<string, string>,
) {
  const latent: unknown = graph.latent === undefined ? [] : graph.latent;
  if (
    !Array.isArray(latent) ||
    latent.length > 8 ||
    !Array.isArray(graph.edges) ||
    !graph.edges.length ||
    graph.edges.length > 20
  )
    throw new Error("INVALID_MODEL");
  const nodes = new Set(observed.keys());
  const unused = new Set<string>();
  for (const name of latent) {
    if (!studyName(name) || nodes.has(name)) throw new Error("INVALID_LATENT");
    nodes.add(name);
    unused.add(name);
  }
  const pairs = new Set<string>();
  for (const edge of graph.edges) {
    if (
      !record(edge) ||
      !studyName(edge.source) ||
      !studyName(edge.target) ||
      !nodes.has(edge.source) ||
      !nodes.has(edge.target) ||
      edge.source === edge.target
    )
      throw new Error("INVALID_EDGE");
    const pair = edge.source + ":" + edge.target;
    if (pairs.has(pair)) throw new Error("DUPLICATE_EDGE");
    pairs.add(pair);
    unused.delete(edge.source);
    unused.delete(edge.target);
  }
  if (unused.size) throw new Error("UNUSED_LATENT");
}

/** Bind the outcome to a declared feature. The scientific implementation validates assumptions and budgets. */
export const parseInvestigation = (raw: string) => {
  const plan: unknown = JSON.parse(raw);
  if (
    !record(plan) ||
    !json(plan) ||
    plan.version !== 1 ||
    !Array.isArray(plan.variables) ||
    !Array.isArray(plan.graphs) ||
    typeof plan.treatment !== "string" ||
    typeof plan.outcome !== "string" ||
    plan.treatment === plan.outcome ||
    typeof plan.control !== "number" ||
    typeof plan.intervention !== "number" ||
    plan.control === plan.intervention ||
    plan.variables.length > 12 ||
    plan.graphs.length > 4 ||
    (plan.previous_run != null &&
      (typeof plan.previous_run !== "string" ||
        !/^[a-f0-9]{64}$/.test(plan.previous_run)))
  )
    throw new Error("INVALID_INVESTIGATION");
  const names = studyVariables(plan.variables);
  const outcome = names.get(plan.outcome);
  if (!outcome || !names.has(plan.treatment))
    throw new Error("INVALID_CONTRAST");
  const graphs = new Set<string>();
  for (const graph of plan.graphs) {
    if (!record(graph) || !studyName(graph.name) || graphs.has(graph.name))
      throw new Error("INVALID_MODEL");
    studyEdges(graph, names);
    graphs.add(graph.name);
  }
  return { investigation: plan, amarth_target_outcome: outcome };
};
