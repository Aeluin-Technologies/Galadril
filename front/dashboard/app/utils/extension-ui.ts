import { parseStudies, type Study } from "./analytics/study.ts";
import { parseProcess, type ProcessTemplate } from "./analytics/process.ts";
import type { DashboardTemplate, Widget } from "./analytics/contract.ts";
import { parseDashboardTemplate } from "./analytics/definition.ts";

type EntryKind =
  | "page"
  | "settings"
  | "navigation"
  | "widget"
  | "modal"
  | "resource"
  | "action"
  | "selector"
  | "parameter_editor"
  | "form"
  | "component";
type FieldType =
  | "text"
  | "password"
  | "number"
  | "boolean"
  | "select"
  | "resource"
  | "email"
  | "host"
  | "integer"
  | "textarea";
type Layout =
  | "stack"
  | "grid"
  | "tabs"
  | "accordion"
  | "drawer"
  | "wizard"
  | "table"
  | "list"
  | "cards";
type Icon = "settings" | "document" | "data" | "connection" | "chart";
type ExtensionPermission = "view" | "ingest" | "manage";

export type ExtensionScalar = string | number | boolean;
export type ExtensionValue = ExtensionScalar | string[];
export type ExtensionValues = Record<string, ExtensionValue>;

export interface ExtensionOption {
  label: string;
  value: string;
}

export interface ExtensionCondition {
  field: string;
  equals: ExtensionScalar;
}

interface ResultField {
  id: string;
  label: string;
  hidden: boolean;
}

export interface ExtensionField extends Omit<ResultField, "hidden"> {
  type: FieldType;
  required: boolean;
  options: ExtensionOption[];
  optionsAction?: string;
  step?: string;
  group?: string;
  help?: string;
  placeholder?: string;
  when?: ExtensionCondition;
  min?: number;
  max?: number;
  default?: ExtensionScalar;
  multiple: boolean;
  context: boolean;
}

export interface ExtensionStep {
  id: string;
  title: string;
  description?: string;
  action?: string;
  when?: ExtensionCondition;
}

/** One Studio surface described as data and tied to a live activation. */
export interface ExtensionEntry {
  id: string;
  kind: EntryKind;
  title: string;
  description?: string;
  route?: string;
  aliases: string[];
  fields: ExtensionField[];
  action?: string;
  actionLabel?: string;
  results: ResultField[];
  layout: Layout;
  studies?: Study[];
  icon?: Icon;
  children: string[];
  steps: ExtensionStep[];
  loadAction?: string;
  target?: string;
  when?: ExtensionCondition;
}

/** Approved presentation scope. Vault policy stays on the server. */
export interface BusinessContext {
  ontologyId: string;
  roots: string[];
  relations: string[];
  documents: boolean;
  maxNodes: number;
  vault: VaultSlot[];
  modelFields?: Record<string, string[]>;
  modelQuestions?: {
    root: string;
    name: string;
    program: string;
    predicate: string;
    arguments: string[];
  }[];
  documentImports?: {
    capabilityId: string;
    version: string;
    symbol: string;
    target: string;
    sourceDigestField?: string;
  }[];
}

/** Only a host-owned form may use this metadata to enroll a value. */
export interface VaultSlot {
  slot: string;
  kind: string;
  purposes: string[];
  retentionDays: number;
}

/** Host-rendered blueprints with no storage coordinates or saved state. */
export interface ExtensionAnalytics {
  visualizations: Widget["kind"][];
  dashboards: {
    id: string;
    definition: DashboardTemplate;
    process?: ProcessTemplate;
  }[];
}

export interface ExtensionRelease {
  capabilityId: string;
  version: string;
  revision: string;
  installationId: string;
  installationVersion: string;
  frontend: {
    version: 1;
    entries: ExtensionEntry[];
    actions: string[];
    permission: ExtensionPermission;
    businessContext?: BusinessContext;
    analytics?: ExtensionAnalytics;
  };
}

const kinds: readonly EntryKind[] = [
  "page",
  "settings",
  "navigation",
  "widget",
  "modal",
  "resource",
  "action",
  "selector",
  "parameter_editor",
  "form",
  "component",
];
const fieldTypes: readonly FieldType[] = [
  "text",
  "password",
  "number",
  "boolean",
  "select",
  "resource",
  "email",
  "host",
  "integer",
  "textarea",
];
const layouts: readonly Layout[] = [
  "stack",
  "grid",
  "tabs",
  "accordion",
  "drawer",
  "wizard",
  "table",
  "list",
  "cards",
];
const icons: readonly Icon[] = [
  "settings",
  "document",
  "data",
  "connection",
  "chart",
];
const permissions: readonly ExtensionPermission[] = [
  "view",
  "ingest",
  "manage",
];
const blockedIds = new Set([
  "constructor",
  "prototype",
  "activation_revision",
  "activationrevision",
  "capability",
  "capability_id",
  "capabilityid",
  "issuer",
  "operation",
  "revision",
  "tenant",
  "tenant_id",
  "tenantid",
  "user",
  "user_id",
  "userid",
  "version",
]);
const protectedRoutes = new Set([
  "account",
  "personalization",
  "oauth",
  "user",
  "sso",
]);
const identifier = /^[a-z][a-z0-9_-]{0,63}$/;
const capability = /^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$/;
const revisionId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const numeric = /^-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?$/i;
const maximumCatalogBytes = 1024 * 1024;
const maximumDescriptorBytes = 64 * 1024;

const bounded = (value: unknown, length: number): value is string =>
  typeof value === "string" &&
  value.length <= length &&
  value.trim().length > 0 &&
  !/\p{Cc}|\p{Bidi_Control}/u.test(value);

const matches = (
  value: unknown,
  length: number,
  pattern: RegExp,
): value is string => bounded(value, length) && pattern.test(value);

const validateId = (value: unknown): value is string =>
  matches(value, 64, identifier) && !blockedIds.has(value);

/** Check property names before reading a descriptor at any level. */
const closed = (
  value: unknown,
  keys: readonly string[],
): Record<string, unknown> | undefined => {
  if (!value || typeof value !== "object" || Array.isArray(value))
    return undefined;
  const prototype: unknown = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) return undefined;
  const object: Record<string, unknown> = {};
  for (const key of Reflect.ownKeys(value)) {
    if (typeof key !== "string" || !keys.includes(key)) return undefined;
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    if (!descriptor?.enumerable || !("value" in descriptor)) return undefined;
    const field: unknown = descriptor.value;
    object[key] = field;
  }
  return object;
};

const member = <T>(values: readonly T[], candidate: unknown): T | undefined =>
  values.find((value) => candidate === value);

const isList = (value: unknown): value is unknown[] => Array.isArray(value);

const mapList = <T>(
  value: unknown,
  limit: number,
  parse: (item: unknown) => T | undefined,
  key: (item: T) => string,
): T[] | undefined => {
  if (!isList(value) || value.length > limit) return undefined;
  const parsed: T[] = [];
  const keys = new Set<string>();
  for (const raw of value) {
    const item = parse(raw);
    if (item === undefined || keys.has(key(item))) return undefined;
    keys.add(key(item));
    parsed.push(item);
  }
  return parsed;
};

const optionalList = <T>(
  value: unknown,
  limit: number,
  parse: (item: unknown) => T | undefined,
  key: (item: T) => string,
): T[] | undefined =>
  value === undefined ? [] : mapList(value, limit, parse, key);

const parseIdentifier = (value: unknown): string | undefined =>
  validateId(value) ? value : undefined;

const parseRoute = (
  value: unknown,
  kind: EntryKind,
  id: string,
): string | undefined => {
  if (!bounded(value, 256) || !value.startsWith("/")) return undefined;
  const [scope, namespace, ...rest] = value.slice(1).split("/");
  if (!validateId(namespace) || protectedRoutes.has(namespace))
    return undefined;
  if (scope === "settings")
    return kind === "settings" && namespace === id && !rest.length
      ? value
      : undefined;
  if (scope !== "extensions") return undefined;
  const parameters = rest.filter((segment) => segment.startsWith(":"));
  if (new Set(parameters).size !== parameters.length) return undefined;
  return rest.every((segment) => validateId(segment.replace(/^:/, "")))
    ? value
    : undefined;
};

const overlappingRoutes = (left: string, right: string): boolean => {
  const pattern = left.split("/");
  const other = right.split("/");
  return (
    pattern.length === other.length &&
    pattern.every((segment, index) => {
      const match = other[index];
      return (
        segment === match || segment.startsWith(":") || match?.startsWith(":")
      );
    })
  );
};

const parseOption = (raw: unknown): ExtensionOption | undefined => {
  const item = closed(raw, ["label", "value"]);
  if (!item) return undefined;
  const { label, value } = item;
  return bounded(label, 256) && bounded(value, 512)
    ? { label, value }
    : undefined;
};

/** Expose resource choices as text and opaque values. */
export const extensionResources = (payload: unknown): ExtensionOption[] =>
  mapList(payload, 200, parseOption, (option) => option.value) ?? [];

const parseResultField = (raw: unknown): ResultField | undefined => {
  const item = closed(raw, ["id", "label", "hidden"]);
  if (!item) return undefined;
  const { id, label } = item;
  const hidden = item.hidden === undefined ? false : item.hidden;
  return validateId(id) && bounded(label, 128) && typeof hidden === "boolean"
    ? { id, label, hidden }
    : undefined;
};

const scalar = (input: unknown): input is ExtensionScalar =>
  typeof input === "boolean" ||
  (typeof input === "number" && Number.isFinite(input)) ||
  bounded(input, 512);

const parseCondition = (raw: unknown): ExtensionCondition | undefined => {
  const item = closed(raw, ["field", "equals"]);
  if (!item) return undefined;
  const { field, equals } = item;
  return validateId(field) && scalar(equals) ? { field, equals } : undefined;
};

const approved = (
  value: unknown,
  actions: readonly string[],
): value is string =>
  typeof value === "string" &&
  !["consent_begin", "consent_complete", "consent_providers"].includes(value) &&
  actions.includes(value);

const parseField = (
  raw: unknown,
  actions: readonly string[],
): ExtensionField | undefined => {
  const item = closed(raw, [
    "id",
    "label",
    "type",
    "required",
    "options",
    "optionsAction",
    "step",
    "group",
    "help",
    "placeholder",
    "when",
    "min",
    "max",
    "default",
    "multiple",
    "context",
  ]);
  if (!item) return undefined;
  const { id, label, step, group, help, placeholder, min, max } = item;
  const type = member(fieldTypes, item.type);
  const required = item.required === undefined ? false : item.required;
  const multiple = item.multiple === undefined ? false : item.multiple;
  const context = item.context === undefined ? false : item.context;
  const options = optionalList(
    item.options,
    64,
    parseOption,
    (option) => option.value,
  );
  const optionsAction =
    item.optionsAction === undefined &&
    type === "resource" &&
    actions.includes("resource_options")
      ? "resource_options"
      : item.optionsAction;
  const when = parseCondition(item.when);
  if (
    !validateId(id) ||
    !bounded(label, 128) ||
    !type ||
    typeof required !== "boolean" ||
    typeof multiple !== "boolean" ||
    typeof context !== "boolean" ||
    (context &&
      (type === "password" ||
        item.default !== undefined ||
        item.placeholder !== undefined)) ||
    !options ||
    (type === "select" && !options.length) ||
    (type !== "select" && options.length !== 0) ||
    (multiple && type !== "select" && type !== "resource") ||
    (optionsAction !== undefined &&
      (type !== "resource" || !approved(optionsAction, actions))) ||
    (step !== undefined && !validateId(step)) ||
    (group !== undefined && !validateId(group)) ||
    (help !== undefined && !bounded(help, 2048)) ||
    (placeholder !== undefined &&
      (type === "password" || !bounded(placeholder, 128))) ||
    (item.when !== undefined && !when) ||
    (min !== undefined && (typeof min !== "number" || !Number.isFinite(min))) ||
    (max !== undefined && (typeof max !== "number" || !Number.isFinite(max))) ||
    ((min !== undefined || max !== undefined) &&
      type !== "number" &&
      type !== "integer") ||
    (min !== undefined && max !== undefined && min > max)
  )
    return undefined;
  const field: ExtensionField = {
    id,
    label,
    type,
    required,
    options,
    optionsAction,
    step,
    group,
    help,
    placeholder,
    when,
    min,
    max,
    multiple,
    context,
  };
  if (item.default !== undefined) {
    if (
      multiple ||
      type === "password" ||
      type === "resource" ||
      !scalar(item.default) ||
      fieldValue(field, item.default) !== item.default
    )
      return undefined;
    field.default = item.default;
  }
  return field;
};

const parseStep = (
  raw: unknown,
  actions: readonly string[],
): ExtensionStep | undefined => {
  const item = closed(raw, ["id", "title", "description", "action", "when"]);
  if (!item) return undefined;
  const { id, title, description, action } = item;
  const when = parseCondition(item.when);
  if (
    !validateId(id) ||
    !bounded(title, 160) ||
    (description !== undefined && !bounded(description, 2048)) ||
    (action !== undefined && !approved(action, actions)) ||
    (item.when !== undefined && !when)
  )
    return undefined;
  return { id, title, description, action, when };
};

function fieldDependency(
  fields: readonly ExtensionField[],
  when: ExtensionCondition | undefined,
) {
  if (!when) return true;
  const source = fields.find((field) => field.id === when.field);
  return (
    !!source &&
    !source.multiple &&
    source.type !== "password" &&
    fieldValue(source, when.equals) === when.equals
  );
}

const parseEntry = (
  raw: unknown,
  actions: readonly string[],
): ExtensionEntry | undefined => {
  const item = closed(raw, [
    "id",
    "kind",
    "title",
    "description",
    "route",
    "aliases",
    "fields",
    "action",
    "actionLabel",
    "results",
    "layout",
    "studies",
    "icon",
    "children",
    "steps",
    "loadAction",
    "target",
    "when",
  ]);
  if (!item) return undefined;
  const { id, title, action, actionLabel, description, loadAction, target } =
    item;
  const kind = member(kinds, item.kind);
  if (
    !kind ||
    !validateId(id) ||
    (kind === "settings" && protectedRoutes.has(id))
  )
    return undefined;
  const route = parseRoute(item.route, kind, id);
  const when = parseCondition(item.when);
  const aliases = optionalList(
    item.aliases,
    8,
    (alias) => parseRoute(alias, kind, id),
    (alias) => alias,
  );
  const fields = optionalList(
    item.fields,
    32,
    (field) => parseField(field, actions),
    (field) => field.id,
  );
  const results = optionalList(
    item.results,
    32,
    parseResultField,
    (field) => field.id,
  );
  const studies =
    item.studies === undefined
      ? []
      : parseStudies(item.studies, closed, validateId);
  const layout =
    item.layout === undefined ? "stack" : member(layouts, item.layout);
  const icon = member(icons, item.icon);
  const children = optionalList(
    item.children,
    64,
    parseIdentifier,
    (entry) => entry,
  );
  const steps = optionalList(
    item.steps,
    12,
    (step) => parseStep(step, actions),
    (step) => step.id,
  );
  if (
    !bounded(title, 160) ||
    !aliases ||
    !fields ||
    !results ||
    !layout ||
    !studies ||
    (studies.length > 0 &&
      (kind !== "page" ||
        action !== undefined ||
        loadAction !== undefined ||
        fields.length ||
        children?.length ||
        results.length ||
        steps?.length ||
        target !== undefined ||
        item.layout !== undefined ||
        item.when !== undefined ||
        actionLabel !== undefined)) ||
    !children ||
    !steps ||
    (item.route !== undefined && route === undefined) ||
    (route === undefined && aliases.length > 0) ||
    (item.icon !== undefined && icon === undefined) ||
    (action !== undefined && !approved(action, actions)) ||
    (loadAction !== undefined && !approved(loadAction, actions)) ||
    (target !== undefined && !validateId(target)) ||
    (item.when !== undefined && !when) ||
    (actionLabel !== undefined && !bounded(actionLabel, 128)) ||
    (description !== undefined && !bounded(description, 2048)) ||
    (layout === "wizard") !== steps.length > 0 ||
    fields.some(
      (field, index) =>
        (field.step !== undefined &&
          !steps.some((step) => step.id === field.step)) ||
        !fieldDependency(fields.slice(0, index), field.when) ||
        (field.type === "password" &&
          !action &&
          !steps.some((step) => step.id === field.step && step.action)),
    ) ||
    steps.some((step) => !fieldDependency(fields, step.when)) ||
    results.some((result) =>
      fields.some(
        (field) => field.id === result.id && field.type === "password",
      ),
    )
  )
    return undefined;
  return {
    id,
    kind,
    title,
    description,
    route,
    aliases,
    fields,
    action,
    actionLabel,
    results,
    layout,
    ...(studies.length ? { studies } : {}),
    icon,
    children,
    steps,
    loadAction,
    target,
    when,
  };
};

const hasCredentials = (entry: ExtensionEntry): boolean =>
  entry.fields.some((field) => field.type === "password");

function validateEntries(entries: readonly ExtensionEntry[]): boolean {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const routes = entries.flatMap(({ route, aliases }) =>
    route ? [route, ...aliases] : [],
  );
  if (
    routes.some((route, index) =>
      routes.slice(0, index).some((other) => overlappingRoutes(route, other)),
    )
  )
    return false;
  const referenced = new Set(
    entries.flatMap(({ children, target }) =>
      target ? [...children, target] : children,
    ),
  );
  const reached = new Set<string>();
  const possibleConditions = new Set<string>();
  let count = 0;
  const visit = (
    entry: ExtensionEntry,
    parents: readonly string[],
    inherited: ReadonlySet<string>,
  ): boolean => {
    count++;
    if (count > 64 || parents.length > 4 || parents.includes(entry.id))
      return false;
    reached.add(entry.id);
    if (
      fieldDependency(entry.fields, entry.when) ||
      (entry.when && inherited.has(entry.when.field))
    )
      possibleConditions.add(entry.id);
    const next = [...parents, entry.id];
    const projected = new Set([
      ...inherited,
      ...entry.results.map((field) => field.id),
    ]);
    if (entry.target) {
      const target = byId.get(entry.target);
      if (
        !target ||
        (!target.route && target.kind !== "modal" && hasCredentials(target)) ||
        !visit(target, next, projected)
      )
        return false;
    }
    return entry.children.every((id) => {
      const child = byId.get(id);
      return !!child && !hasCredentials(child) && visit(child, next, projected);
    });
  };
  return (
    entries
      .filter((entry) => !referenced.has(entry.id))
      .every((entry) => visit(entry, [], new Set<string>())) &&
    reached.size === entries.length &&
    possibleConditions.size === entries.length
  );
}

const vaultSlot = (raw: unknown): VaultSlot | undefined => {
  const request = closed(raw, ["slot", "kind", "purposes", "retention_days"]);
  if (
    !request ||
    typeof request.kind !== "string" ||
    !member(["secret", "credential", "private", "restricted"], request.kind)
  )
    return;
  const purposes = mapList(
    request.purposes,
    11,
    (value) =>
      member(
        [
          "create",
          "update",
          "human_read",
          "service_use",
          "document_inject",
          "export",
          "transmit",
          "model",
          "revoke",
          "delete",
          "rotate",
        ],
        value,
      ),
    (purpose) => purpose,
  );
  const days =
    request.retention_days === undefined ? 30 : request.retention_days;
  if (
    !purposes?.length ||
    typeof days !== "number" ||
    !Number.isInteger(days) ||
    days < 1 ||
    days > 365
  )
    return;
  const slot = parseIdentifier(request.slot);
  return slot
    ? { slot, kind: request.kind, purposes, retentionDays: days }
    : undefined;
};

/** Mirror Registry's forbidden identifiers before offering fields for disclosure. */
const isPublicField = (field: string, vault: VaultSlot[]) => {
  const name = field.toLowerCase();
  const normalized = name.replaceAll("_", "");
  return (
    !vault.some(({ slot }) => slot.toLowerCase() === name) &&
    !/actor|tenant|owner|workspace|installation|principal|credential|token|password|passphrase|secret|vault|apikey|privatekey/.test(
      normalized,
    ) &&
    !["id", "userid", "documentid", "fileid"].includes(normalized)
  );
};

const contextSymbol = (value: unknown) =>
  matches(value, 128, /^[A-Za-z_][A-Za-z0-9_]*$/) ? value : undefined;

const parseBusinessContext = (raw: unknown): BusinessContext | undefined => {
  const context = closed(raw, [
    "version",
    "ontology_id",
    "roots",
    "relations",
    "documents",
    "max_nodes",
    "vault",
    "document_imports",
    "model_fields",
    "model_questions",
  ]);
  if (!context || context.version !== 1) return;
  const { ontology_id: ontologyId, documents, max_nodes: maxNodes } = context;
  const vault = optionalList(context.vault, 32, vaultSlot, ({ slot }) => slot);
  const roots = mapList(context.roots, 64, contextSymbol, (name) => name);
  const relations = optionalList(
    context.relations,
    64,
    contextSymbol,
    (name) => name,
  );
  if (
    !matches(ontologyId, 128, /^[a-z][a-z0-9_]*(?:[.][a-z][a-z0-9_]*)+$/) ||
    !roots?.length ||
    !relations ||
    relations.some((name) => roots.includes(name)) ||
    typeof documents !== "boolean" ||
    typeof maxNodes !== "number" ||
    !Number.isInteger(maxNodes) ||
    maxNodes < 1 ||
    maxNodes > 64 ||
    !vault
  )
    return;
  const imports = optionalList(
    context.document_imports,
    16,
    (raw) => {
      const binding = closed(raw, [
        "capability_id",
        "version",
        "symbol",
        "target",
        "source_digest_field",
      ]);
      if (
        !binding ||
        !documents ||
        !matches(binding.capability_id, 128, capability) ||
        !matches(binding.version, 64, /^[a-zA-Z0-9._+-]+$/)
      )
        return;
      const symbol = contextSymbol(binding.symbol);
      const target = contextSymbol(binding.target);
      const sourceDigestField = contextSymbol(binding.source_digest_field);
      if (binding.source_digest_field != null && !sourceDigestField) return;
      if (!symbol || !target || !roots.includes(target)) return;
      return {
        capabilityId: binding.capability_id,
        version: binding.version,
        symbol,
        target,
        ...(sourceDigestField ? { sourceDigestField } : {}),
      };
    },
    ({ capabilityId, version, symbol, target }) =>
      JSON.stringify([capabilityId, version, symbol, target]),
  );
  if (!imports) return;
  const declarations = closed(
    context.model_fields === undefined ? {} : context.model_fields,
    roots,
  );
  if (!declarations) return;
  const approved: [string, string[]][] = [];
  for (const [name, fields] of Object.entries(declarations)) {
    const labels = mapList(fields, 16, contextSymbol, (label) => label);
    if (
      !labels?.length ||
      !labels.every((label) => isPublicField(label, vault))
    )
      return;
    approved.push([name, labels]);
  }
  const identifier = (value: unknown): value is string =>
    matches(value, 64, /^[A-Za-z_][A-Za-z0-9_]*$/);
  const questions = optionalList(
    context.model_questions,
    16,
    (raw) => {
      const item = closed(raw, [
        "root",
        "name",
        "program",
        "predicate",
        "arguments",
      ]);
      if (!item) return;
      const { root, name, program, predicate, arguments: args } = item;
      if (
        typeof root !== "string" ||
        !roots.includes(root) ||
        !identifier(name) ||
        !isPublicField(name, vault) ||
        approved.some(
          ([symbol, names]) => symbol === root && names.includes(name),
        ) ||
        !identifier(program) ||
        !identifier(predicate) ||
        !isList(args) ||
        args.length < 1 ||
        args.length > 8 ||
        !args.every(identifier)
      )
        return;
      return { root, name, program, predicate, arguments: args };
    },
    ({ root, name }) => JSON.stringify([root, name]),
  );
  if (!questions) return;
  return {
    ontologyId,
    roots,
    relations,
    documents,
    maxNodes,
    vault,
    ...(questions.length ? { modelQuestions: questions } : {}),
    ...(approved.length ? { modelFields: Object.fromEntries(approved) } : {}),
    ...(imports.length ? { documentImports: imports } : {}),
  };
};

const visualizationKinds: readonly Widget["kind"][] = [
  "pivot",
  "chart",
  "map",
  "graph",
  "table",
  "slicer",
  "metric",
];

const inertLabels = (definition: DashboardTemplate) =>
  [
    definition.title,
    ...definition.widgets.map(({ title }) => title),
    ...definition.sources.map(({ label }) => label),
    ...definition.fields.flatMap(({ label, unit }) => [label, unit]),
    ...definition.measures.flatMap(({ label, unit }) => [label, unit]),
    ...(definition.hierarchies ?? []).map(({ label }) => label),
  ].every(
    (text) =>
      !text || !/[<>\p{Bidi_Control}]|:\/\/|javascript:|data:/iu.test(text),
  );

/** Decode the inert subset of approved Studio capabilities. */
export const parseExtensionAnalytics = (
  raw: unknown,
): ExtensionAnalytics | undefined => {
  const contract = closed(raw, ["visualizations", "dashboards"]);
  if (!contract) return;
  const visualizations = mapList(
    contract.visualizations,
    visualizationKinds.length,
    (item) => member(visualizationKinds, item),
    (kind) => kind,
  );
  if (!visualizations?.length) return;
  const dashboards = mapList(
    contract.dashboards,
    8,
    (item) => {
      const template = closed(item, ["id", "definition", "process"]);
      if (!template || !validateId(template.id)) return;
      const definition = parseDashboardTemplate(template.definition);
      if (
        !definition ||
        !inertLabels(definition) ||
        !definition.widgets.every((widget) =>
          visualizations.includes(widget.kind),
        )
      )
        return;
      if (template.process !== undefined) {
        const process = parseProcess(template.process, definition);
        if (!process) return;
        return { id: template.id, definition, process };
      }
      return { id: template.id, definition };
    },
    (item) => item.id,
  );
  if (dashboards?.length) return { visualizations, dashboards };
};

const parseRelease = (raw: unknown): ExtensionRelease | undefined => {
  const release = closed(raw, [
    "capabilityId",
    "version",
    "revision",
    "installationId",
    "installationVersion",
    "frontend",
  ]);
  if (!release) return undefined;
  const {
    capabilityId,
    version,
    revision,
    frontend,
    installationId,
    installationVersion,
  } = release;
  const contract = closed(frontend, [
    "version",
    "permission",
    "actions",
    "entries",
    "business_context",
    "analytics",
  ]);
  if (!contract) return undefined;
  const permission = member(permissions, contract.permission);
  const actions = mapList(
    contract.actions,
    64,
    parseIdentifier,
    (action) => action,
  );
  if (
    contract.version !== 1 ||
    !permission ||
    !actions ||
    !matches(capabilityId, 128, capability) ||
    !matches(version, 64, /^[a-zA-Z0-9._+-]+$/) ||
    !matches(revision, 36, revisionId) ||
    ((installationId !== undefined || installationVersion !== undefined) &&
      (!matches(installationId, 36, revisionId) ||
        !matches(installationVersion, 64, /^[a-zA-Z0-9._+-]+$/)))
  )
    return undefined;
  const entries = mapList(
    contract.entries,
    64,
    (item) => parseEntry(item, actions),
    (entry) => entry.id,
  );
  const analytics = parseExtensionAnalytics(contract.analytics);
  if (contract.analytics !== undefined && !analytics) return;
  if (
    !entries ||
    (!entries.length && (!analytics || actions.length)) ||
    !validateEntries(entries)
  )
    return;
  if (
    new TextEncoder().encode(JSON.stringify(contract)).length >
    maximumDescriptorBytes
  )
    return undefined;
  const businessContext = parseBusinessContext(contract.business_context);
  if (contract.business_context !== undefined && !businessContext) return;
  const normalized = {
    ...(analytics ? { analytics } : {}),
    ...(businessContext ? { businessContext } : {}),
    version: 1,
    entries,
    actions,
    permission,
  } satisfies ExtensionRelease["frontend"];
  return {
    capabilityId,
    version,
    revision,
    installationId: installationId ?? revision,
    installationVersion: installationVersion ?? version,
    frontend: normalized,
  };
};

/** Decode the JSON scalar. Ambiguous identities and invalid releases stay hidden. */
export const parseExtensionUi = (payload: unknown): ExtensionRelease[] => {
  let decoded: unknown = payload;
  if (typeof payload === "string") {
    if (
      payload.length > maximumCatalogBytes ||
      new TextEncoder().encode(payload).length > maximumCatalogBytes
    )
      return [];
    try {
      decoded = JSON.parse(payload);
    } catch {
      return [];
    }
  }
  if (!isList(decoded) || decoded.length > 256) return [];
  const byVersion = new Map<string, ExtensionRelease | null>();
  for (const item of decoded) {
    const parsed = parseRelease(item);
    if (!parsed) continue;
    const key = `${parsed.capabilityId}@${parsed.version}`;
    byVersion.set(key, byVersion.has(key) ? null : parsed);
  }
  return Array.from(byVersion.values()).filter((value) => value !== null);
};

export function extensionVisible(
  when: ExtensionCondition | undefined,
  values: Readonly<Record<string, unknown>>,
): boolean {
  return (
    !when ||
    (Object.hasOwn(values, when.field) && values[when.field] === when.equals)
  );
}

const fieldValue = (
  field: ExtensionField,
  raw: unknown,
): ExtensionScalar | undefined => {
  if (field.type === "boolean")
    return typeof raw === "boolean" ? raw : undefined;
  if (field.type === "number" || field.type === "integer") {
    const number =
      typeof raw === "number"
        ? raw
        : typeof raw === "string" && raw.length <= 64 && numeric.test(raw)
          ? Number(raw)
          : NaN;
    if (
      !Number.isFinite(number) ||
      (field.type === "integer" && !Number.isSafeInteger(number)) ||
      (field.min !== undefined && number < field.min) ||
      (field.max !== undefined && number > field.max)
    )
      return undefined;
    return number;
  }
  const normalized =
    field.type === "textarea" && typeof raw === "string"
      ? raw.replace(/[\n\r\t]/g, " ")
      : raw;
  if (
    !bounded(normalized, field.type === "resource" ? 512 : 4096) ||
    typeof raw !== "string"
  )
    return undefined;
  if (field.type === "email" && !/^[^\s@<>]+@[^\s@<>]+$/.test(raw))
    return undefined;
  if (
    field.type === "host" &&
    !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.?$/i.test(
      raw,
    )
  )
    return undefined;
  if (
    (field.type === "select" ||
      (field.type === "resource" && field.options.length > 0)) &&
    !field.options.some((option) => option.value === raw)
  )
    return undefined;
  return raw;
};

function multipleValues(
  field: ExtensionField,
  raw: unknown,
): string[] | undefined {
  return mapList(
    raw,
    64,
    (item) => {
      const value = fieldValue(field, item);
      return typeof value === "string" ? value : undefined;
    },
    (item) => item,
  );
}

/** Convert visible inputs into declared fields without copying protocol data. */
export const extensionSubmission = (
  entry: ExtensionEntry,
  values: Readonly<Record<string, unknown>>,
  fields: readonly ExtensionField[] = entry.fields,
): ExtensionValues | null => {
  const submitted: ExtensionValues = {};
  const visible: ExtensionValues = {};
  for (const field of entry.fields) {
    if (!extensionVisible(field.when, visible)) continue;
    const raw = Object.hasOwn(values, field.id)
      ? values[field.id]
      : field.default;
    const selected = fields.includes(field);
    if (
      raw === undefined ||
      raw === "" ||
      (Array.isArray(raw) && raw.length === 0)
    ) {
      if (selected && field.required) return null;
      continue;
    }
    const value = field.multiple
      ? multipleValues(field, raw)
      : fieldValue(field, raw);
    if (value === undefined) {
      if (selected) return null;
      continue;
    }
    visible[field.id] = value;
    if (selected) submitted[field.id] = value;
  }
  return submitted;
};

/** Project only declared scalar result fields. Keep hidden keys available to the controlled host. */
export function extensionResults(
  entry: ExtensionEntry,
  payload: unknown,
): Record<string, ExtensionScalar> {
  const values: Record<string, ExtensionScalar> = {};
  if (!payload || typeof payload !== "object" || Array.isArray(payload))
    return values;
  for (const { id } of entry.results) {
    const descriptor = Object.getOwnPropertyDescriptor(payload, id);
    if (!descriptor || !("value" in descriptor)) continue;
    const value: unknown = descriptor.value;
    if (scalar(value)) values[id] = value;
  }
  return values;
}

/** Bound backend collection render work and keep undeclared payload keys out of the UI. */
export function extensionResultRows(
  entry: ExtensionEntry,
  payload: unknown,
): Array<Record<string, ExtensionScalar>> {
  if (!isList(payload) || payload.length > 200) return [];
  return payload
    .map((item) => extensionResults(entry, item))
    .filter((item) => Object.keys(item).length > 0);
}
