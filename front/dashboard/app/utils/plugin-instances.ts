import { record, text } from "../../shared/records.ts";
import type { BusinessContext } from "./extension-ui.ts";

/** Compare every returned row with the session and activation that requested it. */
export interface InstanceScope {
  tenant: string;
  subject: string;
  workspaceId: string;
  revision: string;
  symbol: string;
}

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const documentId = /^[a-f0-9]{32}$/;
const identifier = /^[A-Za-z_][A-Za-z0-9_]{0,127}$/;
const reject = (): never => {
  throw new Error("Invalid instance projection");
};
const match = (raw: unknown, pattern: RegExp): string =>
  typeof raw === "string" && pattern.test(raw) ? raw : reject();
const count = (value: unknown): number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : reject();
const list = (raw: unknown): unknown[] => (Array.isArray(raw) ? raw : reject());
const unique = (values: string[]) =>
  new Set(values).size === values.length ? values : reject();
const ids = (raw: unknown, pattern: RegExp) =>
  unique(list(raw).map((value) => match(value, pattern)));
const members = (raw: unknown, names: string[]) => {
  if (
    !raw ||
    typeof raw !== "object" ||
    Array.isArray(raw) ||
    Object.keys(raw).some((name) => !names.includes(name))
  )
    reject();
  return new Map(Object.entries(record(raw)));
};

const definitionPin = (
  raw: unknown,
  context: BusinessContext,
  symbol: string,
) => {
  const pin = record(raw);
  if (
    pin.ontology_id !== context.ontologyId ||
    pin.symbol !== symbol ||
    !(pin.kind === "entity"
      ? context.roots.includes(symbol)
      : pin.kind === "relation" && context.relations.includes(symbol))
  )
    reject();
  return {
    ontology_id: context.ontologyId,
    symbol,
    kind: text(pin.kind),
    module_version: text(pin.module_version),
    source_revision: match(pin.source_revision, /^[A-Za-z0-9_-]{1,256}$/),
    generation: match(pin.generation, /^[a-f0-9]{32}$/),
    sha256: match(pin.sha256, /^[a-f0-9]{64}$/),
  };
};

/** Use only the member inventory of a currently declared, exact definition. */
export const parseInstanceSchema = (
  raw: unknown,
  context: BusinessContext,
  symbol: string,
) => {
  const response = record(raw);
  const definition = definitionPin(response.definition, context, symbol);
  const schema = record(response.schema);
  if (schema.name !== symbol || schema.kind !== definition.kind) reject();
  const fields = list(schema.properties).map((value) => {
    const item = record(value);
    return { name: match(item.name, identifier), type: text(item.type_name) };
  });
  const roles = list(schema.roles).map((value) => {
    const item = record(value);
    return {
      name: match(item.name, identifier),
      target: text(item.target),
      minimum: count(item.minimum),
      maximum: item.maximum === null ? null : count(item.maximum),
    };
  });
  unique(fields.map((item) => item.name));
  unique(roles.map((item) => item.name));
  return { definition, fields, roles };
};
export type InstanceSchema = ReturnType<typeof parseInstanceSchema>;

const participants = (raw: unknown, role: InstanceSchema["roles"][number]) => {
  const values = ids(raw, uuid);
  if (
    values.length < role.minimum ||
    (role.maximum !== null && values.length > role.maximum)
  )
    reject();
  return values;
};

const fieldText = (value: unknown, type: string): string =>
  value === undefined || value === null
    ? ""
    : typeof value === "string" &&
        !(type.includes("::") && !type.includes("Ref<"))
      ? value
      : JSON.stringify(value);

const linkedRecord = (
  item: Record<string, unknown>,
  context: BusinessContext,
  scope: InstanceScope,
) => {
  if (
    item.tenant_id !== scope.tenant ||
    item.actor_id !== scope.subject ||
    item.workspace_id !== scope.workspaceId ||
    item.installation_id !== scope.revision ||
    item.state !== "active" ||
    !count(item.revision)
  )
    reject();
  const documents = ids(record(item.body).documents, documentId);
  if (!context.documents && documents.length) reject();
  return {
    id: match(item.instance_id, uuid),
    revision: count(item.revision),
    documents,
  };
};

/** Extract only authoritative labels and document IDs. An edge never confers access. */
export const instanceContext = (
  raw: unknown,
  context: BusinessContext,
  scope: InstanceScope,
  root: string,
) => {
  const response = record(raw);
  const rows = list(response.instances);
  if (response.version !== 1 || rows.length > context.maxNodes) reject();
  const linked = rows.map((raw) => {
    const row = record(raw);
    const symbol = text(record(row.definition).symbol);
    const pin = definitionPin(row.definition, context, symbol);
    return {
      ...linkedRecord(row, context, scope),
      symbol,
      generation: pin.generation,
      sha256: pin.sha256,
    };
  });
  const primary = linked[0];
  if (
    !primary ||
    primary.id !== root ||
    primary.symbol !== scope.symbol ||
    linked.some(
      (item) =>
        item.generation !== primary.generation ||
        item.sha256 !== primary.sha256,
    )
  )
    reject();
  unique(linked.map((item) => item.id));
  return linked;
};
export type LinkedRecord = ReturnType<typeof instanceContext>[number];

/** Verify all identities before giving the table any records or links. */
export const parseInstances = (
  raw: unknown,
  context: BusinessContext,
  scope: InstanceScope,
  schema: InstanceSchema,
) => {
  const rows = list(raw);
  if (rows.length > context.maxNodes) reject();
  const result = rows.map((value) => {
    const item = record(value);
    const linked = linkedRecord(item, context, scope);
    if (
      JSON.stringify(definitionPin(item.definition, context, scope.symbol)) !==
      JSON.stringify(schema.definition)
    )
      reject();
    const body = record(item.body);
    const { documents } = linked;
    const fieldMap = members(
      body.fields,
      schema.fields.map((field) => field.name),
    );
    const roleMap = members(
      body.roles,
      schema.roles.map((role) => role.name),
    );
    const fields = schema.fields.map((field) => ({
      ...field,
      value: fieldText(fieldMap.get(field.name), field.type),
      source: fieldMap.get(field.name),
    }));
    const roles = schema.roles.map((role) => ({
      ...role,
      value: participants(roleMap.get(role.name) ?? [], role).join(", "),
    }));
    const assertions = list(body.assertions).map((raw) => {
      const assertion = record(raw);
      const field = text(assertion.field);
      const document = text(assertion.document);
      if (!fieldMap.has(field) || !documents.includes(document)) reject();
      return { field, document };
    });
    return {
      ...linked,
      fields,
      roles,
      assertions,
    };
  });
  unique(result.map((item) => item.id));
  return result;
};
export type InstanceRow = ReturnType<typeof parseInstances>[number];

/** Keep edits local until a complete command can be sent with a revision precondition. */
export const instanceDraft = (schema: InstanceSchema, row?: InstanceRow) => ({
  id: row?.id ?? "",
  revision: row?.revision ?? 0,
  fields:
    row?.fields.map((field) => ({ ...field })) ??
    schema.fields.map((field) => ({ ...field, value: "", source: undefined })),
  roles:
    row?.roles.map((role) => ({ ...role })) ??
    schema.roles.map((role) => ({ ...role, value: "" })),
  documents: row?.documents.join(", ") ?? "",
  original: row,
});
export type InstanceDraft = ReturnType<typeof instanceDraft>;

/** Decimal integer fields and IDs never pass through a JavaScript number. */
export const instanceValue = (type: string, value: string): unknown => {
  if (type.startsWith("Option<"))
    return value === "" ? null : instanceValue(type.slice(7, -1), value);
  if (type === "Bool")
    return value === "true" ? true : value === "false" ? false : reject();
  if (type === "F32" || type === "F64")
    return value.trim() && Number.isFinite(Number(value))
      ? Number(value)
      : reject();
  if (type === "Unit") return null;
  if (type.startsWith("Ref<")) return match(value, uuid);
  if (type.startsWith("List<") || type.includes("::")) return JSON.parse(value);
  return value;
};
const splitIds = (value: string) =>
  value.trim() ? value.split(",").map((id) => id.trim()) : [];

/** Remove claims whose source or asserted value changed in this revision. */
export const instanceBody = (draft: InstanceDraft) => {
  const documents = ids(splitIds(draft.documents), documentId);
  const unchanged = new Set<string>();
  const entries: [string, unknown][] = [];
  for (const field of draft.fields) {
    const original = draft.original?.fields.find(
      (item) => item.name === field.name,
    );
    if (original && original.value === field.value) {
      unchanged.add(field.name);
      if (original.source !== undefined)
        entries.push([field.name, original.source]);
    } else if (
      field.value !== "" ||
      !field.type.includes("::") ||
      field.type.startsWith("Ref<")
    ) {
      entries.push([field.name, instanceValue(field.type, field.value)]);
    }
  }
  const fields = Object.fromEntries(entries);
  const roles = Object.fromEntries(
    draft.roles.map((role) => [
      role.name,
      participants(splitIds(role.value), role),
    ]),
  );
  const assertions =
    draft.original?.assertions.filter(
      ({ field, document }) =>
        documents.includes(document) && unchanged.has(field),
    ) ?? [];
  return { fields, roles, documents, assertions };
};
