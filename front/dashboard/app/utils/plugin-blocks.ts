import type { Json, NodeConfig, StepKind } from "./pipeline";
import { sourceKeys, ingestionFields } from "./pipeline.ts";

export interface PluginBlock {
  id: string;
  pluginId: string;
  pluginVersion: string;
  origin: string;
  execution: string;
  kind: string;
  targets: string[];
  name: string;
  description: string;
  stepType?: string | null;
  parametersSchemaJson: string;
  modelClass?: string | null;
  compatibility: { allowedModels: string[]; requires: string[] };
}
const kinds: readonly string[] = [
  "source",
  "inference",
  "algorithm",
  "resolve",
  "sink",
  "causal",
  "dbt",
];
export function blockKind(value: string | null | undefined): StepKind {
  switch (value) {
    case "source":
    case "inference":
    case "algorithm":
    case "resolve":
    case "sink":
    case "causal":
    case "dbt":
      return value;
    default:
      throw new Error("PLUGIN_UNAVAILABLE");
  }
}
export function pluginBlocks(catalog: readonly PluginBlock[]): PluginBlock[] {
  return catalog.filter(
    (item) =>
      item.origin === "PLUGIN" &&
      item.execution === "REGISTERED" &&
      item.targets.includes("PIPELINE") &&
      kinds.includes(item.stepType ?? ""),
  );
}
function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function isJson(value: unknown, depth = 0): value is Json {
  if (depth > 32) return false;
  if (value === null || typeof value === "string" || typeof value === "boolean")
    return true;
  if (typeof value === "number") return Number.isFinite(value);
  return Array.isArray(value)
    ? value.every((item) => isJson(item, depth + 1))
    : object(value) &&
        Object.values(value).every((item) => isJson(item, depth + 1));
}
export function parseParameters(text: string): Record<string, Json> {
  if (text.length > 65536) throw new Error("PLUGIN_PARAMETERS");
  const value: unknown = JSON.parse(text);
  if (!object(value) || !isJson(value)) throw new Error("PLUGIN_PARAMETERS");
  return value;
}
export interface ParameterField {
  key: string;
  label: string;
  type: string;
  required: boolean;
  options?: string[];
  help?: string;
  format?: string;
  advanced?: boolean;
  minimum?: number;
  maximum?: number;
  visibleWhen?: { parameter: string; equals: string };
}
export function parameterFields(capability: PluginBlock): ParameterField[] {
  const schema = parseParameters(capability.parametersSchemaJson);
  if (!object(schema.properties)) return [];
  const required = Array.isArray(schema.required) ? schema.required : [];
  return Object.entries(schema.properties).flatMap(([key, property]) => {
    if (
      !object(property) ||
      typeof property.type !== "string" ||
      !["string", "integer", "number", "boolean"].includes(property.type)
    )
      return [];
    const condition = property["x-galadril-visible-when"];
    return [
      {
        key,
        label: typeof property.title === "string" ? property.title : key,
        type: property.type,
        help:
          typeof property.description === "string"
            ? property.description
            : undefined,
        format:
          typeof property.format === "string" ? property.format : undefined,
        advanced:
          property["x-advanced"] === true || property.const !== undefined,
        minimum:
          typeof property.minimum === "number" ? property.minimum : undefined,
        maximum:
          typeof property.maximum === "number" ? property.maximum : undefined,
        visibleWhen:
          object(condition) &&
          typeof condition.parameter === "string" &&
          typeof condition.equals === "string"
            ? { parameter: condition.parameter, equals: condition.equals }
            : undefined,
        required: required.includes(key),
        options:
          typeof property.const === "string"
            ? [property.const]
            : Array.isArray(property.enum) &&
                property.enum.every((item) => typeof item === "string")
              ? property.enum
              : undefined,
      },
    ];
  });
}
/** Fixed values and defaults come from trusted metadata. */
export function pluginConfig(capability: PluginBlock): NodeConfig {
  if (!pluginBlocks([capability]).length) throw new Error("PLUGIN_UNAVAILABLE");
  const schema = parseParameters(capability.parametersSchemaJson);
  const defaults = object(schema.properties)
    ? Object.fromEntries(
        Object.entries(schema.properties).flatMap(([key, property]) => {
          if (!object(property)) return [];
          const value =
            property.const === undefined ? property.default : property.const;
          return isJson(value) ? [[key, value]] : [];
        }),
      )
    : {};
  const config: NodeConfig = {
    capability_id: capability.id,
    capability_version: capability.pluginVersion,
    ...(capability.compatibility.allowedModels[0]
      ? { model: capability.compatibility.allowedModels[0] }
      : {}),
  };
  return capability.stepType === "source"
    ? sourceConfig(config, defaults, schema)
    : { ...config, params: defaults };
}
export function sourceParameters(config: NodeConfig): Record<string, Json> {
  const parameters = { ...config.params };
  for (const [key, value] of Object.entries(config)) {
    if (
      sourceKeys.has(key) &&
      !["id", "capability_id", "capability_version"].includes(key) &&
      isJson(value)
    )
      parameters[key] = value;
  }
  return parameters;
}
export function sourceConfig(
  config: NodeConfig,
  parameters: Record<string, Json>,
  schema: Record<string, unknown>,
): NodeConfig {
  const read = (key: string): string | undefined =>
    typeof parameters[key] === "string" ? parameters[key] : undefined;
  const types = parameters.content_types;
  const binding = schema["x-galadril-match-pattern"];
  let matchPattern = read("match_pattern") ?? ".*";
  if (
    object(binding) &&
    typeof binding.parameter === "string" &&
    typeof binding.template === "string"
  ) {
    const selection = read(binding.parameter);
    if (selection) {
      const literal = selection.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      matchPattern = binding.template.replaceAll("{value}", () => literal);
    }
  }
  return {
    ...ingestionFields({ ...config, ...parameters }),
    capability_id: config.capability_id,
    capability_version: config.capability_version,
    params: Object.fromEntries(
      Object.entries(parameters).filter(([key]) => !sourceKeys.has(key)),
    ),
    topic: read("topic") ?? "raw",
    match_pattern: matchPattern,
    schema_path: read("schema_path") ?? "schemas/avro/text.avsc",
    parser: read("parser"),
    source_kind: read("source_kind"),
    group_id: read("group_id"),
    content_types:
      Array.isArray(types) && types.every((item) => typeof item === "string")
        ? types
        : undefined,
  };
}

/** Maps the registered implementation family to a stable display category. */
export function modelCategory(item: PluginBlock): string {
  if (item.kind === "ALGORITHM") return "algorithm";
  const family = item.modelClass?.split(".")[2] ?? "";
  if (family === "temporal") return "time_series";
  if (family === "qwen_reranking") return "reranking";
  return [
    "audio",
    "embedding",
    "image",
    "osint",
    "text",
    "time_series",
    "reranking",
  ].includes(family)
    ? family
    : "other";
}

/** Parse an untrusted resource-select-v1 response. Labels are plain text. */
export function resourceOptions(
  payload: unknown,
): Array<{ value: string; label: string }> {
  if (!Array.isArray(payload) || payload.length > 100)
    throw new Error("INVALID_RESOURCE_OPTIONS");
  const seen = new Set<string>();
  return payload.map((item: unknown) => {
    if (
      !object(item) ||
      Object.keys(item).length !== 2 ||
      typeof item.value !== "string" ||
      !/^[a-zA-Z0-9_-]{1,128}$/.test(item.value) ||
      typeof item.label !== "string" ||
      !item.label.trim() ||
      item.label.length > 512 ||
      seen.has(item.value)
    )
      throw new Error("INVALID_RESOURCE_OPTION");
    seen.add(item.value);
    return { value: item.value, label: item.label };
  });
}
