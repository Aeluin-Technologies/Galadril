import type { DashboardTemplate } from "./contract.ts";
import {
  bool,
  ensure,
  label,
  list,
  name,
  object,
  unique,
} from "./validation.ts";

/** An approved template may propose a method and bindings, never execution coordinates. */
export interface ProcessTemplate {
  method: string;
  version: string;
  roles: { role: string; field: string; optional: boolean }[];
  parameters: Record<string, string | number | boolean>;
  transitions: { source: string; target: string }[];
}

const inert = (raw: unknown) => {
  const token = label(raw, 128);
  ensure(!/[<>\p{Bidi_Control}]|:\/\/|javascript:|data:/iu.test(token));
  return token;
};
const activity = (raw: unknown) => {
  const value = inert(raw);
  ensure(
    value.trim() === value &&
      Array.from(value).length <= 120 &&
      !value.includes(","),
  );
  return value;
};
const bindings = (raw: unknown) => {
  const roles = list(raw, 32, 1).map((entry) => {
    const role = object(entry, ["role", "field", "optional"]);
    return {
      role: name(role.role),
      field: name(role.field),
      optional: bool(role.optional),
    };
  });
  unique(roles.map((entry) => entry.role));
  unique(roles.map((entry) => entry.field));
  ensure(
    !roles[0]?.optional &&
      roles.every(
        (entry, index) => !roles[index - 1]?.optional || entry.optional,
      ),
  );
  const optional = roles
    .filter((r) => r.optional)
    .map((r) => r.role)
    .join(",");
  ensure(optional.length <= 128);
  return roles;
};
const parameters = (raw: unknown) => {
  const result: ProcessTemplate["parameters"] = {};
  const entries = Object.entries(object(raw));
  ensure(entries.length <= 16);
  for (const [key, value] of entries) {
    ensure(!["optional", "expected"].includes(key));
    result[name(key)] =
      typeof value === "boolean" ||
      (typeof value === "number" &&
        Number.isFinite(value) &&
        Math.abs(value) <= Number.MAX_SAFE_INTEGER)
        ? value
        : inert(value);
  }
  return result;
};
const proposals = (raw: unknown) => {
  const entries = list(raw, 32).map((entry) => {
    const edge = object(entry, ["source", "target"]);
    return { source: activity(edge.source), target: activity(edge.target) };
  });
  ensure(
    Array.from(
      unique(entries.map((edge) => edge.source + ">" + edge.target)).join(","),
    ).length <= 128,
  );
  return entries;
};

/** Compile ordered input roles and allowlist transitions into editable discovery settings. */
export const discoveryDefaults = (process: ProcessTemplate) => {
  const values = { ...process.parameters };
  const optional = process.roles.filter((r) => r.optional).map((r) => r.role);
  if (optional.length) values.optional = optional.join(",");
  if (process.transitions.length)
    values.expected = process.transitions
      .map((r) => r.source + ">" + r.target)
      .join(",");
  return values;
};

const hasTable = (definition: DashboardTemplate) =>
  definition.sources.some(
    (source) =>
      source.input.kind === "pipeline" &&
      source.input.fields.some((field) => field.includes("=@table.")),
  );

/** Reject malformed declarations as a whole before showing any authoring proposal. */
export const parseProcess = (
  raw: unknown,
  definition: DashboardTemplate,
): ProcessTemplate | undefined => {
  try {
    ensure(hasTable(definition));
    const input = object(raw, [
      "method",
      "version",
      "roles",
      "parameters",
      "transitions",
    ]);
    const method = label(input.method, 128);
    ensure(method.includes("."));
    method.split(".").forEach(name);
    const version = label(input.version, 20);
    ensure(/^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$/.test(version));
    const template = {
      method,
      version,
      roles: bindings(input.roles),
      parameters: parameters(input.parameters),
      transitions: proposals(input.transitions),
    };
    ensure(Object.keys(discoveryDefaults(template)).length <= 16);
    return template;
  } catch {
    return;
  }
};
