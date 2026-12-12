import { record } from "../../../shared/records.ts";
import type {
  ExtensionEntry,
  ExtensionField,
  ExtensionRelease,
  ExtensionValue,
  ExtensionValues,
} from "../../utils/extension-ui.ts";
import type { Json } from "../../utils/pipeline.ts";

const compatible = (
  field: ExtensionField,
  properties: Record<string, unknown>,
): boolean => {
  const parameter = record(properties[field.id]);
  if (
    field.type === "password" ||
    field.context ||
    parameter.const !== undefined ||
    parameter.format === "password" ||
    parameter.writeOnly === true
  )
    return false;
  if (field.multiple)
    return (
      parameter.type === "array" && record(parameter.items).type === "string"
    );
  if (field.type === "integer") return parameter.type === "integer";
  if (field.type === "number") return parameter.type === "number";
  if (field.type === "boolean") return parameter.type === "boolean";
  return parameter.type === "string";
};

/** Match reviewed UI contributions to the existing pipeline parameter schema. */
export const parameterEditors = (
  release: ExtensionRelease | undefined,
  schema: Record<string, unknown>,
): ExtensionEntry[] => {
  const properties = record(schema.properties);
  const candidates = (release?.frontend.entries ?? []).filter(
    (entry) =>
      (entry.kind === "selector" || entry.kind === "parameter_editor") &&
      entry.fields.length > 0 &&
      !entry.children.length &&
      !entry.steps.length &&
      !entry.action &&
      !entry.loadAction &&
      !entry.target &&
      entry.fields.every((field) => compatible(field, properties)),
  );
  const fieldOwners = new Map<string, number>();
  for (const entry of candidates) {
    for (const { id } of entry.fields)
      fieldOwners.set(id, (fieldOwners.get(id) ?? 0) + 1);
  }
  return candidates.filter((entry) =>
    entry.fields.every((field) => fieldOwners.get(field.id) === 1),
  );
};

/** Password inputs and write-only fields belong to an authorized credential operation. */
export const privateParameterKeys = (
  release: ExtensionRelease | undefined,
  schema: Record<string, unknown>,
): string[] => {
  const schemaKeys = Object.entries(record(schema.properties)).flatMap(
    ([key, raw]) => {
      const property = record(raw);
      return property.writeOnly === true || property.format === "password"
        ? [key]
        : [];
    },
  );
  const pluginKeys = (release?.frontend.entries ?? []).flatMap((entry) =>
    entry.fields.flatMap((field) =>
      field.type === "password" ? [field.id] : [],
    ),
  );
  return [...new Set([...schemaKeys, ...pluginKeys])];
};

const accepts = (
  raw: unknown,
  property: Record<string, unknown>,
): raw is ExtensionValue => {
  let matches: boolean;
  switch (property.type) {
    case "array":
      matches =
        Array.isArray(raw) &&
        raw.every((item: unknown) => typeof item === "string");
      break;
    case "number":
      matches = typeof raw === "number" && Number.isFinite(raw);
      break;
    case "integer":
      matches = typeof raw === "number" && Number.isSafeInteger(raw);
      break;
    case "boolean":
      matches = typeof raw === "boolean";
      break;
    case "string":
      matches = typeof raw === "string";
      break;
    default:
      return false;
  }
  return (
    matches &&
    (!Array.isArray(property.enum) || property.enum.includes(raw)) &&
    (typeof property.minimum !== "number" ||
      (typeof raw === "number" && raw >= property.minimum)) &&
    (typeof property.maximum !== "number" ||
      (typeof raw === "number" && raw <= property.maximum))
  );
};

/** Project stored parameters to exactly the selected editor's fields and types. */
export const editorValues = (
  entry: ExtensionEntry,
  source: Record<string, Json>,
  schema: Record<string, unknown>,
): ExtensionValues => {
  const properties = record(schema.properties);
  const projected: ExtensionValues = {};
  for (const field of entry.fields) {
    const value = source[field.id];
    if (
      compatible(field, properties) &&
      accepts(value, record(properties[field.id]))
    )
      projected[field.id] = value;
  }
  return projected;
};
