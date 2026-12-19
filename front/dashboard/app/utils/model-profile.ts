import { parseObject, record, text } from "#shared/records.ts";

export const capabilities = [
  "generation",
  "embedding",
  "reranking",
  "vision",
  "ocr",
  "transcription",
  "forecast",
  "scientific",
];
export const protocols = [
  "openai_chat",
  "mistral_chat",
  "openai_embeddings",
  "mistral_embeddings",
  "cohere_embed",
  "cohere_rerank",
  "vllm_rerank",
  "galadril_http",
];

export interface ProviderConnection {
  id: string;
  provider: string;
  protocol: string;
  endpoint: string;
  auth: string;
  credential: string;
}
export interface ModelDefinition {
  id: string;
  model: string;
  capabilities: string[];
  modalities: string[];
  input_schema: string;
  output_schema: string;
  max_batch: number;
  context: number;
  streaming: boolean;
  partition: string;
  composition: string;
}
export interface ModelArtifact {
  weights: string;
  tokenizer: string;
  preprocessing: string;
  version: string;
  license: string;
}
export type Target =
  | { kind: "private"; runtime: "gliner"; artifact: ModelArtifact }
  | { kind: "remote"; connection: string }
  | {
      kind: "ray";
      runtime: string;
      artifact: ModelArtifact;
      cpus: number;
      gpus: number;
    };
export interface Deployment {
  id: string;
  definition: string;
  revision: string;
  available: boolean;
  target: Target;
}
export interface Binding {
  capability: string;
  slot: string | null;
  deployment: string;
  query_deployment?: string;
  embedding_profile?: Record<string, unknown>;
}
export interface ModelProfile {
  version: 1;
  definitions: ModelDefinition[];
  deployments: Deployment[];
  connections: ProviderConnection[];
  bindings: Binding[];
}
export interface ModelView {
  revision: string | null;
  profile: ModelProfile;
}

const invalid = (): never => {
  throw new Error("Invalid model configuration");
};
const name = (value: unknown) => {
  const id = text(value);
  return /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/.test(id) ? id : invalid();
};
const yesNo = (value: unknown) =>
  typeof value === "boolean" ? value : invalid();
const number = (value: unknown) =>
  typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : invalid();
const list = <T>(value: unknown, parse: (item: unknown) => T): T[] => {
  if (!Array.isArray(value) || value.length > 512) return invalid();
  return value.map((item: unknown) => parse(item));
};
const connection = (raw: unknown): ProviderConnection => {
  const c = record(raw);
  if (Object.keys(c).length !== 6) return invalid();
  const url = new URL(text(c.endpoint));
  if (
    url.protocol !== "https:" ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  )
    return invalid();
  const credential = text(c.credential);
  if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(credential))
    return invalid();
  return {
    id: name(c.id),
    provider: name(c.provider),
    protocol: name(c.protocol),
    auth: name(c.auth),
    endpoint: text(c.endpoint),
    credential,
  };
};
const definition = (raw: unknown): ModelDefinition => {
  const d = record(raw);
  return {
    id: name(d.id),
    model: text(d.model),
    capabilities: list(d.capabilities, name),
    modalities: list(d.modalities, name),
    input_schema: name(d.input_schema),
    output_schema: name(d.output_schema),
    max_batch: number(d.max_batch),
    context: number(d.context),
    streaming: yesNo(d.streaming),
    partition: name(d.partition),
    composition: name(d.composition),
  };
};
const target = (raw: unknown): Target => {
  const t = record(raw);
  if (t.kind === "remote")
    return { kind: "remote", connection: name(t.connection) };
  const a = record(t.artifact);
  const artifact = {
    version: name(a.version),
    license: name(a.license),
    weights: text(a.weights),
    tokenizer: text(a.tokenizer),
    preprocessing: text(a.preprocessing),
  };
  if (t.kind === "private" && t.runtime === "gliner")
    return { kind: "private", runtime: "gliner", artifact };
  if (t.kind !== "ray") return invalid();
  return {
    kind: "ray",
    runtime: name(t.runtime),
    cpus: number(t.cpus),
    gpus: number(t.gpus),
    artifact,
  };
};
const deployment = (raw: unknown): Deployment => {
  const d = record(raw);
  return {
    id: name(d.id),
    definition: name(d.definition),
    revision: name(d.revision),
    available: yesNo(d.available),
    target: target(d.target),
  };
};
const binding = (raw: unknown): Binding => {
  const b = record(raw);
  const base = {
    capability: name(b.capability),
    slot: b.slot == null ? null : name(b.slot),
    deployment: name(b.deployment),
  };
  if (base.capability !== "embedding") return base;
  const pair = record(b.embedding_profile);
  if (
    typeof pair.space_id !== "string" ||
    !/^[a-f0-9]{64}$/.test(pair.space_id)
  )
    return invalid();
  return {
    ...base,
    query_deployment: name(b.query_deployment),
    embedding_profile: pair,
  };
};

/** Start an independent, empty override set, retaining inheritance. */
export const emptyProfile = (): ModelProfile => ({
  version: 1,
  definitions: [],
  deployments: [],
  connections: [],
  bindings: [],
});

/** Decode a Registry response before making a revision editable. */
export const parseModelView = (value: unknown): ModelView => {
  const view = parseObject(value);
  const revision = view.revision === null ? null : text(view.revision);
  if (revision !== null && !/^[a-zA-Z0-9_-]{20,128}$/.test(revision))
    return invalid();
  if (view.profile === null) return { revision, profile: emptyProfile() };
  const profile = record(view.profile);
  if (profile.version !== 1) return invalid();
  return {
    revision,
    profile: {
      version: 1,
      connections: list(profile.connections, connection),
      definitions: list(profile.definitions, definition),
      deployments: list(profile.deployments, deployment),
      bindings: list(profile.bindings, binding),
    },
  };
};

/** Replacing a default must leave every explicit slot unchanged. */
export const bindModel = (
  profile: ModelProfile,
  candidate: Binding,
): ModelProfile => {
  const item = binding(candidate);
  const compatible = (id: string) => {
    const selected = profile.deployments.find((d) => d.id === id);
    return (
      selected &&
      (selected.target.kind === "private") ===
        (item.slot === "document.privacy") &&
      profile.definitions.some(
        (d) =>
          d.id === selected.definition &&
          d.capabilities.includes(item.capability),
      )
    );
  };
  if (
    !compatible(item.deployment) ||
    (item.query_deployment && !compatible(item.query_deployment))
  )
    return invalid();
  return {
    ...profile,
    bindings: [
      ...profile.bindings.filter(
        (b) => b.capability !== item.capability || b.slot !== item.slot,
      ),
      item,
    ],
  };
};

/** Render only non-sensitive provenance for one requested slot. */
export const parseResolution = (value: unknown) => {
  const result = parseObject(value);
  const origin = name(result.origin);
  if (!["tenant_default", "tenant_binding", "platform"].includes(origin))
    return invalid();
  return {
    origin,
    provider: name(result.provider),
    model: text(result.model),
    revision: name(result.revision),
    remote: yesNo(result.remote_weights_unverified),
  };
};

/** Aggregate metering groups, preserving absent measurements. */
export const parseUsage = (value: unknown) => {
  const rows: unknown = JSON.parse(text(value));
  return list(rows, (entry) => {
    const row = record(entry);
    return {
      provider: name(row.provider),
      model: text(row.model),
      origin: name(row.origin),
      capability: name(row.capability),
      requests: number(row.requests),
      errors: number(row.errors),
      tokens: row.tokens === null ? null : number(row.tokens),
      latency: number(row.latency_ms),
      cost: row.cost === null ? null : number(row.cost),
      currency: row.currency === null ? null : text(row.currency),
    };
  });
};

/** Treat missing capabilities as unknown even on compatible transports. */
export const discoveredModels = (value: unknown) => {
  const payload: unknown = JSON.parse(text(value));
  return list(payload, (item) => {
    const row = record(item);
    const id = text(row.id);
    if (!id || id.length > 256) return invalid();
    return {
      id,
      context: row.context === null ? null : number(row.context),
      capabilities: list(row.capabilities, name),
    };
  });
};
